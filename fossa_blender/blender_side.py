import json
import re
import sqlite3
import sys
from pathlib import Path

import bpy
from bpy.app.handlers import persistent

try:
    from .local_bridge import LocalMetadataBridge, fossa_app_data_path
except ImportError:
    from local_bridge import LocalMetadataBridge, fossa_app_data_path


bl_info = {
    "name": "Fossa Metadata Connector",
    "author": "Fossa",
    "version": (0, 2, 0),
    "blender": (3, 6, 0),
    "category": "System",
}

STATE = {
    "bridge": None,
    "artist": "",
    "filepath": "",
    "checkout": "not_connected",
    "checklist": {},
    "notes": "",
    "sync_status": "synced",
    "sync_error": "",
    "unsynced_requests": set(),
    "loading_metadata": False,
    "metadata_timer": False,
    "pending": {},
    "checkin_request": "",
    "increment_request": "",
    "launch_command_id": "",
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
    return request_id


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
    if STATE["loading_metadata"] or STATE["metadata_timer"]:
        return
    STATE["metadata_timer"] = True

    def flush():
        STATE["metadata_timer"] = False
        _queue_file_metadata()
        return None

    bpy.app.timers.register(flush, first_interval=0.5)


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

        result = bpy.ops.wm.save_as_mainfile(filepath=str(target))
        if "FINISHED" not in result:
            raise RuntimeError(f"Blender did not save the new file: {result}")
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
        print(f"Fossa file creation failed: {error}", file=sys.stderr)
    finally:
        STATE["launch_command_id"] = ""


def _load_metadata(metadata):
    checklist = metadata.get("checklist", {})
    if not isinstance(checklist, dict):
        checklist = {}
    if "checklist" not in metadata:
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
            STATE["checkout"] = "failed"
        elif action in {"increment", "checkin"}:
            STATE["checkout"] = "checked_out"
            if action == "increment":
                STATE["increment_request"] = ""
            else:
                STATE["checkin_request"] = ""
        print(f"Fossa {action} failed: {response.get('error', 'unknown error')}")
    elif action == "checkout":
        metadata = result.get("file_metadata", {})
        _load_metadata(metadata if isinstance(metadata, dict) else {})
        STATE["checkout"] = "checked_out"
        if (
            isinstance(metadata, dict)
            and "checklist" not in metadata
            and STATE["checklist"]
        ):
            _queue_file_metadata()
    elif action == "file_metadata":
        STATE["unsynced_requests"].discard(request_id)
        STATE["sync_status"] = (
            "unsynced" if STATE["unsynced_requests"] else "synced"
        )
        STATE["sync_error"] = ""
    elif action == "increment" and request_id == STATE["increment_request"]:
        target = request.get("target_filepath")
        if target:
            STATE["filepath"] = target
            STATE["checkout"] = "checked_out"
            try:
                save_result = bpy.ops.wm.save_as_mainfile(filepath=target)
            except RuntimeError as error:
                STATE["checkout"] = "increment_save_failed"
                STATE["sync_error"] = (
                    "Increment is reserved in Fossa but Blender could not save it: "
                    f"{error}"
                )
                print(f"Fossa increment save failed: {error}", file=sys.stderr)
            else:
                if "FINISHED" in save_result:
                    STATE["checkout"] = "checked_out"
                    STATE["sync_error"] = ""
                else:
                    STATE["checkout"] = "increment_save_failed"
                    STATE["sync_error"] = (
                        "Increment is reserved in Fossa but Blender did not save it. "
                        "Check in to release the reservation."
                    )
    elif action == "checkin" and request_id == STATE["checkin_request"]:
        STATE["checkout"] = "checked_in"
        STATE["checkin_request"] = ""
        bpy.ops.wm.read_homefile(use_empty=True)
    try:
        STATE["bridge"].acknowledge(request_id)
    except (OSError, RuntimeError) as error:
        print(f"Fossa could not acknowledge bridge response: {error}", file=sys.stderr)


def _poll_bridge():
    bridge = STATE["bridge"]
    if bridge is None:
        return 2.0
    _process_launch_command()
    filepath = _current_filepath()
    if filepath and filepath != STATE["filepath"]:
        if not STATE["artist"]:
            STATE["checkout"] = "not_connected"
            return 2.0
        STATE["filepath"] = filepath
        STATE["checkout"] = "checkout_pending"
        try:
            request_id = _enqueue(
                "checkout",
                {"artist": STATE["artist"], "filepath": filepath},
            )
            STATE["pending"][request_id]["filepath"] = filepath
        except (OSError, ValueError, RuntimeError) as error:
            STATE["checkout"] = "failed"
            print(f"Fossa checkout request failed: {error}", file=sys.stderr)

    for request_id, request in list(STATE["pending"].items()):
        record = bridge.get(request_id)
        if record is None or record["response"] is None:
            continue
        _handle_response(request_id, request, record["response"])
    return 2.0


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

    def execute(self, context):
        if STATE["checkout"] != "checked_out":
            self.report({"ERROR"}, "The current file is not checked out in Fossa")
            return {"CANCELLED"}
        source = STATE["filepath"]
        target = next_increment_path(source)
        if not target:
            self.report({"ERROR"}, "Could not determine the next increment filename")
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
                },
            )
        except (OSError, ValueError, RuntimeError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        STATE["pending"][request_id]["target_filepath"] = target
        STATE["increment_request"] = request_id
        STATE["checkout"] = "increment_pending"
        return {"FINISHED"}


class FOSSA_OT_checkin(bpy.types.Operator):
    bl_idname = "fossa.checkin_and_close"
    bl_label = "Check In and Close"
    bl_description = "Synchronize metadata, then close the Blender file"

    def execute(self, context):
        if STATE["checkout"] not in {"checked_out", "increment_save_failed"}:
            self.report({"ERROR"}, "The current file is not checked out in Fossa")
            return {"CANCELLED"}
        try:
            request_id = _enqueue(
                "checkin",
                {
                    "artist": STATE["artist"],
                    "filepath": STATE["filepath"],
                    "checklist": _current_checklist(),
                    "notes": STATE["notes"],
                },
            )
        except (OSError, ValueError, RuntimeError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        STATE["checkin_request"] = request_id
        STATE["checkout"] = "checkin_pending"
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
        if STATE["sync_error"]:
            layout.label(text=STATE["sync_error"], icon="ERROR")
        if STATE["checkout"] in {"checkout_pending", "increment_pending", "checkin_pending"}:
            layout.label(text="Waiting for Fossa to synchronize metadata...")
        elif STATE["checkout"] == "failed":
            layout.label(text="Checkout failed. Do not edit this file.")

        items = getattr(context.window_manager, "fossa_checklist", ())
        if items:
            layout.label(text="Checklist")
            for item in items:
                layout.prop(item, "checked", text=item.name)
        layout.label(text="Notes")
        layout.prop(context.window_manager, "fossa_notes", text="")

        increment_row = layout.row()
        increment_row.enabled = STATE["checkout"] == "checked_out"
        increment_row.operator("fossa.increment_and_save")
        checkin_row = layout.row()
        checkin_row.enabled = STATE["checkout"] in {
            "checked_out",
            "increment_save_failed",
        }
        checkin_row.operator("fossa.checkin_and_close")


@persistent
def _load_post(_unused):
    # TODO: Detect editor file closure safely; Blender 4.4 does not provide the old exit_pre hook.
    filepath = _current_filepath()
    if filepath:
        STATE["filepath"] = ""
        _load_metadata({})
        _poll_bridge()


@persistent
def _save_post(_unused):
    filepath = _current_filepath()
    if filepath and filepath == STATE["filepath"]:
        _queue_file_metadata()


@persistent
def _save_pre(_unused):
    _store_local_metadata()


CLASSES = (
    FossaChecklistItem,
    FOSSA_OT_increment,
    FOSSA_OT_checkin,
    FossaScenePanel,
)


def register():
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
            pending = {"action": request["action"]}
            if isinstance(payload.get("filepath"), str):
                pending["filepath"] = payload["filepath"]
            if isinstance(payload.get("target_filepath"), str):
                pending["target_filepath"] = payload["target_filepath"]
            STATE["pending"][request_id] = pending
            if request["action"] == "checkin":
                STATE["checkin_request"] = request_id
            elif request["action"] == "increment":
                STATE["increment_request"] = request_id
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
    if _load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_load_post)
    if _save_post not in bpy.app.handlers.save_post:
        bpy.app.handlers.save_post.append(_save_post)
    if _save_pre not in bpy.app.handlers.save_pre:
        bpy.app.handlers.save_pre.append(_save_pre)
    if not bpy.app.timers.is_registered(_poll_bridge):
        bpy.app.timers.register(_poll_bridge, first_interval=1.0, persistent=True)


def unregister():
    if _load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_load_post)
    if _save_post in bpy.app.handlers.save_post:
        bpy.app.handlers.save_post.remove(_save_post)
    if _save_pre in bpy.app.handlers.save_pre:
        bpy.app.handlers.save_pre.remove(_save_pre)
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
