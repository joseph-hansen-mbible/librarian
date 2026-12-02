import importlib
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

from fossa_blender.local_bridge import LocalMetadataBridge


class BlenderFileCreationTests(unittest.TestCase):
    # TODO: Run this flow with the custom Blender startup scripts enabled.
    # TODO: Validate concurrent creation and checkout behavior on the macOS network share.
    def test_blender_command_saves_and_persists_initial_checklist(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            project_directory = root / "project"
            project_directory.mkdir()
            filepath = project_directory / "new_asset.blend"
            bridge = LocalMetadataBridge(root / "bridge.sqlite3")
            command_id = bridge.enqueue_blender_command(
                "create_file",
                {
                    "filepath": str(filepath),
                    "checklist": {"Geometry is ready": False},
                    "metadata": {
                        "action": "Work on a prop",
                        "checklist": {"Geometry is ready": False},
                        "status": "wip",
                    },
                },
                command_id="create-asset",
            )

            class ChecklistCollection(list):
                def add(self):
                    item = types.SimpleNamespace(name="", checked=False)
                    self.append(item)
                    return item

            checklist_items = ChecklistCollection()
            scene = {}
            window_manager = types.SimpleNamespace(
                fossa_checklist=checklist_items,
                fossa_notes="",
            )
            save_calls = []
            open_calls = []
            homefile_calls = []

            def save_as_mainfile(filepath):
                save_calls.append(filepath)
                Path(filepath).write_bytes(b"Blender test file")
                bpy.data.filepath = filepath
                return {"FINISHED"}

            def open_mainfile(filepath):
                open_calls.append(filepath)
                bpy.data.filepath = filepath
                return {"FINISHED"}

            def read_homefile(**_kwargs):
                homefile_calls.append(_kwargs)
                bpy.data.filepath = ""
                return {"FINISHED"}

            bpy = types.ModuleType("bpy")
            bpy.types = types.SimpleNamespace(
                PropertyGroup=type("PropertyGroup", (), {}),
                Operator=type("Operator", (), {}),
                Panel=type("Panel", (), {}),
                WindowManager=type("WindowManager", (), {}),
            )
            bpy.props = types.SimpleNamespace(
                StringProperty=lambda **_kwargs: None,
                BoolProperty=lambda **_kwargs: None,
            )
            bpy.context = types.SimpleNamespace(
                scene=scene,
                window_manager=window_manager,
            )
            bpy.data = types.SimpleNamespace(filepath="", is_dirty=False)
            bpy.ops = types.SimpleNamespace(
                wm=types.SimpleNamespace(
                    save_as_mainfile=save_as_mainfile,
                    open_mainfile=open_mainfile,
                    read_homefile=read_homefile,
                ),
            )
            bpy_app = types.ModuleType("bpy.app")
            bpy_handlers = types.ModuleType("bpy.app.handlers")
            bpy_handlers.persistent = lambda function: function
            bpy_app.handlers = bpy_handlers
            bpy.app = bpy_app

            with patch.dict(
                sys.modules,
                {
                    "bpy": bpy,
                    "bpy.app": bpy_app,
                    "bpy.app.handlers": bpy_handlers,
                },
            ):
                startup_scripts = importlib.import_module("fossa_blender.blender_side")
                try:
                    stderr = io.StringIO()
                    with redirect_stderr(stderr):
                        startup_scripts.STATE["bridge"] = bridge
                        startup_scripts.STATE["launch_command_id"] = command_id
                        startup_scripts._process_launch_command()
                        registration = bridge.claim_next()
                        self.assertEqual(registration["action"], "register_file")
                        self.assertEqual(
                            registration["payload"]["metadata"]["action"],
                            "Work on a prop",
                        )
                        self.assertEqual(
                            json.loads(scene["_fossa_initial_checklist"]),
                            {"Geometry is ready": False},
                        )
                        existing_command_id = bridge.enqueue_blender_command(
                            "create_file",
                            {
                                "filepath": str(filepath),
                                "checklist": {},
                            },
                            command_id="existing-asset",
                        )
                        startup_scripts.STATE["launch_command_id"] = existing_command_id
                        startup_scripts._process_launch_command()

                        ssot_target = project_directory / "new_asset_ssot.blend"
                        ssot_command_id = bridge.enqueue_blender_command(
                            "create_ssot_copy",
                            {
                                "source_filepath": str(filepath),
                                "target_filepath": str(ssot_target),
                                "promotion_id": "promotion-1",
                            },
                            command_id="ssot-copy",
                        )
                        startup_scripts.STATE["launch_command_id"] = ssot_command_id
                        startup_scripts._process_launch_command()
                        self.assertEqual(
                            scene["_fossa_ssot_promotion_id"],
                            "promotion-1",
                        )
                        self.assertEqual(
                            bridge.get_blender_command(ssot_command_id)["status"],
                            "completed",
                        )
                        self.assertEqual(open_calls, [str(filepath)])

                        open_command_id = bridge.enqueue_blender_command(
                            "open_file",
                            {"filepath": str(filepath)},
                            command_id="open-existing-file",
                        )
                        startup_scripts.STATE["launch_command_id"] = (
                            open_command_id
                        )
                        startup_scripts._process_launch_command()
                        self.assertEqual(
                            bridge.get_blender_command(open_command_id)["status"],
                            "completed",
                        )
                        missing_open_id = bridge.enqueue_blender_command(
                            "open_file",
                            {
                                "filepath": str(
                                    project_directory / "missing.blend"
                                )
                            },
                            command_id="open-missing-file",
                        )
                        startup_scripts.STATE["launch_command_id"] = missing_open_id
                        startup_scripts._process_launch_command()
                        self.assertEqual(
                            bridge.get_blender_command(missing_open_id)["status"],
                            "failed",
                        )
                        self.assertEqual(
                            open_calls,
                            [str(filepath), str(filepath)],
                        )

                        existing_ssot_target = (
                            project_directory / "existing_ssot.blend"
                        )
                        existing_ssot_target.write_bytes(b"Do not overwrite")
                        failed_ssot_command = bridge.enqueue_blender_command(
                            "create_ssot_copy",
                            {
                                "source_filepath": str(filepath),
                                "target_filepath": str(existing_ssot_target),
                                "promotion_id": "promotion-2",
                            },
                            command_id="ssot-copy-existing",
                        )
                        startup_scripts.STATE["launch_command_id"] = (
                            failed_ssot_command
                        )
                        startup_scripts._process_launch_command()
                        self.assertEqual(
                            bridge.get_blender_command(
                                failed_ssot_command
                            )["status"],
                            "failed",
                        )
                        self.assertEqual(
                            existing_ssot_target.read_bytes(),
                            b"Do not overwrite",
                        )
                        checklist_items[0].checked = True
                        window_manager.fossa_notes = "Offline notes"
                        startup_scripts._save_pre(None)
                        checklist_items.clear()
                        window_manager.fossa_notes = ""
                        startup_scripts._load_metadata({"checklist": {}})
                        self.assertEqual(
                            [(item.name, item.checked) for item in checklist_items],
                            [("Geometry is ready", True)],
                        )
                        self.assertEqual(
                            window_manager.fossa_notes,
                            "Offline notes",
                        )

                        startup_scripts.STATE.update(
                            {
                                "artist": "Test Artist",
                                "filepath": str(filepath),
                                "checkout": "increment_pending",
                                "checkin_requests": {},
                                "increment_save_pending": str(filepath),
                                "loading_metadata": False,
                            }
                        )
                        bpy.data.filepath = str(filepath)
                        startup_scripts._save_incremental_post(None)
                        self.assertEqual(
                            startup_scripts.STATE["checkout"],
                            "checked_out",
                        )

                        startup_scripts.STATE["increment_save_pending"] = (
                            str(project_directory / "asset_02.blend")
                        )
                        startup_scripts._save_incremental_fail(None)
                        self.assertEqual(
                            startup_scripts.STATE["checkout"],
                            "increment_save_failed",
                        )

                        reserved_source = project_directory / "reserved_01.blend"
                        reserved_target = project_directory / "reserved_02.blend"
                        startup_scripts.STATE.update(
                            {
                                "artist": "Test Artist",
                                "filepath": str(reserved_source.resolve()),
                                "checkout": "checked_out",
                                "pending": {},
                                "increment_request": "",
                            }
                        )
                        reserved_operator = startup_scripts.FOSSA_OT_increment()
                        reserved_operator.target_filepath = str(reserved_target)
                        reserved_operator.report = lambda *_args: None
                        self.assertTrue(
                            startup_scripts.FOSSA_OT_increment.poll(None)
                        )
                        self.assertEqual(
                            reserved_operator.execute(None),
                            {"FINISHED"},
                        )
                        reserved_request = bridge.get(
                            startup_scripts.STATE["increment_request"]
                        )
                        self.assertEqual(reserved_request["action"], "increment")
                        self.assertTrue(
                            startup_scripts.is_increment_target(
                                str(reserved_source.resolve()),
                                str(
                                    (project_directory / "reserved_04.blend").resolve()
                                ),
                            )
                        )
                        self.assertFalse(
                            startup_scripts.is_increment_target(
                                str(reserved_source.resolve()),
                                str(
                                    (project_directory / "different_02.blend").resolve()
                                ),
                            )
                        )
                        self.assertEqual(
                            reserved_request["payload"]["target_filepath"],
                            str(reserved_target.resolve()),
                        )

                        powersave_source = project_directory / "powersave_01.blend"
                        powersave_target = project_directory / "powersave_02.blend"
                        powersave_source.write_bytes(b"Source Blender file")
                        powersave_target.write_bytes(b"PowerSave output")
                        startup_scripts.STATE.update(
                            {
                                "artist": "Test Artist",
                                "filepath": str(powersave_source.resolve()),
                                "checkout": "checked_out",
                                "pending": {},
                                "checkin_requests": {},
                                "increment_request": "",
                                "power_save_increment_failed_target": "",
                                "shutting_down": False,
                            }
                        )
                        bpy.data.filepath = str(powersave_target)
                        startup_scripts._save_post(str(powersave_target))
                        powersave_request_id = startup_scripts.STATE[
                            "increment_request"
                        ]
                        powersave_request = bridge.get(powersave_request_id)
                        self.assertEqual(powersave_request["action"], "increment")
                        self.assertEqual(
                            powersave_request["payload"]["source_filepath"],
                            str(powersave_source.resolve()),
                        )
                        self.assertEqual(
                            powersave_request["payload"]["target_filepath"],
                            str(powersave_target.resolve()),
                        )
                        self.assertEqual(
                            startup_scripts.STATE["checkout"],
                            "increment_pending",
                        )
                        save_call_count = len(save_calls)
                        claimed_request = bridge.claim_next()
                        while (
                            claimed_request
                            and claimed_request["request_id"] != powersave_request_id
                        ):
                            bridge.complete(claimed_request["request_id"], {})
                            claimed_request = bridge.claim_next()
                        self.assertIsNotNone(claimed_request)
                        self.assertEqual(
                            claimed_request["request_id"],
                            powersave_request_id,
                        )
                        bridge.complete(powersave_request_id, {})
                        startup_scripts._poll_bridge()
                        self.assertEqual(
                            startup_scripts.STATE["filepath"],
                            str(powersave_target.resolve()),
                        )
                        self.assertEqual(
                            startup_scripts.STATE["checkout"],
                            "checked_out",
                        )
                        self.assertEqual(len(save_calls), save_call_count)

                        startup_scripts._exit_pre(None)
                        powersave_checkin_id = startup_scripts.STATE[
                            "checkin_requests"
                        ][str(powersave_target.resolve())]
                        self.assertEqual(
                            bridge.get(powersave_checkin_id)["action"],
                            "checkin",
                        )
                        self.assertEqual(
                            bridge.get(powersave_checkin_id)["payload"]["filepath"],
                            str(powersave_target.resolve()),
                        )
                        startup_scripts.STATE.update(
                            {
                                "shutting_down": False,
                                "pending": {},
                                "checkin_requests": {},
                            }
                        )

                        def run_reserved_increment(source, target):
                            source.write_bytes(b"Source Blender file")
                            startup_scripts.STATE.update(
                                {
                                    "artist": "Test Artist",
                                    "filepath": str(source.resolve()),
                                    "checkout": "checked_out",
                                    "pending": {},
                                    "increment_request": "",
                                    "checkin_requests": {},
                                }
                            )
                            bpy.data.filepath = str(source.resolve())
                            increment = startup_scripts.FOSSA_OT_increment()
                            increment.target_filepath = str(target)
                            increment.report = lambda *_args: None
                            self.assertEqual(increment.execute(None), {"FINISHED"})
                            request_id = startup_scripts.STATE["increment_request"]
                            claimed = bridge.claim_next()
                            while (
                                claimed
                                and claimed["request_id"] != request_id
                            ):
                                bridge.complete(claimed["request_id"], {})
                                claimed = bridge.claim_next()
                            self.assertIsNotNone(claimed)
                            bridge.complete(request_id, {})
                            startup_scripts._poll_bridge()
                            self.assertEqual(
                                startup_scripts.STATE["filepath"],
                                str(target.resolve()),
                            )
                            self.assertEqual(
                                startup_scripts.STATE["checkout"],
                                "checked_out",
                            )
                            self.assertFalse(
                                startup_scripts.STATE["increment_request"]
                            )
                            self.assertTrue(target.is_file())

                        first_source = project_directory / "sequence_01.blend"
                        second_source = project_directory / "sequence_02.blend"
                        third_source = project_directory / "sequence_03.blend"
                        run_reserved_increment(first_source, second_source)
                        run_reserved_increment(second_source, third_source)
                        startup_scripts._exit_pre(None)
                        sequence_checkin_id = startup_scripts.STATE[
                            "checkin_requests"
                        ][str(third_source.resolve())]
                        self.assertEqual(
                            bridge.get(sequence_checkin_id)["action"],
                            "checkin",
                        )
                        self.assertEqual(
                            bridge.get(sequence_checkin_id)["payload"]["filepath"],
                            str(third_source.resolve()),
                        )
                        startup_scripts.STATE.update(
                            {
                                "shutting_down": False,
                                "pending": {},
                                "checkin_requests": {},
                            }
                        )

                        increment_source = project_directory / "asset_01.blend"
                        increment_target = project_directory / "asset_02.blend"
                        increment_target.write_bytes(b"existing Blender asset")
                        startup_scripts.STATE.update(
                            {
                                "artist": "Test Artist",
                                "filepath": str(increment_source),
                                "checkout": "checked_out",
                            }
                        )
                        increment_operator = startup_scripts.FOSSA_OT_increment()
                        reports = []
                        increment_operator.report = (
                            lambda levels, message: reports.append((levels, message))
                        )
                        self.assertEqual(
                            increment_operator.execute(None),
                            {"CANCELLED"},
                        )
                        self.assertIn("will not be overwritten", reports[0][1])
                        self.assertFalse(startup_scripts.STATE["increment_request"])

                        previous_file = str(increment_source.resolve())
                        next_file = str((project_directory / "next_asset.blend").resolve())
                        startup_scripts.STATE["checkout"] = "checked_out"
                        startup_scripts.STATE["filepath"] = previous_file
                        startup_scripts.STATE["pending"] = {}
                        startup_scripts.STATE["checkin_requests"] = {}
                        bpy.data.filepath = previous_file
                        bpy.data.is_dirty = False
                        startup_scripts._load_pre(None)
                        bpy.data.filepath = next_file
                        startup_scripts._load_post(None)
                        checkin_request_id = startup_scripts.STATE[
                            "checkin_requests"
                        ][previous_file]
                        self.assertTrue(checkin_request_id)
                        self.assertEqual(
                            bridge.get(checkin_request_id)["action"],
                            "checkin",
                        )
                        self.assertFalse(hasattr(startup_scripts, "FOSSA_OT_checkin"))
                        self.assertEqual(
                            [
                                pending["action"]
                                for pending in startup_scripts.STATE["pending"].values()
                            ],
                            ["checkin", "checkout"],
                        )
                        startup_scripts._handle_response(
                            checkin_request_id,
                            {
                                "action": "checkin",
                                "filepath": previous_file,
                            },
                            {"status": "completed", "result": {}},
                        )
                        self.assertEqual(startup_scripts.STATE["filepath"], next_file)
                        self.assertEqual(bpy.data.filepath, next_file)

                        startup_scripts.STATE["checkout"] = "checked_out"
                        bpy.data.is_dirty = True
                        startup_scripts._load_pre(None)
                        unsaved_switch_target = str(
                            (project_directory / "unsaved_switch.blend").resolve()
                        )
                        bpy.data.filepath = unsaved_switch_target
                        startup_scripts._load_post(None)
                        switch_checkin_id = startup_scripts.STATE[
                            "checkin_requests"
                        ][next_file]
                        self.assertEqual(
                            bridge.get(switch_checkin_id)["action"],
                            "checkin",
                        )
                        self.assertEqual(
                            bridge.get(switch_checkin_id)["payload"]["filepath"],
                            next_file,
                        )
                        startup_scripts._handle_response(
                            switch_checkin_id,
                            {
                                "action": "checkin",
                                "filepath": next_file,
                            },
                            {"status": "completed", "result": {}},
                        )
                        bpy.data.is_dirty = False

                        active_file = next_file
                        startup_scripts.STATE.update(
                            {
                                "filepath": active_file,
                                "checkout": "checkout_pending",
                            }
                        )
                        bpy.data.filepath = active_file
                        self.assertEqual(startup_scripts._current_filepath(), active_file)
                        self.assertEqual(startup_scripts.STATE["filepath"], active_file)
                        unknown_failure_id = bridge.enqueue(
                            "checkout",
                            {"artist": "Test Artist", "filepath": active_file},
                        )
                        startup_scripts._handle_response(
                            unknown_failure_id,
                            {
                                "action": "checkout",
                                "filepath": active_file,
                            },
                            {
                                "status": "failed",
                                "error": "metadata service unavailable",
                            },
                        )
                        self.assertEqual(bpy.data.filepath, active_file)
                        self.assertEqual(
                            startup_scripts.STATE["checkout"],
                            "not_connected",
                        )
                        startup_scripts.STATE["checkout"] = "checkout_pending"
                        denied_id = bridge.enqueue(
                            "checkout",
                            {"artist": "Test Artist", "filepath": active_file},
                        )
                        startup_scripts._handle_response(
                            denied_id,
                            {"action": "checkout", "filepath": active_file},
                            {
                                "status": "failed",
                                "error": "checked out by another artist",
                                "managed": True,
                            },
                        )
                        self.assertEqual(bpy.data.filepath, "")
                        self.assertIn("checked out by another artist", startup_scripts.STATE["sync_error"])
                        self.assertEqual(len(homefile_calls), 1)

                        newer_file = str((project_directory / "newer_asset.blend").resolve())
                        startup_scripts.STATE.update(
                            {
                                "filepath": newer_file,
                                "checkout": "checkout_pending",
                            }
                        )
                        bpy.data.filepath = newer_file
                        stale_id = bridge.enqueue(
                            "checkout",
                            {"artist": "Test Artist", "filepath": active_file},
                        )
                        startup_scripts._handle_response(
                            stale_id,
                            {"action": "checkout", "filepath": active_file},
                            {"status": "failed", "error": "stale denial"},
                        )
                        self.assertEqual(bpy.data.filepath, newer_file)
                        self.assertEqual(len(homefile_calls), 1)

                        bpy.ops.wm.read_homefile = lambda **_kwargs: {"CANCELLED"}
                        failed_close_id = bridge.enqueue(
                            "checkout",
                            {"artist": "Test Artist", "filepath": newer_file},
                        )
                        startup_scripts._handle_response(
                            failed_close_id,
                            {"action": "checkout", "filepath": newer_file},
                            {
                                "status": "failed",
                                "error": "checkout conflict",
                                "managed": True,
                            },
                        )
                        self.assertEqual(bpy.data.filepath, newer_file)
                        self.assertEqual(
                            startup_scripts.STATE["filepath"],
                            newer_file,
                        )
                        self.assertIn(
                            "Do not edit it",
                            startup_scripts.STATE["sync_error"],
                        )
                        bpy.ops.wm.read_homefile = read_homefile

                        unmanaged_id = bridge.enqueue(
                            "checkout",
                            {"artist": "Test Artist", "filepath": newer_file},
                        )
                        startup_scripts._handle_response(
                            unmanaged_id,
                            {"action": "checkout", "filepath": newer_file},
                            {
                                "status": "completed",
                                "result": {"managed": False},
                            },
                        )
                        self.assertEqual(
                            startup_scripts.STATE["checkout"],
                            "not_connected",
                        )
                        self.assertEqual(bpy.data.filepath, newer_file)

                        startup_scripts.STATE.update(
                            {
                                "artist": "Test Artist",
                                "filepath": newer_file,
                                "checkout": "checkout_pending",
                                "checkout_started_at": 1.0,
                                "pending": {},
                                "checkin_requests": {},
                            }
                        )
                        timeout_id = bridge.enqueue(
                            "checkout",
                            {"artist": "Test Artist", "filepath": newer_file},
                        )
                        timeout_request = {
                            "action": "checkout",
                            "filepath": newer_file,
                        }
                        startup_scripts.STATE["pending"][timeout_id] = timeout_request
                        homefiles_before_timeout = len(homefile_calls)
                        with patch.object(
                            startup_scripts.time,
                            "monotonic",
                            return_value=100.0,
                        ):
                            startup_scripts._poll_bridge()
                        self.assertEqual(bpy.data.filepath, newer_file)
                        self.assertEqual(
                            len(homefile_calls),
                            homefiles_before_timeout,
                        )
                        self.assertNotIn(
                            newer_file,
                            startup_scripts.STATE["checkin_requests"],
                        )
                        self.assertEqual(
                            startup_scripts.STATE["checkout"],
                            "not_connected",
                        )
                        startup_scripts._handle_response(
                            timeout_id,
                            timeout_request,
                            {
                                "status": "completed",
                                "result": {
                                    "managed": True,
                                    "file_metadata": {
                                        "checklist": {},
                                        "notes": "Offline notes",
                                    },
                                },
                            },
                        )
                        self.assertEqual(
                            startup_scripts.STATE["checkout"],
                            "checked_out",
                        )

                        bpy.ops.wm.save_as_mainfile = save_as_mainfile
                        startup_scripts.STATE["pending"] = {}
                        startup_scripts.STATE["checkin_requests"] = {}
                        startup_scripts.STATE["filepath"] = str(filepath)
                        startup_scripts.STATE["checkout"] = "checked_out"
                        bpy.data.filepath = str(filepath)
                        bpy.data.is_dirty = True
                        startup_scripts._exit_pre(None)
                        checkin_request_id = startup_scripts.STATE[
                            "checkin_requests"
                        ][str(filepath)]
                        self.assertTrue(checkin_request_id)
                        queued_checkin = bridge.get(checkin_request_id)
                        self.assertEqual(queued_checkin["action"], "checkin")
                        self.assertEqual(
                            queued_checkin["payload"]["filepath"],
                            str(filepath),
                        )
                        self.assertEqual(
                            startup_scripts.STATE["checkout"],
                            "checkin_pending",
                        )
                        self.assertTrue(startup_scripts.STATE["shutting_down"])
                        request_count = len(
                            bridge.requests_for_artist("Test Artist")
                        )
                        self.assertIsNone(startup_scripts._poll_bridge())
                        self.assertEqual(
                            len(bridge.requests_for_artist("Test Artist")),
                            request_count,
                        )
                finally:
                    startup_scripts.STATE.update(
                        {
                            "artist": "",
                            "filepath": "",
                            "checkout": "not_connected",
                            "checkin_requests": {},
                            "load_snapshot": None,
                            "increment_save_pending": "",
                            "power_save_increment_failed_target": "",
                            "pending": {},
                            "shutting_down": False,
                        }
                    )
                    startup_scripts.STATE["bridge"] = None
                    startup_scripts.STATE["launch_command_id"] = ""
                    sys.modules.pop("fossa_blender.blender_side", None)
                    if hasattr(sys.modules["fossa_blender"], "blender_side"):
                        delattr(sys.modules["fossa_blender"], "blender_side")

            self.assertTrue(filepath.is_file())
            command = bridge.get_blender_command(command_id)
            self.assertEqual(command["status"], "completed")
            self.assertEqual(command["response"]["result"]["filepath"], str(filepath))
            self.assertEqual(
                json.loads(scene["_fossa_initial_checklist"]),
                {"Geometry is ready": True},
            )
            self.assertEqual(
                [(item.name, item.checked) for item in checklist_items],
                [("Geometry is ready", True)],
            )
            self.assertEqual(scene["_fossa_initial_notes"], "Offline notes")
            self.assertEqual(window_manager.fossa_notes, "Offline notes")
            self.assertEqual(
                save_calls,
                [
                    str(filepath),
                    str(ssot_target),
                    str((project_directory / "sequence_02.blend").resolve()),
                    str((project_directory / "sequence_03.blend").resolve()),
                ],
            )
            failed_command = bridge.get_blender_command(existing_command_id)
            self.assertEqual(failed_command["status"], "failed")
            self.assertIn("will not overwrite", failed_command["response"]["error"])
            self.assertIn("will not overwrite", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
