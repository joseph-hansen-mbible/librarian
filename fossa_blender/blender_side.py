import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

import bpy
from bpy.app.handlers import persistent

CHECKOUT_RESPONSE_TIMEOUT_SECONDS = 15.0
BRIDGE_PENDING_POLL_INTERVAL_SECONDS = 0.25
POWERSAVE_CHECKOUT_STATE_KEY = "fossa_checkout_state"
POWERSAVE_SAVE_NEW_KEY = "fossa_save_new_file"
GRAYBOX_PHASE_ACTIONS = frozenset(
    {
        "Graybox",
        "Animate characters with graybox",
        "Test character materials on set",
        "Composite a shot",
    }
)
GRAYBOX_PHASE_FILE_CODES = frozenset(
    {"Graybox", "AnimGraybox", "CharMaterials", "Composite"}
)

try:
    from .local_bridge import LocalMetadataBridge, fossa_app_data_path
except ImportError:
    from local_bridge import LocalMetadataBridge, fossa_app_data_path


STATE = {
    "bridge": None,
    "artist": "",
    "filepath": "",
    "checkout": "not_connected",
    "checklist": {},
    "notes": "",
    "sync_status": "synced",
    "sync_error": "",
    "increment_warning": "",
    "unsynced_requests": set(),
    "loading_metadata": False,
    "metadata_timer": False,
    "metadata_dirty": False,
    "pending": {},
    "checkin_requests": {},
    "checkout_started_at": 0.0,
    "checkout_baseline": None,
    "load_snapshot": None,
    "load_generation": 0,
    "increment_request": "",
    "increment_save_pending": "",
    "power_save_increment_failed_target": "",
    "ssot_copy_in_progress": False,
    "launch_command_id": "",
    "shutting_down": False,
}


def _read_artist():
    settings_path = fossa_app_data_path() / "connection.json"
    try:
        with settings_path.open("r", encoding="utf-8") as file:
            settings = json.load(file)
    except FileNotFoundError:
        return ""
    except (OSError, json.JSONDecodeError) as error:
        print(f"Fossa: cannot read connection settings: {error}", file=sys.stderr)
        return ""
    if not isinstance(settings, dict):
        return ""
    artist = settings.get("artist_name")
    return artist.strip() if isinstance(artist, str) else ""


def _is_local_copy(filepath):
    preferences_path = fossa_app_data_path() / "prefs.json"
    try:
        with preferences_path.open("r", encoding="utf-8") as file:
            preferences = json.load(file)
    except FileNotFoundError:
        return False
    except (OSError, json.JSONDecodeError) as error:
        print(f"Fossa: cannot read network folder setting: {error}", file=sys.stderr)
        return False
    if not isinstance(preferences, dict):
        return False
    network_root = preferences.get("network_base_path")
    if not isinstance(network_root, str) or not network_root.strip():
        return False
    try:
        path = Path(filepath).expanduser().resolve()
        root = Path(network_root).expanduser().resolve()
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Fossa: cannot resolve local copy path: {error}", file=sys.stderr)
        return False
    return not path.is_relative_to(root)


def _powersave_checkout_state():
    if (
        STATE["checkout"] in {"checked_out", "unmanaged"}
        and STATE["filepath"] != _current_filepath()
    ):
        return "checkout_pending"
    return STATE["checkout"]


def _warn_increment(message):
    STATE["increment_warning"] = message
    print(f"Fossa: {message}", file=sys.stderr)


def _current_filepath():
    filepath = getattr(bpy.data, "filepath", "")
    if not isinstance(filepath, str) or not filepath:
        return ""
    try:
        return str(Path(filepath).expanduser().resolve())
    except (OSError, RuntimeError):
        return filepath


def _current_checklist():
    window_manager = getattr(bpy.context, "window_manager", None)
    items = getattr(window_manager, "fossa_checklist", ())
    return {str(item.name): bool(item.checked) for item in items}


def _current_notes():
    window_manager = getattr(bpy.context, "window_manager", None)
    notes = getattr(window_manager, "fossa_notes", STATE["notes"])
    return notes if isinstance(notes, str) else ""


def _initial_checklist():
    scene = getattr(bpy.context, "scene", None)
    if scene is None:
        return {}
    serialized = scene.get("_fossa_initial_checklist", "")
    if not isinstance(serialized, str) or not serialized:
        return {}
    try:
        checklist = json.loads(serialized)
    except json.JSONDecodeError:
        print("Fossa: ignoring invalid initial checklist data", file=sys.stderr)
        return {}
    if not isinstance(checklist, dict):
        return {}
    return {
        str(name): value is True
        for name, value in checklist.items()
    }


def _initial_notes():
    scene = getattr(bpy.context, "scene", None)
    if scene is None:
        return ""
    notes = scene.get("_fossa_initial_notes", "")
    return notes if isinstance(notes, str) else ""


def _store_local_metadata():
    scene = getattr(bpy.context, "scene", None)
    if scene is None:
        return
    STATE["notes"] = _current_notes()
    scene["_fossa_initial_checklist"] = json.dumps(
        _current_checklist(),
        sort_keys=True,
    )
    scene["_fossa_initial_notes"] = STATE["notes"]


def _enqueue(action, payload, retry_offline=False):
    bridge = STATE["bridge"]
    if bridge is None:
        raise RuntimeError("Fossa local metadata bridge is not initialized")
    request_id = bridge.enqueue(
        action,
        payload,
        retry_offline=retry_offline,
    )
    STATE["pending"][request_id] = {"action": action}
    for key in ("filepath", "source_filepath", "target_filepath"):
        value = payload.get(key)
        if isinstance(value, str):
            STATE["pending"][request_id][key] = value
    if action == "checkout":
        STATE["pending"][request_id]["started_at"] = time.monotonic()
        STATE["pending"][request_id]["load_generation"] = STATE["load_generation"]
    elif action == "checkin":
        filepath = payload.get("filepath")
        if isinstance(filepath, str):
            STATE["checkin_requests"][filepath] = request_id
    elif action == "increment":
        STATE["pending"][request_id].update(
            already_saved=payload.get("already_saved") is True,
            checklist=payload.get("checklist"),
            notes=payload.get("notes"),
            load_generation=STATE["load_generation"],
        )
    return request_id


def _queue_checkin(filepath, checklist=None, notes=None):
    artist = STATE["artist"]
    if not artist or not filepath:
        return ""
    existing_request = STATE["checkin_requests"].get(filepath)
    if existing_request:
        return existing_request
    payload = {
        "artist": artist,
        "filepath": filepath,
    }
    if checklist is not None:
        payload["checklist"] = checklist
    if notes is not None:
        payload["notes"] = notes
    return _enqueue("checkin", payload, retry_offline=True)


def _queue_increment_checkout_release(filepath):
    request_id = STATE["increment_request"]
    request = STATE["pending"].get(request_id)
    if (
        STATE["checkout"] != "increment_pending"
        or not isinstance(request, dict)
        or request.get("action") != "increment"
    ):
        raise RuntimeError("The pending increment request could not be found")

    source = request.get("source_filepath")
    target = request.get("target_filepath")
    if not isinstance(source, str) or not isinstance(target, str):
        raise RuntimeError("The pending increment paths could not be found")
    release_request_id = _enqueue(
        "release_increment_checkout",
        {
            "artist": STATE["artist"],
            "source_filepath": source,
            "target_filepath": target,
            "filepath": filepath,
            "checklist": _current_checklist(),
            "notes": _current_notes(),
        },
        retry_offline=True,
    )
    request["release_after_completion"] = True
    return release_request_id


def _queue_file_metadata():
    if STATE["loading_metadata"]:
        return
    _store_local_metadata()
    if STATE["checkout"] != "checked_out":
        return
    artist = STATE["artist"]
    filepath = STATE["filepath"]
    if not artist or not filepath:
        return
    try:
        _enqueue(
            "file_metadata",
            {
                "artist": artist,
                "filepath": filepath,
                "checklist": _current_checklist(),
                "notes": STATE["notes"],
            },
            retry_offline=True,
        )
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Fossa: could not queue file metadata: {error}", file=sys.stderr)


def _schedule_metadata_write(_self=None, _context=None):
    if STATE["loading_metadata"]:
        return
    STATE["metadata_dirty"] = True
    if STATE["metadata_timer"]:
        return
    STATE["metadata_timer"] = True

    def flush():
        STATE["metadata_timer"] = False
        _queue_file_metadata()
        return None

    bpy.app.timers.register(flush, first_interval=0.5)


def _warn_unchecked_file(message):
    STATE["sync_error"] = (
        f"{message} The file remains open to protect unsaved work. "
        "Do not overwrite it; save a separate recovery copy."
    )
    STATE["checkout"] = "failed"
    STATE["checkout_started_at"] = 0.0
    print(STATE["sync_error"], file=sys.stderr)
    return False


def _save_new_file(target):
    """Reserve a new filename before asking Blender to write it."""
    filepaths = bpy.context.preferences.filepaths
    save_version = filepaths.save_version
    fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    os.close(fd)
    try:
        # The reserved placeholder must not replace an existing .blend1 backup.
        filepaths.save_version = 0
        return bpy.ops.wm.save_as_mainfile(filepath=str(target))
    finally:
        filepaths.save_version = save_version


def _powersave_unmanaged(target):
    source = _current_filepath()
    target_path = Path(target)
    if (
        _powersave_checkout_state() != "unmanaged"
        or not source
        or not target_path.is_absolute()
        or target_path.parent.resolve() != Path(source).parent
        or target_path.suffix.casefold() != ".blend"
    ):
        raise RuntimeError("The PowerSave file or Fossa checkout state changed")
    return _save_new_file(target_path)


def _process_open_file_command(command_id, command, bridge):
    filepath = command["payload"].get("filepath")
    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("Open-file command requires a filepath")
    source = Path(filepath).expanduser()
    if not source.is_absolute():
        raise ValueError("Open-file path must be absolute")
    if not source.is_file():
        raise FileNotFoundError(f"Blender file does not exist: {source}")
    result = bpy.ops.wm.open_mainfile(filepath=str(source))
    if "FINISHED" not in result:
        raise RuntimeError(f"Blender could not open the file: {result}")
    if not bridge.complete_blender_command(
        command_id,
        {"filepath": str(source)},
    ):
        raise RuntimeError("Blender open completion could not be recorded")


def _process_ssot_copy_command(command_id, command, bridge):
    payload = command["payload"]
    source = payload.get("source_filepath")
    target = payload.get("target_filepath")
    promotion_id = payload.get("promotion_id")
    if not all(
        isinstance(value, str) and value.strip()
        for value in (source, target, promotion_id)
    ):
        raise ValueError(
            "SSOT copy command requires source, target, and promotion IDs"
        )
    source_path = Path(source).expanduser()
    target_path = Path(target).expanduser()
    if not source_path.is_absolute() or not target_path.is_absolute():
        raise ValueError("SSOT source and target paths must be absolute")
    if not target_path.parent.is_dir():
        raise FileNotFoundError(
            f"SSOT project directory does not exist: {target_path.parent}"
        )

    if target_path.exists() or target_path.is_symlink():
        open_result = bpy.ops.wm.open_mainfile(filepath=str(target_path))
        if "FINISHED" not in open_result:
            raise RuntimeError(
                f"Blender could not inspect the existing SSOT target: {open_result}"
            )
        scene = getattr(bpy.context, "scene", None)
        if scene is None or scene.get("_fossa_ssot_promotion_id") != promotion_id:
            raise FileExistsError(
                f"SSOT target already exists and will not be overwritten: {target_path}"
            )
    else:
        if not source_path.is_file():
            raise FileNotFoundError(
                f"SSOT source Blender file does not exist: {source_path}"
            )
        open_result = bpy.ops.wm.open_mainfile(filepath=str(source_path))
        if "FINISHED" not in open_result:
            raise RuntimeError(
                f"Blender could not open the SSOT source: {open_result}"
            )
        scene = getattr(bpy.context, "scene", None)
        if scene is None:
            raise RuntimeError("Blender did not load a scene from the SSOT source")
        scene["_fossa_ssot_promotion_id"] = promotion_id
        save_result = _save_new_file(target_path)
        if "FINISHED" not in save_result:
            raise RuntimeError(
                f"Blender did not save the SSOT copy: {save_result}"
            )

    if not bridge.complete_blender_command(
        command_id,
        {
            "source_filepath": str(source_path),
            "target_filepath": str(target_path),
            "promotion_id": promotion_id,
        },
    ):
        raise RuntimeError("SSOT copy completion could not be recorded")


def _process_launch_command():
    command_id = STATE["launch_command_id"]
    bridge = STATE["bridge"]
    if not command_id or bridge is None:
        return
    try:
        command = bridge.claim_blender_command(command_id)
    except (OSError, RuntimeError, sqlite3.Error, ValueError) as error:
        print(f"Fossa could not claim Blender command: {error}", file=sys.stderr)
        return
    if command is None:
        try:
            record = bridge.get_blender_command(command_id)
        except (OSError, RuntimeError, sqlite3.Error, ValueError) as error:
            print(f"Fossa could not read Blender command: {error}", file=sys.stderr)
            return
        if record is None or record["status"] in {"completed", "failed"}:
            STATE["launch_command_id"] = ""
        return

    try:
        if getattr(bpy.data, "is_dirty", False):
            raise RuntimeError(
                "Blender has unsaved changes; the Fossa file command was not run"
            )
        if command["action"] == "open_file":
            _process_open_file_command(command_id, command, bridge)
            return
        if command["action"] == "create_ssot_copy":
            STATE["ssot_copy_in_progress"] = True
            try:
                _process_ssot_copy_command(command_id, command, bridge)
            finally:
                STATE["ssot_copy_in_progress"] = False
                STATE["filepath"] = _current_filepath()
                STATE["checkout"] = "not_connected"
            return
        if command["action"] != "create_file":
            raise ValueError(
                f"Unsupported Blender command: {command['action']!r}"
            )
        payload = command["payload"]
        filepath = payload.get("filepath")
        if not isinstance(filepath, str) or not filepath.strip():
            raise ValueError("Create-file command requires a filepath")
        target = Path(filepath).expanduser()
        if not target.is_absolute():
            raise ValueError("Create-file target must be an absolute path")
        file_metadata = payload.get("metadata")
        if file_metadata is not None and not isinstance(file_metadata, dict):
            raise ValueError("Create-file metadata must be a JSON object")
        filename_parts = target.stem.split("_")
        file_action = (file_metadata or {}).get("action", "")
        filename_code = filename_parts[1] if len(filename_parts) > 1 else ""
        if (
            file_action in GRAYBOX_PHASE_ACTIONS
            or filename_code in GRAYBOX_PHASE_FILE_CODES
        ) and (file_metadata or {}).get("grayboxing_ready") is not True:
            raise PermissionError(
                "This level is not ready for the Grayboxing Phase; "
                f"Blender will not create {target.name}"
            )
        if target.exists():
            raise FileExistsError(
                f"Blender will not overwrite an existing file: {target}"
            )
        if not target.parent.is_dir():
            raise FileNotFoundError(
                f"Blender project directory does not exist: {target.parent}"
            )

        checklist = payload.get("checklist", {})
        if not isinstance(checklist, dict) or not all(
            isinstance(name, str) and isinstance(checked, bool)
            for name, checked in checklist.items()
        ):
            raise ValueError("Create-file checklist must map names to booleans")
        scene = getattr(bpy.context, "scene", None)
        if scene is not None:
            scene["_fossa_initial_checklist"] = json.dumps(
                checklist,
                sort_keys=True,
            )
        window_manager = getattr(bpy.context, "window_manager", None)
        items = getattr(window_manager, "fossa_checklist", None)
        if items is not None:
            items.clear()
            for name, checked in checklist.items():
                item = items.add()
                item.name = name
                item.checked = checked

        result = _save_new_file(target)
        if "FINISHED" not in result:
            raise RuntimeError(f"Blender did not save the new file: {result}")
        if file_metadata is not None:
            bridge.enqueue(
                "register_file",
                {
                    "filepath": str(target),
                    "metadata": file_metadata,
                },
                request_id=f"register-file-{command_id}",
                retry_offline=True,
            )
        if not bridge.complete_blender_command(
            command_id,
            {"filepath": str(target)},
        ):
            raise RuntimeError("Blender command completion could not be recorded")
    except (OSError, RuntimeError, sqlite3.Error, TypeError, ValueError) as error:
        try:
            bridge.fail_blender_command(command_id, error)
        except (OSError, RuntimeError, sqlite3.Error, ValueError) as bridge_error:
            print(
                f"Fossa could not report Blender command failure: {bridge_error}",
                file=sys.stderr,
            )
        print(
            f"Fossa {command['action']} failed: {error}",
            file=sys.stderr,
        )
    finally:
        STATE["launch_command_id"] = ""


def _load_metadata(metadata):
    checklist = metadata.get("checklist")
    if not isinstance(checklist, dict):
        checklist = _initial_checklist()
    notes = metadata.get("notes", "")
    if not isinstance(notes, str):
        notes = ""
    if "notes" not in metadata:
        notes = _initial_notes()
    window_manager = getattr(bpy.context, "window_manager", None)
    items = getattr(window_manager, "fossa_checklist", None)
    if items is None:
        return
    STATE["loading_metadata"] = True
    try:
        items.clear()
        STATE["checklist"] = {
            str(name): value is True for name, value in checklist.items()
        }
        for name, checked in STATE["checklist"].items():
            item = items.add()
            item.name = name
            item.checked = checked
        STATE["notes"] = notes
        window_manager.fossa_notes = notes
    finally:
        STATE["loading_metadata"] = False


def _load_checkout_metadata(metadata):
    baseline = STATE["checkout_baseline"]
    if not STATE["metadata_dirty"]:
        _load_metadata(metadata)
        return
    if not isinstance(baseline, dict):
        return
    metadata = dict(metadata)
    checklist = metadata.get("checklist")
    current = _current_checklist()
    if isinstance(checklist, dict):
        original = baseline["checklist"]
        metadata["checklist"] = {
            name: current[name]
            if name in original and name in current and current[name] != original[name]
            else checked
            for name, checked in checklist.items()
        }
    else:
        metadata["checklist"] = current
    notes = _current_notes()
    if notes != baseline["notes"]:
        metadata["notes"] = notes
    _load_metadata(metadata)


def _handle_response(request_id, request, response):
    status = response.get("status")
    if status == "unsynced":
        request["status"] = "unsynced"
        request["message"] = response.get("error", "Metadata is not synchronized")
        STATE["unsynced_requests"].add(request_id)
        STATE["sync_status"] = "unsynced"
        STATE["sync_error"] = request["message"]
        return
    if status not in {"completed", "failed"}:
        return

    action = request["action"]
    result = response.get("result", {})
    STATE["pending"].pop(request_id, None)
    if status == "failed":
        if action == "file_metadata":
            STATE["sync_status"] = "failed"
            STATE["sync_error"] = response.get("error", "Metadata update failed")
        if action == "checkout":
            error = response.get("error", "Checkout could not be confirmed")
            filepath = request.get("filepath")
            if (
                filepath
                and filepath == STATE["filepath"]
                and filepath == _current_filepath()
                and request.get("load_generation") == STATE["load_generation"]
            ):
                if response.get("managed") is True:
                    _warn_unchecked_file(
                        f"Fossa checkout failed for {Path(filepath).name}: {error}"
                    )
                else:
                    STATE["checkout"] = "not_connected"
                    STATE["checkout_started_at"] = 0.0
                    STATE["sync_error"] = (
                        f"Fossa could not verify {Path(filepath).name}; "
                        "the file remains open because it is not confirmed "
                        f"in All Files. {error}"
                    )
        elif action == "increment":
            if request.get("release_after_completion"):
                if request_id == STATE["increment_request"]:
                    STATE["increment_request"] = ""
            elif request.get("already_saved"):
                source = request.get("source_filepath")
                target = request.get("target_filepath")
                if (
                    request.get("load_generation") == STATE["load_generation"]
                    and source == STATE["filepath"]
                    and target == _current_filepath()
                ):
                    STATE["checkout"] = "increment_save_failed"
                    STATE["power_save_increment_failed_target"] = target or ""
                    STATE["sync_error"] = (
                        "PowerSave created the next version, but Fossa could not "
                        "move the checkout. The previous version remains checked "
                        "out; close Blender to release it."
                    )
                elif source:
                    _warn_increment(
                        f"PowerSave checkout move failed after Blender changed files. "
                        f"Check the checkout for {Path(source).name} in Fossa."
                    )
            elif (
                request.get("load_generation") == STATE["load_generation"]
                and request.get("source_filepath") == STATE["filepath"]
                and STATE["filepath"] == _current_filepath()
                and STATE["checkout"] == "increment_pending"
            ):
                STATE["checkout"] = "checked_out"
                STATE["sync_error"] = (
                    "Fossa could not reserve the next increment: "
                    f"{response.get('error', 'unknown error')}"
                )
            elif request.get("source_filepath"):
                _warn_increment(
                    "Increment reservation failed after Blender changed files. "
                    f"Check the checkout for {Path(request['source_filepath']).name} "
                    "in Fossa."
                )
            if request_id == STATE["increment_request"]:
                STATE["increment_request"] = ""
        elif action == "release_increment_checkout":
            filepath = request.get("filepath")
            filename = Path(filepath).name if isinstance(filepath, str) else "file"
            STATE["sync_error"] = (
                f"Fossa could not release the increment checkout after saving "
                f"a local copy of {filename}: {response.get('error', 'unknown error')}"
            )
            print(STATE["sync_error"], file=sys.stderr)
        elif action == "checkin":
            filepath = request.get("filepath")
            if STATE["checkin_requests"].get(filepath) == request_id:
                STATE["checkin_requests"].pop(filepath, None)
            file_label = Path(filepath).name if isinstance(filepath, str) else "file"
            error_message = (
                f"Check-in failed for {file_label}: "
                f"{response.get('error', 'unknown error')}"
            )
            if (
                filepath == STATE["filepath"]
                and STATE["checkout"] == "checkin_pending"
            ):
                STATE["checkout"] = "checked_out"
            STATE["sync_error"] = error_message
            print(error_message, file=sys.stderr)
        if not (
            action == "increment" and request.get("release_after_completion")
        ):
            print(f"Fossa {action} failed: {response.get('error', 'unknown error')}")
    elif action == "checkout":
        filepath = request.get("filepath")
        is_current = (
            filepath == STATE["filepath"]
            and filepath == _current_filepath()
            and request.get("load_generation") == STATE["load_generation"]
        )
        if result.get("managed") is False:
            if is_current:
                STATE["checkout"] = "unmanaged"
                STATE["checkout_started_at"] = 0.0
                STATE["sync_error"] = ""
        elif not is_current and filepath != _current_filepath():
            file_metadata = result.get("file_metadata", {})
            file_metadata = file_metadata if isinstance(file_metadata, dict) else {}
            try:
                request_id = _queue_checkin(
                    filepath,
                    file_metadata.get("checklist"),
                    file_metadata.get("notes"),
                )
                if not request_id:
                    raise RuntimeError("no stale checkout cleanup request was created")
            except (OSError, RuntimeError, sqlite3.Error, TypeError, ValueError) as error:
                file_label = (
                    Path(filepath).name if isinstance(filepath, str) else repr(filepath)
                )
                STATE["sync_error"] = (
                    f"Fossa could not release the stale checkout for "
                    f"{file_label}: {error}"
                )
                print(
                    STATE["sync_error"],
                    file=sys.stderr,
                )
        elif is_current:
            STATE["checkout_started_at"] = 0.0
            metadata = result.get("file_metadata", {})
            metadata_dirty = STATE["metadata_dirty"]
            _load_checkout_metadata(metadata if isinstance(metadata, dict) else {})
            STATE["checkout"] = "checked_out"
            STATE["sync_error"] = ""
            if (
                metadata_dirty
                or isinstance(metadata, dict)
                and "checklist" not in metadata
                and STATE["checklist"]
            ):
                _queue_file_metadata()
    elif action == "checkin":
        filepath = request.get("filepath")
        if STATE["checkin_requests"].get(filepath) == request_id:
            STATE["checkin_requests"].pop(filepath, None)
        if (
            filepath == STATE["filepath"]
            and STATE["checkout"] == "checkin_pending"
        ):
            STATE["checkout"] = "checked_in"
            STATE["sync_error"] = ""
    elif action == "release_increment_checkout":
        if (
            request.get("filepath") == STATE["filepath"]
            and STATE["checkout"] == "not_connected"
        ):
            STATE["sync_error"] = ""
    elif action == "file_metadata":
        STATE["unsynced_requests"].discard(request_id)
        STATE["sync_status"] = (
            "unsynced" if STATE["unsynced_requests"] else "synced"
        )
        STATE["sync_error"] = ""
    elif action == "increment" and request_id == STATE["increment_request"]:
        target = request.get("target_filepath")
        source = request.get("source_filepath")
        same_load = request.get("load_generation") == STATE["load_generation"]
        if request.get("release_after_completion"):
            STATE["increment_request"] = ""
        elif request.get("already_saved"):
            STATE["increment_request"] = ""
            if same_load and target == _current_filepath():
                STATE["filepath"] = target
                STATE["checkout"] = "checked_out"
                STATE["sync_error"] = ""
                STATE["power_save_increment_failed_target"] = ""
            elif target:
                _warn_increment(
                    f"PowerSave finished after Blender changed files. "
                    f"Check the checkout for {Path(target).name} in Fossa."
                )
        elif target:
            if (
                not same_load
                or not source
                or source != _current_filepath()
                or source != STATE["filepath"]
                or STATE["checkout"] != "increment_pending"
            ):
                STATE["increment_request"] = ""
                _warn_increment(
                    f"Increment was not saved because Blender changed files. "
                    f"Check the checkout for {Path(target).name} in Fossa."
                )
            elif Path(target).exists() or Path(target).is_symlink():
                STATE["filepath"] = target
                STATE["checkout"] = "increment_save_failed"
                STATE["power_save_increment_failed_target"] = source
                STATE["increment_request"] = ""
                STATE["sync_error"] = (
                    f"Increment was not saved because {Path(target).name} already "
                    "exists. Check in to release the reservation."
                )
                print(STATE["sync_error"], file=sys.stderr)
            else:
                STATE["increment_save_pending"] = target
                STATE["filepath"] = target
                STATE["checkout"] = "checked_out"
                try:
                    save_result = _save_new_file(target)
                except (OSError, RuntimeError) as error:
                    STATE["checkout"] = "increment_save_failed"
                    STATE["sync_error"] = (
                        "Increment is reserved in Fossa but Blender could not save it: "
                        f"{error}. Check the target before retrying."
                    )
                    print(f"Fossa increment save failed: {error}", file=sys.stderr)
                else:
                    if "FINISHED" in save_result and _current_filepath() == target:
                        if STATE["checkout"] != "increment_save_failed":
                            STATE["checkout"] = "checked_out"
                            STATE["sync_error"] = ""
                    else:
                        STATE["checkout"] = "increment_save_failed"
                        STATE["sync_error"] = (
                            "Increment is reserved in Fossa but Blender did not "
                            "confirm it as the open file. Check the target and "
                            "check in to release the reservation."
                        )
                finally:
                    STATE["increment_save_pending"] = ""
                    STATE["increment_request"] = ""
                    if (
                        STATE["checkout"] == "increment_save_failed"
                        and _current_filepath() == source
                    ):
                        STATE["power_save_increment_failed_target"] = source
    try:
        STATE["bridge"].acknowledge(request_id)
    except (OSError, RuntimeError) as error:
        print(f"Fossa could not acknowledge bridge response: {error}", file=sys.stderr)


def _poll_bridge():
    if STATE["shutting_down"]:
        return None
    bridge = STATE["bridge"]
    if bridge is None:
        return (
            BRIDGE_PENDING_POLL_INTERVAL_SECONDS
            if STATE["pending"]
            else 2.0
        )
    _process_launch_command()
    filepath = _current_filepath()
    power_save_increment_pending = any(
        request.get("action") == "increment"
        and request.get("already_saved")
        and request.get("target_filepath") == filepath
        for request in STATE["pending"].values()
    )
    power_save_increment_failed = (
        filepath
        and filepath == STATE["power_save_increment_failed_target"]
    )
    if (
        filepath
        and filepath != STATE["filepath"]
        and not power_save_increment_pending
        and not power_save_increment_failed
    ):
        if STATE["ssot_copy_in_progress"]:
            STATE["filepath"] = filepath
            STATE["checkout"] = "not_connected"
        else:
            STATE["filepath"] = filepath
            STATE["checkout"] = "checkout_pending"
            STATE["checkout_started_at"] = 0.0
            STATE["checkout_baseline"] = {
                "checklist": _current_checklist(),
                "notes": _current_notes(),
            }

    for request_id, request in list(STATE["pending"].items()):
        record = bridge.get(request_id)
        if record is None or record["response"] is None:
            continue
        _handle_response(request_id, request, record["response"])
    if (
        filepath
        and filepath == STATE["filepath"]
        and filepath == _current_filepath()
        and STATE["checkout"] == "checkout_pending"
        and not any(
            request.get("action") in {"checkout", "checkin", "increment"}
            for request in STATE["pending"].values()
        )
    ):
        try:
            _enqueue(
                "checkout",
                {"artist": STATE["artist"], "filepath": filepath},
            )
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
            STATE["checkout"] = "not_connected"
            STATE["checkout_started_at"] = 0.0
            STATE["sync_error"] = (
                f"Fossa could not determine whether {Path(filepath).name} "
                "is in All Files; the file remains open. "
                f"{error}"
            )
        else:
            STATE["checkout_started_at"] = time.monotonic()
    if (
        STATE["checkout"] == "checkout_pending"
        and STATE["filepath"] == _current_filepath()
        and STATE["checkout_started_at"]
        and time.monotonic() - STATE["checkout_started_at"]
        >= CHECKOUT_RESPONSE_TIMEOUT_SECONDS
    ):
        filepath = STATE["filepath"]
        STATE["checkout"] = "not_connected"
        STATE["checkout_started_at"] = 0.0
        STATE["sync_error"] = (
            f"Fossa could not determine whether {Path(filepath).name} is in "
            "All Files; the file remains open while checkout is unverified."
        )
        print(STATE["sync_error"], file=sys.stderr)
    return BRIDGE_PENDING_POLL_INTERVAL_SECONDS if STATE["pending"] else 2.0


def report_open_failure(filepath, message):
    # TODO: Connect Blender's supported open-error reporting path to this bridge action.
    artist = STATE["artist"]
    if not artist:
        return ""
    return _enqueue(
        "open_failure",
        {
            "artist": artist,
            "filepath": str(filepath),
            "message": str(message),
        },
    )


def next_increment_path(filepath):
    match = re.search(r"_(\d+)(?=\.blend$)", filepath, re.IGNORECASE)
    if match is None:
        return ""
    number = int(match.group(1))
    width = len(match.group(1))
    next_number = f"{number + 1:0{width}d}"
    if width == 2 and int(next_number) > 99:
        return ""
    return filepath[: match.start(1)] + next_number + filepath[match.end(1) :]


def is_increment_target(source_filepath, target_filepath):
    source_match = re.search(
        r"_(\d+)(?=\.blend$)",
        source_filepath,
        re.IGNORECASE,
    )
    target_match = re.search(
        r"_(\d+)(?=\.blend$)",
        target_filepath,
        re.IGNORECASE,
    )
    if source_match is None or target_match is None:
        return False
    same_base = (
        source_filepath[: source_match.start(1)]
        == target_filepath[: target_match.start(1)]
        and source_filepath[source_match.end(1) :].casefold()
        == target_filepath[target_match.end(1) :].casefold()
    )
    return same_base and int(target_match.group(1)) > int(source_match.group(1))


class FossaChecklistItem(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty(name="Item")
    checked: bpy.props.BoolProperty(
        name="Checked",
        default=False,
        update=_schedule_metadata_write,
    )


class FOSSA_OT_increment(bpy.types.Operator):
    bl_idname = "fossa.increment_and_save"
    bl_label = "Increment and Save"
    bl_description = "Reserve the next increment in Git, then save it with Blender"
    target_filepath: bpy.props.StringProperty(
        name="Target Filepath",
        options={"HIDDEN"},
    )

    @classmethod
    def poll(cls, context):
        return STATE["checkout"] == "checked_out"

    def execute(self, context):
        if STATE["checkout"] != "checked_out":
            self.report({"ERROR"}, "The current file is not checked out in Fossa")
            return {"CANCELLED"}
        source = STATE["filepath"]
        if not source or source != _current_filepath():
            self.report({"ERROR"}, "The open file does not match the Fossa checkout")
            return {"CANCELLED"}
        target = next_increment_path(source)
        if not target:
            self.report({"ERROR"}, "Could not determine the next increment filename")
            return {"CANCELLED"}
        requested_target = getattr(self, "target_filepath", "") or ""
        if requested_target:
            try:
                target_path = Path(requested_target).expanduser()
                target_path = target_path.parent.resolve() / target_path.name
                source_path = Path(source).expanduser().resolve()
            except (OSError, RuntimeError):
                self.report({"ERROR"}, "Could not resolve the PowerSave target path")
                return {"CANCELLED"}
            if not is_increment_target(str(source_path), str(target_path)):
                self.report(
                    {"ERROR"},
                    "PowerSave target must be a later version of the checked-out file",
                )
                return {"CANCELLED"}
            target = str(target_path)
        target_path = Path(target)
        if target_path.exists() or target_path.is_symlink():
            self.report(
                {"ERROR"},
                f"Increment target already exists and will not be overwritten: {target}",
            )
            return {"CANCELLED"}
        try:
            request_id = _enqueue(
                "increment",
                {
                    "artist": STATE["artist"],
                    "source_filepath": source,
                    "target_filepath": target,
                    "checklist": _current_checklist(),
                    "notes": STATE["notes"],
                    "already_saved": False,
                },
            )
        except (OSError, ValueError, RuntimeError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        STATE["pending"][request_id]["target_filepath"] = target
        STATE["increment_request"] = request_id
        STATE["checkout"] = "increment_pending"
        return {"FINISHED"}


class FossaScenePanel(bpy.types.Panel):
    bl_label = "Fossa Metadata"
    bl_idname = "SCENE_PT_fossa_metadata"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"

    def draw(self, context):
        layout = self.layout
        layout.label(text=f"Artist: {STATE['artist'] or 'Set in Fossa'}")
        layout.label(text=f"Connection: {STATE['checkout'].replace('_', ' ').title()}")
        layout.label(text=f"Metadata sync: {STATE['sync_status'].title()}")
        if STATE["checkout"] == "checked_out":
            layout.label(text="Checked out to you; check-in is automatic.")
        if STATE["sync_error"]:
            layout.label(text=STATE["sync_error"], icon="ERROR")
        if STATE["increment_warning"]:
            layout.label(text=STATE["increment_warning"], icon="ERROR")
        if STATE["checkout"] in {"checkout_pending", "increment_pending", "checkin_pending"}:
            layout.label(text="Waiting for Fossa to synchronize metadata...")
        elif STATE["checkout"] == "failed":
            layout.label(text="Checkout failed. Do not edit this file.")

        items = getattr(context.window_manager, "fossa_checklist", ())
        if items:
            layout.label(text="SSOT Checklist")
            for item in items:
                layout.prop(item, "checked", text=item.name)
        layout.label(text="Notes")
        layout.prop(context.window_manager, "fossa_notes", text="")

        increment_row = layout.row()
        increment_row.enabled = STATE["checkout"] == "checked_out"
        increment_row.operator("fossa.increment_and_save")


@persistent
def _load_pre(_unused):
    STATE["load_generation"] += 1
    STATE["load_snapshot"] = {
        "filepath": STATE["filepath"],
        "checkout": STATE["checkout"],
        "checklist": _current_checklist(),
        "notes": _current_notes(),
    }


@persistent
def _load_post(_unused):
    bpy.app.driver_namespace[POWERSAVE_CHECKOUT_STATE_KEY] = _powersave_checkout_state
    bpy.app.driver_namespace[POWERSAVE_SAVE_NEW_KEY] = _powersave_unmanaged
    filepath = _current_filepath()
    snapshot = STATE["load_snapshot"]
    STATE["load_snapshot"] = None
    if STATE["ssot_copy_in_progress"]:
        STATE["filepath"] = filepath
        STATE["checkout"] = "not_connected"
        return
    if (
        isinstance(snapshot, dict)
        and snapshot.get("filepath")
        and snapshot["filepath"] != filepath
        and snapshot.get("checkout") in {"checked_out", "increment_save_failed"}
    ):
        try:
            request_id = _queue_checkin(
                snapshot["filepath"],
                snapshot.get("checklist"),
                snapshot.get("notes"),
            )
            if not request_id:
                raise RuntimeError("no check-in request was created")
        except (OSError, RuntimeError, sqlite3.Error, TypeError, ValueError) as error:
            STATE["sync_error"] = (
                "Fossa could not automatically check in the previous file; "
                f"its checkout remains active: {error}"
            )
            print(STATE["sync_error"], file=sys.stderr)
    STATE["filepath"] = ""
    STATE["checkout"] = "not_connected"
    STATE["checkout_started_at"] = 0.0
    _load_metadata({})
    STATE["metadata_dirty"] = False
    if filepath:
        STATE["power_save_increment_failed_target"] = ""
        _poll_bridge()


def _queue_power_save_increment(target_filepath):
    source = STATE["filepath"]
    if (
        STATE["checkout"] != "checked_out"
        or not STATE["artist"]
        or not source
        or STATE["increment_request"]
    ):
        return False
    try:
        target = str(Path(target_filepath).expanduser().resolve())
        normalized_source = str(Path(source).expanduser().resolve())
    except (OSError, RuntimeError):
        return False
    if (
        not is_increment_target(normalized_source, target)
        or not Path(target).is_file()
    ):
        return False

    checklist = _current_checklist()
    notes = _current_notes()
    try:
        request_id = _enqueue(
            "increment",
            {
                "artist": STATE["artist"],
                "source_filepath": source,
                "target_filepath": target,
                "checklist": checklist,
                "notes": notes,
                "already_saved": True,
            },
        )
    except (OSError, RuntimeError, sqlite3.Error, TypeError, ValueError) as error:
        STATE["checkout"] = "increment_save_failed"
        STATE["power_save_increment_failed_target"] = target
        STATE["sync_error"] = (
            "PowerSave created the next version, but Fossa could not queue the "
            f"checkout move: {error}"
        )
        print(STATE["sync_error"], file=sys.stderr)
        return True

    STATE["increment_request"] = request_id
    STATE["checkout"] = "increment_pending"
    STATE["sync_error"] = ""
    return True


@persistent
def _save_post(_unused):
    filepath = _current_filepath()
    if filepath and filepath != STATE["filepath"]:
        if _queue_power_save_increment(filepath):
            return
        if _is_local_copy(filepath):
            source = STATE["filepath"]
            if source and STATE["checkout"] == "increment_pending":
                try:
                    _queue_increment_checkout_release(filepath)
                except (
                    OSError,
                    RuntimeError,
                    sqlite3.Error,
                    TypeError,
                    ValueError,
                ) as error:
                    STATE["sync_error"] = (
                        "The local copy was saved, but Fossa could not queue "
                        f"the increment checkout release: {error}"
                    )
                    print(STATE["sync_error"], file=sys.stderr)
                else:
                    STATE["sync_error"] = ""
            elif source and STATE["checkout"] in {
                "checked_out",
                "increment_save_failed",
            }:
                try:
                    request_id = _queue_checkin(
                        source,
                        _current_checklist(),
                        _current_notes(),
                    )
                    if not request_id:
                        raise RuntimeError("no check-in request was created")
                except (
                    OSError,
                    RuntimeError,
                    sqlite3.Error,
                    TypeError,
                    ValueError,
                ) as error:
                    STATE["sync_error"] = (
                        "The local copy was saved, but Fossa could not check in "
                        f"{Path(source).name}: {error}"
                    )
                    print(STATE["sync_error"], file=sys.stderr)
                else:
                    STATE["sync_error"] = ""
            STATE["filepath"] = filepath
            STATE["checkout"] = "not_connected"
            STATE["checkout_started_at"] = 0.0
            return
    if filepath and filepath == STATE["filepath"]:
        _queue_file_metadata()


@persistent
def _save_pre(_unused):
    if not STATE["ssot_copy_in_progress"]:
        _store_local_metadata()


@persistent
def _exit_pre(*_unused):
    STATE["shutting_down"] = True
    if (
        STATE["checkout"] not in {"checked_out", "increment_save_failed"}
        or not STATE["artist"]
        or not STATE["filepath"]
        or STATE["bridge"] is None
        or STATE["filepath"] in STATE["checkin_requests"]
    ):
        return
    try:
        _store_local_metadata()
        request_id = _queue_checkin(
            STATE["filepath"],
            _current_checklist(),
            STATE["notes"],
        )
        if not request_id:
            raise RuntimeError("no check-in request was created")
    except (OSError, RuntimeError, sqlite3.Error, TypeError, ValueError) as error:
        print(f"Fossa could not queue check-in before Blender exit: {error}", file=sys.stderr)
        return
    STATE["checkout"] = "checkin_pending"


@persistent
def _save_incremental_post(*_unused):
    target = STATE["increment_save_pending"]
    if not target:
        return
    filepath = _current_filepath()
    if filepath:
        STATE["filepath"] = filepath
    try:
        normalized_target = str(Path(target).expanduser().resolve())
    except (OSError, RuntimeError):
        normalized_target = target
    if filepath == normalized_target:
        STATE["checkout"] = "checked_out"
        STATE["sync_error"] = ""
        _queue_file_metadata()
    STATE["increment_save_pending"] = ""


@persistent
def _save_incremental_fail(*_unused):
    if not STATE["increment_save_pending"]:
        return
    STATE["checkout"] = "increment_save_failed"
    STATE["sync_error"] = (
        "Increment is reserved in Fossa but Blender could not save it. "
        "Check in to release the reservation."
    )
    STATE["increment_save_pending"] = ""


CLASSES = (
    FossaChecklistItem,
    FOSSA_OT_increment,
    FossaScenePanel,
)

HANDLER_BINDINGS = (
    ("load_pre", _load_pre),
    ("load_post", _load_post),
    ("save_post", _save_post),
    ("save_pre", _save_pre),
    ("exit_pre", _exit_pre),
    ("save_incremental_post", _save_incremental_post),
    ("save_incremental_fail", _save_incremental_fail),
)

REQUIRED_CUSTOM_HANDLERS = (
    "exit_pre",
    "save_incremental_post",
)


def register():
    STATE["shutting_down"] = False
    missing_handlers = [
        handler_name
        for handler_name in REQUIRED_CUSTOM_HANDLERS
        if not hasattr(bpy.app.handlers, handler_name)
    ]
    if missing_handlers:
        raise RuntimeError(
            "Fossa startup scripts require the custom Blender handlers: "
            + ", ".join(missing_handlers)
        )
    bpy.app.driver_namespace[POWERSAVE_CHECKOUT_STATE_KEY] = _powersave_checkout_state
    bpy.app.driver_namespace[POWERSAVE_SAVE_NEW_KEY] = _powersave_unmanaged
    if STATE["bridge"] is None:
        STATE["bridge"] = LocalMetadataBridge()
    STATE["artist"] = _read_artist()
    try:
        separator = sys.argv.index("--")
        if (
            separator + 2 < len(sys.argv)
            and sys.argv[separator + 1] == "--fossa-command-id"
        ):
            STATE["launch_command_id"] = sys.argv[separator + 2]
    except ValueError:
        STATE["launch_command_id"] = ""
    if STATE["artist"]:
        for request in STATE["bridge"].requests_for_artist(STATE["artist"]):
            request_id = request["request_id"]
            payload = request["payload"]
            if request["action"] in {"checkout", "checkin", "increment"}:
                # Another Blender session may still own this request. Never replay it.
                target = payload.get("target_filepath") or payload.get("filepath")
                label = Path(target).name if isinstance(target, str) else "the file"
                _warn_increment(
                    f"A pending {request['action']} for {label} belongs to another "
                    "or previous Blender session. If it has closed, check its "
                    "checkout in Fossa."
                )
                continue
            pending = {"action": request["action"]}
            if isinstance(payload.get("filepath"), str):
                pending["filepath"] = payload["filepath"]
            if isinstance(payload.get("target_filepath"), str):
                pending["target_filepath"] = payload["target_filepath"]
            STATE["pending"][request_id] = pending
            if request["action"] == "checkin":
                filepath = payload.get("filepath")
                if isinstance(filepath, str):
                    STATE["checkin_requests"][filepath] = request_id
            elif request["action"] == "checkout":
                STATE["checkout_started_at"] = time.monotonic()
            response = request["response"]
            if isinstance(response, dict) and response.get("status") == "unsynced":
                STATE["unsynced_requests"].add(request_id)
        if STATE["unsynced_requests"]:
            STATE["sync_status"] = "unsynced"
    for cls in CLASSES:
        try:
            bpy.utils.register_class(cls)
        except ValueError:
            pass
    bpy.types.WindowManager.fossa_checklist = bpy.props.CollectionProperty(
        type=FossaChecklistItem
    )
    bpy.types.WindowManager.fossa_notes = bpy.props.StringProperty(
        name="Fossa Notes",
        update=_schedule_metadata_write,
    )
    for handler_name, callback in HANDLER_BINDINGS:
        handlers = getattr(bpy.app.handlers, handler_name, None)
        if handlers is not None and callback not in handlers:
            handlers.append(callback)
    if not bpy.app.timers.is_registered(_poll_bridge):
        bpy.app.timers.register(_poll_bridge, first_interval=1.0, persistent=True)


def unregister():
    if (
        bpy.app.driver_namespace.get(POWERSAVE_CHECKOUT_STATE_KEY)
        is _powersave_checkout_state
    ):
        del bpy.app.driver_namespace[POWERSAVE_CHECKOUT_STATE_KEY]
    if bpy.app.driver_namespace.get(POWERSAVE_SAVE_NEW_KEY) is _powersave_unmanaged:
        del bpy.app.driver_namespace[POWERSAVE_SAVE_NEW_KEY]
    for handler_name, callback in HANDLER_BINDINGS:
        handlers = getattr(bpy.app.handlers, handler_name, None)
        if handlers is not None and callback in handlers:
            handlers.remove(callback)
    if bpy.app.timers.is_registered(_poll_bridge):
        bpy.app.timers.unregister(_poll_bridge)
    for name in ("fossa_checklist", "fossa_notes"):
        if hasattr(bpy.types.WindowManager, name):
            delattr(bpy.types.WindowManager, name)
    for cls in reversed(CLASSES):
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:
            pass
    STATE["bridge"] = None


if __name__ == "__main__":
    register()
