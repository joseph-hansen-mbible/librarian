import atexit
import datetime
import hashlib
import json
import os
import re
import sys
import traceback
from pathlib import Path

import bpy
from bpy.app.handlers import persistent


FOSSA_APP_NAME = "Fossa"
FOSSA_APP_AUTHOR = "Joseph Hansen"
RUN_ID = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
BLENDER_POLL_SECONDS = 2.0
BLENDER_LOG_MAX_BYTES = 1_000_000
BLENDER_LOG_BACKUP_COUNT = 3

STATE = {
    "timer_registered": False,
    "timer_callbacks": 0,
    "session_opened": False,
    "closing": False,
    "panel_ready": False,
    "checkout_busy": False,
    "last_database_target": "",
    "panel_sync_guard": False,
    "atexit_checkin_registered": False,
    "waiting_for_increment_target": "",
}


def build_appdata_path():
    if sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / FOSSA_APP_NAME
    elif os.name == "nt":
        data_root = os.environ.get("LOCALAPPDATA")
        path = Path(data_root) if data_root else Path.home() / "AppData" / "Local"
        path = path / FOSSA_APP_AUTHOR / FOSSA_APP_NAME
    else:
        data_root = os.environ.get("XDG_DATA_HOME")
        path = (
            Path(data_root)
            if data_root
            else Path.home() / ".local" / "share"
        )
        path = path / FOSSA_APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_log(message):
    try:
        log_path = build_appdata_path() / "blender-startup.log"
        if (
            log_path.is_file()
            and log_path.stat().st_size >= BLENDER_LOG_MAX_BYTES
        ):
            for index in range(BLENDER_LOG_BACKUP_COUNT - 1, 0, -1):
                source_path = log_path.with_name(
                    f"{log_path.name}.{index}"
                )
                destination_path = log_path.with_name(
                    f"{log_path.name}.{index + 1}"
                )
                if source_path.exists():
                    os.replace(source_path, destination_path)
            os.replace(
                log_path,
                log_path.with_name(f"{log_path.name}.1"),
            )
        timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat(
            timespec="milliseconds"
        )
        with log_path.open("a", encoding="utf-8") as file:
            file.write(f"{timestamp} [{RUN_ID}] {message}\n")
    except OSError as error:
        print(f"Fossa Blender log write failed: {error}", file=sys.stderr)


def read_preferences():
    preferences_path = build_appdata_path() / "prefs.json"
    try:
        with preferences_path.open("r", encoding="utf-8") as file:
            data = json.load(file)
        if not isinstance(data, dict):
            write_log(f"Preferences is not a JSON object: {preferences_path}")
            return {}
        write_log(
            "Preferences "
            f"artist={data.get('who_am_i')!r} "
            f"network_base_path={data.get('network_base_path')!r}"
        )
        return data
    except (OSError, json.JSONDecodeError) as error:
        write_log(
            f"Could not read preferences: {error}; "
            f"traceback={traceback.format_exc(limit=2).strip()}"
        )
        return {}


def whoami():
    return read_preferences().get("who_am_i")


def fossa_database_path():
    network_base_path = read_preferences().get("network_base_path")
    if not isinstance(network_base_path, str) or not network_base_path:
        return None
    return str(Path(network_base_path) / "fossa.db")


def blender_cache_path():
    artist = getattr(bpy, "whoami", None)
    if not isinstance(artist, str) or not artist:
        return None
    artist_hash = hashlib.sha256(artist.encode("utf-8")).hexdigest()
    return build_appdata_path() / f"blender_{artist_hash}.flf"


def normalized_blender_path(filepath):
    if not filepath:
        return ""
    try:
        return str(Path(filepath).expanduser().resolve())
    except (OSError, RuntimeError):
        return str(filepath)


def current_blender_filepath():
    try:
        filepath = bpy.data.filepath
        if isinstance(filepath, str) and filepath:
            return normalized_blender_path(filepath)
    except (AttributeError, RuntimeError):
        pass
    return ""


def blender_is_ready():
    try:
        context = bpy.context
        if getattr(context, "window_manager", None) is None:
            return False
        if getattr(context, "window", None) is None:
            return False
        current_blender_filepath()
        return True
    except (AttributeError, RuntimeError):
        return False


def get_current_scene():
    try:
        scene = getattr(bpy.context, "scene", None)
        return scene
    except (AttributeError, RuntimeError):
        return None


def read_database():
    database_path = getattr(bpy, "fossa_database_path", None)
    if not database_path:
        write_log("Database read skipped: fossa_database_path is empty")
        return None
    try:
        with open(database_path, "r", encoding="utf-8") as file:
            data = json.load(file)
        if not isinstance(data, dict):
            write_log(f"Database is not a JSON object: {database_path}")
            return None
        artist = getattr(bpy, "whoami", None)
        artist_data = data.get(str(artist), {}) if artist else {}
        if isinstance(artist_data, dict):
            write_log(
                "Database read "
                f"artist={artist!r} "
                f"current_file={artist_data.get('current_file')!r} "
                f"pending_create_file={artist_data.get('pending_create_file')!r}"
            )
        return data
    except (OSError, json.JSONDecodeError) as error:
        write_log(
            f"Database read failed path={database_path} error={error}; "
            f"traceback={traceback.format_exc(limit=3).strip()}"
        )
        return None


def read_cache():
    cache_path = getattr(bpy, "fossa_appdata_cache", None)
    if not cache_path:
        return {}
    try:
        with Path(cache_path).open("r", encoding="utf-8") as file:
            data = json.load(file)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as error:
        write_log(f"Cache read failed path={cache_path} error={error}")
        return {}


def write_cache(
    current_file,
    blender_open,
    recent_files=None,
    checklist=None,
    unlock_requested=None,
    unlock_count=None,
    notes=None,
    increment_from=None,
    increment_to=None,
    closing_file=None,
    panel_sync_pending=None,
    panel_sync_target=None,
):
    if STATE["closing"] and blender_open:
        write_log("Ignoring open cache write while Blender close is in progress")
        return False
    cache_path = getattr(bpy, "fossa_appdata_cache", None)
    if not cache_path:
        write_log("Cannot write cache: fossa_appdata_cache is empty")
        return False

    existing = read_cache()
    revision = existing.get("revision", 0)
    revision = revision + 1 if isinstance(revision, int) and revision >= 0 else 1

    if not isinstance(recent_files, list):
        recent_files = existing.get("recent_files", [])
    if not isinstance(recent_files, list):
        recent_files = []
    recent_files = [
        filepath
        for filepath in recent_files
        if isinstance(filepath, str) and filepath
    ]

    if not isinstance(checklist, dict):
        checklist = existing.get("current_file_checklist", {})
    if not isinstance(checklist, dict):
        checklist = {}

    if unlock_requested is None:
        unlock_requested = existing.get("unlock_ssot_request", False)
    if unlock_count is None:
        unlock_count = existing.get("ssot_unlock_count", 0)
    if not isinstance(unlock_count, int) or isinstance(unlock_count, bool):
        unlock_count = 0
    if notes is None:
        notes = existing.get("current_file_notes", "")
    if not isinstance(notes, str):
        notes = ""
    if increment_from is None:
        increment_from = existing.get("increment_from", "")
    if increment_to is None:
        increment_to = existing.get("increment_to", "")
    if closing_file is None:
        closing_file = existing.get("closing_file", "") if not blender_open else ""
    if not isinstance(closing_file, str):
        closing_file = ""
    if panel_sync_pending is None:
        panel_sync_pending = existing.get("panel_sync_pending", False)
    if not isinstance(panel_sync_pending, bool):
        panel_sync_pending = False
    if panel_sync_target is None:
        panel_sync_target = existing.get("panel_sync_target", "")
    if not isinstance(panel_sync_target, str):
        panel_sync_target = ""
    if panel_sync_pending and not panel_sync_target:
        panel_sync_target = (
            str(current_file)
            if current_file
            else str(existing.get("current_file", ""))
        )
    if not panel_sync_pending:
        panel_sync_target = ""

    data = {
        "revision": revision,
        "blender_open": bool(blender_open),
        "current_file": str(current_file) if current_file else "",
        "recent_files": recent_files,
        "current_file_checklist": dict(checklist),
        "unlock_ssot_request": bool(unlock_requested),
        "ssot_unlock_count": unlock_count,
        "current_file_notes": notes,
        "increment_from": str(increment_from or ""),
        "increment_to": str(increment_to or ""),
        "closing_file": closing_file,
        "panel_sync_pending": panel_sync_pending,
        "panel_sync_target": panel_sync_target,
    }

    cache_path = Path(cache_path)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = cache_path.with_name(
        f".{cache_path.name}.{os.getpid()}.tmp"
    )
    try:
        with temporary_path.open("w", encoding="utf-8") as file:
            json.dump(data, file)
            file.flush()
            os.fsync(file.fileno())
        os.replace(str(temporary_path), str(cache_path))
        bpy.fossa_cached_data = data
        write_log(
            "Wrote cache "
            f"revision={revision} "
            f"blender_open={blender_open} "
            f"current_file={current_file!r} "
            f"checklist_items={len(checklist)} "
            f"notes_chars={len(notes)}"
        )
        return True
    except OSError as error:
        write_log(f"Could not write Blender cache: {error}")
        return False
    finally:
        try:
            temporary_path.unlink(missing_ok=True)
        except OSError:
            pass


def add_recent_file(recent_files, filepath):
    recent_files = [
        item
        for item in recent_files
        if isinstance(item, str) and item and item != filepath
    ]
    recent_files.append(filepath)
    return recent_files


def artist_and_file_metadata(database):
    artist = getattr(bpy, "whoami", None)
    artist_data = (
        database.get(str(artist), {})
        if isinstance(database, dict) and artist
        else {}
    )
    if not isinstance(artist_data, dict):
        artist_data = {}

    file_index = database.get("__blender_files__", {})
    if not isinstance(file_index, dict):
        file_index = {}

    current_file = artist_data.get("current_file")
    pending_file = artist_data.get("pending_create_file")
    target_file = ""
    if isinstance(current_file, str) and current_file:
        target_file = current_file
    elif isinstance(pending_file, str) and pending_file:
        target_file = pending_file

    file_metadata = file_index.get(target_file, {})
    if not isinstance(file_metadata, dict):
        file_metadata = {}
    return artist_data, file_metadata


def database_target(database):
    artist_data, _file_metadata = artist_and_file_metadata(database)
    current_file = artist_data.get("current_file")
    if isinstance(current_file, str) and current_file:
        return normalized_blender_path(current_file), "checkout"
    pending_file = artist_data.get("pending_create_file")
    if isinstance(pending_file, str) and pending_file:
        return normalized_blender_path(pending_file), "pending"
    return "", ""


def panel_data_for_database_sync(cache, target_file, checklist, notes):
    cached_checklist = cache.get("current_file_checklist", {})
    if not isinstance(cached_checklist, dict):
        cached_checklist = {}
    cached_notes = cache.get("current_file_notes", "")
    if not isinstance(cached_notes, str):
        cached_notes = ""

    pending_target = normalized_blender_path(
        cache.get("panel_sync_target", "")
    )
    normalized_target = normalized_blender_path(target_file)
    same_target = pending_target == normalized_target
    if not same_target:
        same_target = (
            normalized_blender_path(cache.get("increment_from", ""))
            == normalized_target
            and normalized_blender_path(cache.get("increment_to", ""))
            == pending_target
        )

    pending = (
        cache.get("panel_sync_pending") is True
        and same_target
        and (cached_checklist != checklist or cached_notes != notes)
    )
    if pending:
        return cached_checklist, cached_notes, True
    return checklist, notes, False


def increment_blend_path(filepath):
    if not isinstance(filepath, str) or not filepath:
        return ""
    match = re.search(r"_(\d+)(?=\.blend$)", filepath, re.IGNORECASE)
    if match is None:
        return ""
    number = int(match.group(1))
    start, end = match.span(1)
    width = len(match.group(1))
    next_number = f"{number + 1:0{width}d}"
    if width == 2 and int(next_number) > 99:
        return ""
    return filepath[:start] + next_number + filepath[end:]


def is_incremented_blend_path(source_path, target_path):
    if not source_path or not target_path:
        return False
    source = Path(source_path)
    target = Path(target_path)
    source_match = re.fullmatch(r"(.+)_([0-9]+)", source.stem)
    target_match = re.fullmatch(r"(.+)_([0-9]+)", target.stem)
    if source_match is None or target_match is None:
        return False
    return (
        source.suffix.casefold() == ".blend"
        and target.suffix.casefold() == ".blend"
        and normalized_blender_path(str(source.parent)).casefold()
        == normalized_blender_path(str(target.parent)).casefold()
        and source_match.group(1).casefold()
        == target_match.group(1).casefold()
        and int(target_match.group(2)) > int(source_match.group(2))
    )


class FossaChecklistItem(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty(name="Item")  # type: ignore[call-overload]
    checked: bpy.props.BoolProperty(  # type: ignore[call-overload]
        name="Checked",
        default=False,
        update=lambda _self, _context: (
            None
            if STATE["panel_sync_guard"]
            else write_panel_to_cache()
        ),
    )


class FossaScenePanel(bpy.types.Panel):
    bl_label = "Fossa"
    bl_idname = "SCENE_PT_fossa"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        layout.label(text="SSOT Checklist")
        items = getattr(scene, "fossa_checklist_items", None)
        if items is None or not items:
            layout.label(text="No checklist loaded")
        else:
            for item in items:
                layout.prop(item, "checked", text=item.name)

        layout.separator()
        layout.label(text="Notes")
        layout.prop(scene, "fossa_notes", text="")


def write_panel_to_cache():
    if not blender_is_ready():
        return
    scene = get_current_scene()
    if scene is None:
        return

    checklist = {}
    items = getattr(scene, "fossa_checklist_items", None)
    if items is not None:
        for item in items:
            checklist[str(item.name)] = bool(item.checked)

    notes = str(getattr(scene, "fossa_notes", ""))

    cache = read_cache()
    active_file = current_blender_filepath() or cache.get("current_file", "")
    write_cache(
        active_file,
        blender_open=bool(active_file),
        recent_files=cache.get("recent_files", []),
        checklist=checklist,
        unlock_requested=cache.get("unlock_ssot_request", False),
        unlock_count=cache.get("ssot_unlock_count", 0),
        notes=notes,
        panel_sync_pending=True,
        panel_sync_target=active_file,
    )


def write_panel_to_cache_if_changed():
    if not blender_is_ready():
        return
    scene = get_current_scene()
    if scene is None:
        return
    checklist = {}
    items = getattr(scene, "fossa_checklist_items", None)
    if items is not None:
        for item in items:
            checklist[str(item.name)] = bool(item.checked)
    notes = str(getattr(scene, "fossa_notes", ""))
    cache = read_cache()
    if (
        cache.get("current_file_checklist", {}) == checklist
        and cache.get("current_file_notes", "") == notes
    ):
        return
    write_panel_to_cache()


def sync_panel_from_cache():
    cache = read_cache()
    if STATE["closing"] or cache.get("blender_open") is False:
        return

    if not STATE["panel_ready"]:
        return
    scene = get_current_scene()
    if scene is None:
        return

    checklist = cache.get("current_file_checklist", {})
    if not isinstance(checklist, dict):
        checklist = {}
    notes = cache.get("current_file_notes", "")
    if not isinstance(notes, str):
        notes = ""

    STATE["panel_sync_guard"] = True
    try:
        items = getattr(scene, "fossa_checklist_items", None)
        if items is not None:
            desired_names = list(checklist)
            if [item.name for item in items] != desired_names:
                items.clear()
                for name in desired_names:
                    item = items.add()
                    item.name = str(name)
                    item.checked = checklist.get(name) is True
            else:
                for item in items:
                    item.checked = checklist.get(item.name) is True

        if hasattr(scene, "fossa_notes"):
            if str(scene.fossa_notes) != notes:
                scene.fossa_notes = notes
    finally:
        STATE["panel_sync_guard"] = False


def sync_panel_from_database():
    cache = read_cache()
    if STATE["closing"] or cache.get("blender_open") is False:
        return

    database = read_database()
    if database is None:
        return
    target_file, _mode = database_target(database)
    if not target_file:
        return
    active_file = current_blender_filepath()
    if active_file and normalized_blender_path(active_file) != target_file:
        write_log(
            "Skipping database panel sync for mismatched active file "
            f"target={target_file!r} active={active_file!r}"
        )
        return
    file_index = database.get("__blender_files__", {})
    if not isinstance(file_index, dict):
        return
    file_metadata = file_index.get(target_file, {})
    if not isinstance(file_metadata, dict):
        return

    checklist = file_metadata.get("checklist", {})
    if not isinstance(checklist, dict):
        checklist = {}
    notes = file_metadata.get("notes", "")
    if not isinstance(notes, str):
        notes = ""

    checklist, notes, panel_sync_pending = panel_data_for_database_sync(
        cache,
        target_file,
        checklist,
        notes,
    )
    cache_changed = (
        cache.get("current_file_checklist") != checklist
        or cache.get("current_file_notes") != notes
        or cache.get("panel_sync_pending") is not panel_sync_pending
    )
    if cache_changed:
        write_cache(
            target_file,
            blender_open=True,
            recent_files=cache.get("recent_files", []),
            checklist=checklist,
            unlock_requested=cache.get("unlock_ssot_request", False),
            unlock_count=cache.get("ssot_unlock_count", 0),
            notes=notes,
            panel_sync_pending=panel_sync_pending,
            panel_sync_target=(
                cache.get("panel_sync_target", "")
                if panel_sync_pending
                else ""
            ),
        )
    if panel_sync_pending:
        sync_panel_from_cache()
        return
    sync_panel_from_cache()


def setup_fossa_panel():
    if STATE["panel_ready"]:
        return True
    if not blender_is_ready():
        return False
    scene = get_current_scene()
    if scene is None:
        return False

    try:
        bpy.utils.register_class(FossaChecklistItem)
        bpy.utils.register_class(FossaScenePanel)
    except ValueError:
        pass
    except Exception as error:
        write_log(f"Could not register Fossa panel classes: {error}")

    try:
        if not hasattr(bpy.types.Scene, "fossa_checklist_items"):
            bpy.types.Scene.fossa_checklist_items = bpy.props.CollectionProperty(
                type=FossaChecklistItem
            )
        if not hasattr(bpy.types.Scene, "fossa_notes"):
            bpy.types.Scene.fossa_notes = bpy.props.StringProperty(
                name="Fossa Notes",
                default="",
                update=lambda _self, _context: (
                    None
                    if STATE["panel_sync_guard"]
                    else write_panel_to_cache()
                ),
            )
    except Exception as error:
        write_log(f"Could not register Fossa panel properties: {error}")
        return False

    STATE["panel_ready"] = True
    sync_panel_from_database()
    write_log("Fossa Scene panel ready")
    return True


def fossa_checkout(dummy=None):
    if STATE["checkout_busy"]:
        return None
    if STATE["closing"]:
        write_log("Checkout poll blocked: close/check-in is in progress")
        return None
    if not blender_is_ready():
        write_log("Checkout poll skipped: Blender context is not ready")
        return retry_checkout()

    selected_artist = getattr(bpy, "whoami", None)
    database_path = getattr(bpy, "fossa_database_path", None)
    if not selected_artist or not database_path:
        write_log("Checkout poll skipped: preferences are incomplete")
        return None

    database = read_database()
    if database is None:
        return retry_checkout()

    target_file, mode = database_target(database)
    active_file = current_blender_filepath()
    write_log(
        "Checkout poll "
        f"mode={mode!r} "
        f"target={target_file!r} "
        f"active_file={active_file or 'Untitled.blend'!r}"
    )
    if not target_file:
        STATE["last_database_target"] = ""
        return None

    cache = read_cache()
    if (
        active_file
        and active_file != target_file
        and normalized_blender_path(cache.get("current_file", ""))
        == active_file
        and normalized_blender_path(cache.get("increment_from", ""))
        == target_file
        and normalized_blender_path(cache.get("increment_to", ""))
        == active_file
    ):
        if STATE["waiting_for_increment_target"] != active_file:
            write_log(
                "Waiting for database to acknowledge Blender increment "
                f"target={active_file!r} source={target_file!r}"
            )
            STATE["waiting_for_increment_target"] = active_file
        return retry_checkout()
    STATE["waiting_for_increment_target"] = ""
    if (
        STATE["closing"]
        and not active_file
        and cache.get("blender_open") is False
    ):
        write_log("Skipping checkout replay after an explicit close")
        STATE["last_database_target"] = ""
        return None

    STATE["last_database_target"] = target_file
    target_path = Path(target_file)
    STATE["checkout_busy"] = True
    try:
        if mode == "pending" or not target_path.is_file():
            action = "create" if mode == "pending" else "recreate"
            write_log(f"Checkout action={action} target={target_path}")
            target_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                result = bpy.ops.wm.save_as_mainfile(
                    filepath=str(target_path),
                    check_existing=False,
                )
            except (RuntimeError, OSError) as error:
                write_log(
                    f"Could not create target: {error}; "
                    f"traceback={traceback.format_exc(limit=4).strip()}"
                )
                return retry_checkout()
            write_log(
                f"save_as_mainfile result={tuple(result)!r} "
                f"target={target_path}"
            )
            if "FINISHED" not in result:
                return retry_checkout()
        elif active_file != target_file:
            write_log(f"Opening checkout target={target_path}")
            try:
                result = bpy.ops.wm.open_mainfile(filepath=str(target_path))
            except (RuntimeError, OSError) as error:
                write_log(
                    f"Could not open target: {error}; "
                    f"traceback={traceback.format_exc(limit=4).strip()}"
                )
                return retry_checkout()
            write_log(
                f"open_mainfile result={tuple(result)!r} "
                f"target={target_path}"
            )
            if "FINISHED" not in result:
                return retry_checkout()

        opened_file = current_blender_filepath()
        if opened_file != target_file:
            write_log(
                "Checkout operator completed but active file mismatch "
                f"target={target_file!r} "
                f"active_file={opened_file or 'Untitled.blend'!r}"
            )
            return retry_checkout()

        artist_data, file_metadata = artist_and_file_metadata(database)
        sync_cache_from_database(
            target_file,
            artist_data,
            file_metadata,
        )
        STATE["session_opened"] = True
        STATE["closing"] = False
        sync_panel_from_database()
        sync_panel_from_cache()
        write_log(f"Checkout complete target={target_file}")
        return None
    finally:
        STATE["checkout_busy"] = False


def sync_cache_from_database(target_file, artist_data, file_metadata):
    cache = read_cache()
    recent_files = cache.get("recent_files", [])
    if not isinstance(recent_files, list):
        recent_files = []
    recent_files = add_recent_file(recent_files, target_file)

    checklist = file_metadata.get(
        "checklist",
        artist_data.get("current_file_checklist", {}),
    )
    if not isinstance(checklist, dict):
        checklist = {}
    notes = file_metadata.get(
        "notes",
        artist_data.get("current_file_notes", ""),
    )
    if not isinstance(notes, str):
        notes = ""
    checklist, notes, panel_sync_pending = panel_data_for_database_sync(
        cache,
        target_file,
        checklist,
        notes,
    )
    unlock_count = file_metadata.get(
        "unlock_approvals",
        artist_data.get("ssot_unlock_count", 0),
    )
    if not isinstance(unlock_count, int) or isinstance(unlock_count, bool):
        unlock_count = 0

    write_cache(
        target_file,
        blender_open=True,
        recent_files=recent_files,
        checklist=checklist,
        unlock_requested=bool(
            artist_data.get("unlock_ssot_request", False)
        ),
        unlock_count=unlock_count,
        notes=notes,
        panel_sync_pending=panel_sync_pending,
        panel_sync_target=(
            cache.get("panel_sync_target", "")
            if panel_sync_pending
            else ""
        ),
    )


def retry_checkout():
    timers = getattr(bpy.app, "timers", None)
    if timers is not None:
        try:
            if not STATE["timer_registered"]:
                if timers.is_registered(_retry_timer):
                    timers.unregister(_retry_timer)
                timers.register(_retry_timer, first_interval=0.25)
                STATE["timer_registered"] = True
        except Exception as error:
            write_log(f"Could not register retry timer: {error}")
    return None


def _retry_timer():
    try:
        STATE["timer_callbacks"] += 1
        active_file = current_blender_filepath()
        register_handlers()
        setup_fossa_panel()

        cache = read_cache()
        if STATE["closing"] or cache.get("blender_open") is False:
            return BLENDER_POLL_SECONDS

        if (
            STATE["session_opened"]
            and not active_file
            and cache.get("blender_open") is True
        ):
            write_log("Detected close to Untitled; checking in")
            fossa_checkin(force=True)
            return BLENDER_POLL_SECONDS

        fossa_checkout()
        sync_panel_from_database()
        sync_panel_from_cache()
        return BLENDER_POLL_SECONDS
    except Exception as error:
        write_log(
            f"Timer callback failed: {error}; "
            f"traceback={traceback.format_exc(limit=4).strip()}"
        )
        return BLENDER_POLL_SECONDS


@persistent
def fossa_checkin(dummy=None, force=False):
    try:
        active_file = current_blender_filepath()
    except Exception:
        active_file = ""
    cache = read_cache()
    cache_target = normalized_blender_path(
        cache.get("current_file", "")
    )
    if not force or not active_file or active_file == cache_target:
        if blender_is_ready():
            write_panel_to_cache_if_changed()
        cache = read_cache()
        cache_target = normalized_blender_path(
            cache.get("current_file", "")
        )
    if not force and active_file and active_file != cache_target:
        write_log(
            "Ignoring check-in for non-Fossa file "
            f"active_file={active_file!r} cache_target={cache_target!r}"
        )
        return

    write_log(
        "Check-in requested "
        f"active_file={active_file or 'none'!r}"
    )
    STATE["session_opened"] = False
    STATE["closing"] = True
    checkin_saved = write_cache(
        "",
        blender_open=False,
        recent_files=cache.get("recent_files", []),
        checklist=cache.get("current_file_checklist", {}),
        unlock_requested=cache.get("unlock_ssot_request", False),
        unlock_count=cache.get("ssot_unlock_count", 0),
        notes=cache.get("current_file_notes", ""),
        closing_file=cache_target,
    )
    if not checkin_saved:
        STATE["session_opened"] = bool(cache_target)
        STATE["closing"] = False
        write_log(
            "Check-in failed: could not persist the local Blender cache"
        )
        return False

    STATE["session_opened"] = False
    STATE["closing"] = True
    write_log(f"Check-in queued closing_file={cache_target!r}")
    return True


def fossa_process_exit_checkin():
    try:
        cache = read_cache()
        cache_target = normalized_blender_path(
            cache.get("current_file", "")
        )
        if not cache_target or cache.get("blender_open") is not True:
            return

        STATE["session_opened"] = False
        STATE["closing"] = True
        checkin_saved = write_cache(
            "",
            blender_open=False,
            recent_files=cache.get("recent_files", []),
            checklist=cache.get("current_file_checklist", {}),
            unlock_requested=cache.get("unlock_ssot_request", False),
            unlock_count=cache.get("ssot_unlock_count", 0),
            notes=cache.get("current_file_notes", ""),
            closing_file=cache_target,
        )
        if checkin_saved:
            write_log(
                f"Process-exit check-in queued closing_file={cache_target!r}"
            )
        else:
            write_log("Process-exit check-in failed to persist the local cache")
    except Exception as error:
        write_log(
            f"Process-exit check-in failed: {error}; "
            f"traceback={traceback.format_exc(limit=4).strip()}"
        )


@persistent
def fossa_save_post(dummy=None):
    if STATE["closing"]:
        write_log("Ignoring save_post while close/check-in is in progress")
        return
    active_file = current_blender_filepath()
    if not active_file:
        return

    cache = read_cache()
    cache_target = normalized_blender_path(
        cache.get("current_file", "")
    )
    database = read_database()
    database_target = ""
    if database is not None:
        artist_data, _file_metadata = artist_and_file_metadata(database)
        for field in ("current_file", "pending_create_file"):
            value = artist_data.get(field)
            if isinstance(value, str) and value:
                database_target = normalized_blender_path(value)
                break
    increment_target = normalized_blender_path(
        increment_blend_path(cache_target)
    )

    if (
        active_file != cache_target
        and active_file != database_target
        and active_file != increment_target
        and not is_incremented_blend_path(cache_target, active_file)
    ):
        write_log(
            "Ignoring save_post for non-Fossa file "
            f"active_file={active_file!r}"
        )
        return

    checklist = {}
    scene = get_current_scene()
    items = (
        getattr(scene, "fossa_checklist_items", None)
        if scene is not None
        else None
    )
    if items is not None:
        for item in items:
            checklist[str(item.name)] = bool(item.checked)
    if not checklist:
        checklist = cache.get("current_file_checklist", {})

    notes = str(
        getattr(scene, "fossa_notes", "")
        if scene is not None
        else ""
    )

    increment_from = ""
    increment_to = ""
    previous_increment_from = normalized_blender_path(
        cache.get("increment_from", "")
    )
    previous_increment_to = normalized_blender_path(
        cache.get("increment_to", "")
    )
    pending_increment = (
        previous_increment_from
        and previous_increment_to == cache_target
        and database_target != previous_increment_to
        and database_target in ("", previous_increment_from)
    )
    if cache_target and cache_target != active_file:
        if is_incremented_blend_path(cache_target, active_file):
            increment_from = (
                previous_increment_from
                if pending_increment
                else cache_target
            )
            increment_to = active_file
    elif pending_increment:
        increment_from = previous_increment_from
        increment_to = previous_increment_to

    recent_files = add_recent_file(
        cache.get("recent_files", []),
        active_file,
    )
    panel_sync_pending = (
        cache.get("panel_sync_pending") is True
        or cache.get("current_file_checklist", {}) != checklist
        or cache.get("current_file_notes", "") != notes
    )
    write_cache(
        active_file,
        blender_open=True,
        recent_files=recent_files,
        checklist=checklist,
        unlock_requested=cache.get("unlock_ssot_request", False),
        unlock_count=cache.get("ssot_unlock_count", 0),
        notes=notes,
        increment_from=increment_from,
        increment_to=increment_to,
        panel_sync_pending=panel_sync_pending,
        panel_sync_target=active_file if panel_sync_pending else "",
    )
    STATE["session_opened"] = True
    STATE["closing"] = False


@persistent
def fossa_load_post(dummy=None):
    active_file = current_blender_filepath()
    if not active_file:
        if STATE["closing"]:
            write_log("load_post confirmed close/check-in state")
            return
        if STATE["session_opened"]:
            write_log("load_post detected close; checking in")
            STATE["session_opened"] = False
            fossa_checkin()
        else:
            write_log("Ignoring startup/load_post Untitled state")
        return

    cache = read_cache()
    if STATE["closing"] and cache.get("blender_open") is False:
        write_log(
            "Ignoring load_post while explicit close/check-in is active "
            f"active_file={active_file}"
        )
        return

    cache_target = normalized_blender_path(
        cache.get("current_file", "")
    )
    database = read_database()
    database_target = ""
    if database is not None:
        artist_data, _file_metadata = artist_and_file_metadata(database)
        for field in ("current_file", "pending_create_file"):
            value = artist_data.get(field)
            if isinstance(value, str) and value:
                database_target = normalized_blender_path(value)
                break

    increment_target = normalized_blender_path(
        increment_blend_path(cache_target)
    )
    if (
        active_file != cache_target
        and active_file != database_target
        and active_file != increment_target
    ):
        write_log(
            "Ignoring load_post for non-Fossa file "
            f"active_file={active_file!r}"
        )
        if STATE["session_opened"] and cache_target:
            write_log("File switch detected; checking in Fossa session")
            write_panel_to_cache_if_changed()
            STATE["session_opened"] = False
            fossa_checkin(force=True)
        return

    STATE["session_opened"] = True
    STATE["closing"] = False
    write_log(f"load_post opened Fossa file={active_file}")
    fossa_save_post(dummy)


def replace_handler(handler_list, handler):
    try:
        existing = [
            item
            for item in handler_list
            if getattr(item, "__name__", "") == handler.__name__
        ]
        for item in existing:
            handler_list.remove(item)
        if handler not in handler_list:
            handler_list.append(handler)
    except Exception as error:
        write_log(f"Could not register Blender handler: {error}")


def register_handlers():
    handlers = getattr(bpy.app, "handlers", None)
    if handlers is None:
        return

    exit_handlers = getattr(handlers, "exit_pre", None)
    if exit_handlers is not None:
        replace_handler(exit_handlers, fossa_checkin)
    elif not STATE["atexit_checkin_registered"]:
        atexit.register(fossa_process_exit_checkin)
        STATE["atexit_checkin_registered"] = True
    save_handlers = getattr(handlers, "save_post", None)
    if save_handlers is not None:
        replace_handler(save_handlers, fossa_save_post)
    load_post_handlers = getattr(handlers, "load_post", None)
    if load_post_handlers is not None:
        replace_handler(load_post_handlers, fossa_load_post)


def initialize_fossa():
    write_log(
        "Fossa Blender startup "
        f"platform={sys.platform} "
        f"python={sys.version.split()[0]} "
        f"bpy_version={getattr(getattr(bpy, 'app', None), 'version_string', 'unknown')}"
    )
    preferences = read_preferences()
    bpy.whoami = preferences.get("who_am_i")
    network_base_path = preferences.get("network_base_path")
    bpy.fossa_database_path = (
        str(Path(network_base_path) / "fossa.db")
        if isinstance(network_base_path, str) and network_base_path
        else None
    )
    bpy.fossa_appdata_cache = blender_cache_path()
    bpy.fossa_cached_data = read_cache()

    register_handlers()

    timers = getattr(bpy.app, "timers", None)
    if timers is not None:
        try:
            if not STATE["timer_registered"]:
                timers.register(_retry_timer, first_interval=0.5)
                STATE["timer_registered"] = True
                write_log("Registered Fossa checkout timer")
        except Exception as error:
            write_log(f"Could not register Fossa checkout timer: {error}")


def unregister():
    if STATE["atexit_checkin_registered"]:
        atexit.unregister(fossa_process_exit_checkin)
        STATE["atexit_checkin_registered"] = False

    timers = getattr(bpy.app, "timers", None)
    if timers is not None:
        try:
            if timers.is_registered(_retry_timer):
                timers.unregister(_retry_timer)
        except Exception:
            pass
    STATE["timer_registered"] = False


def register():
    initialize_fossa()


try:
    initialize_fossa()
    setup_fossa_panel()
    fossa_checkout()
except Exception as startup_error:
    message = f"Fossa startup initialization failed: {startup_error}"
    print(message)
    write_log(
        f"{message}; traceback="
        f"{traceback.format_exc(limit=4).strip()}"
    )
