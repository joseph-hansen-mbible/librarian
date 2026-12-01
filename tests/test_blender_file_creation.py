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
    # TODO: Run this flow with Blender 4.4 on macOS and the real add-on enabled.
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

            def save_as_mainfile(filepath):
                save_calls.append(filepath)
                Path(filepath).write_bytes(b"Blender test file")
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
            bpy.ops = types.SimpleNamespace(
                wm=types.SimpleNamespace(save_as_mainfile=save_as_mainfile),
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
                addon = importlib.import_module("fossa_blender.blender_side")
                try:
                    stderr = io.StringIO()
                    with redirect_stderr(stderr):
                        addon.STATE["bridge"] = bridge
                        addon.STATE["launch_command_id"] = command_id
                        addon._process_launch_command()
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
                        addon.STATE["launch_command_id"] = existing_command_id
                        addon._process_launch_command()
                        checklist_items[0].checked = True
                        window_manager.fossa_notes = "Offline notes"
                        addon._save_pre(None)
                        checklist_items.clear()
                        window_manager.fossa_notes = ""
                        addon._load_metadata({})
                finally:
                    addon.STATE["bridge"] = None
                    addon.STATE["launch_command_id"] = ""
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
            self.assertEqual(save_calls, [str(filepath)])
            failed_command = bridge.get_blender_command(existing_command_id)
            self.assertEqual(failed_command["status"], "failed")
            self.assertIn("will not overwrite", failed_command["response"]["error"])
            self.assertIn("will not overwrite", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
