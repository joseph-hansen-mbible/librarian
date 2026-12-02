import time
import unittest

from fossa_blender.local_bridge import LocalMetadataBridge
from gui.metadata_bridge import GitMetadataBridgeProcessor
from gui.objects.BlenderFile import SSOT_CHECKLISTS
from gui.test_harness import GitTestHarnessWorkspace


class MetadataBridgeProcessorTests(unittest.TestCase):
    def setUp(self):
        self.workspace = GitTestHarnessWorkspace()
        self.bridge = LocalMetadataBridge(
            self.workspace.root / "bridge.sqlite3"
        )
        self.processor = GitMetadataBridgeProcessor(
            self.bridge,
            self.workspace.repository,
        )

    def tearDown(self):
        self.processor.close()
        self.workspace.close()

    def _submit_and_wait(self, action, payload, retry_offline=False):
        request_id = self.bridge.enqueue(
            action,
            payload,
            retry_offline=retry_offline,
        )
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            self.processor.poll()
            request = self.bridge.get(request_id)
            if request["status"] in {"completed", "failed"}:
                return request
            time.sleep(0.01)
        self.fail(f"Bridge request {request_id} did not complete")

    def test_blender_checkout_metadata_increment_and_checkin(self):
        artist = "Blender Artist"
        source = "/network/project/scene_01.blend"
        target = "/network/project/scene_02.blend"
        self.workspace.repository.transact_create_project(
            "bridge-create-project",
            "blender-project",
            "Blender Project",
            "/network/project",
            {
                "scenes": [],
                "characters": [],
                "props": [],
                "status": "Not Started",
                "project_code": "BLEND",
            },
        )
        self.workspace.repository.transact_register_file_metadata(
            "bridge-register-source",
            source,
            {"project_name": "Blender Project"},
        )

        checkout = self._submit_and_wait(
            "checkout",
            {"artist": artist, "filepath": source},
        )
        self.assertEqual(checkout["status"], "completed")

        metadata = self._submit_and_wait(
            "file_metadata",
            {
                "artist": artist,
                "filepath": source,
                "checklist": {"layout": True},
                "notes": "Reviewed in Blender",
            },
            retry_offline=True,
        )
        self.assertEqual(metadata["status"], "completed")

        increment = self._submit_and_wait(
            "increment",
            {
                "artist": artist,
                "source_filepath": source,
                "target_filepath": target,
                "checklist": {"layout": True, "lighting": False},
                "notes": "Incremented",
            },
        )
        self.assertEqual(increment["status"], "completed")

        checkin = self._submit_and_wait(
            "checkin",
            {
                "artist": artist,
                "filepath": target,
                "checklist": {"layout": True, "lighting": False},
                "notes": "Ready for review",
            },
        )
        self.assertEqual(checkin["status"], "completed")
        state = self.workspace.repository.read()
        self.assertEqual(state["artists"][artist]["current_file"], "")
        self.assertEqual(
            state["files"][target]["notes"],
            "Ready for review",
        )
        self.assertTrue(state["files"][target]["checklist"]["layout"])
        self.assertFalse((self.workspace.root / "network").exists())

    def test_unmanaged_blender_file_does_not_create_a_checkout(self):
        filepath = "/tmp/personal.blend"
        checkout = self._submit_and_wait(
            "checkout",
            {"artist": "", "filepath": filepath},
        )

        self.assertEqual(checkout["status"], "completed")
        self.assertFalse(checkout["response"]["result"]["managed"])
        self.assertNotIn(
            "Blender Artist",
            self.workspace.repository.read()["artists"],
        )

    def test_created_file_metadata_is_registered_without_accessing_the_asset(self):
        filepath = "/network/project/AB_Prop_01_Kitchen_Hammer_wip_01.blend"
        request = self._submit_and_wait(
            "register_file",
            {
                "filepath": filepath,
                "metadata": {
                    "project_name": "Demo Project",
                    "action": "Work on a prop",
                    "scene": "01",
                    "setting": "Kitchen",
                    "prop": "Hammer",
                    "status": "wip",
                    "checklist": {"Geometry is ready": False},
                },
            },
            retry_offline=True,
        )

        self.assertEqual(request["status"], "completed")
        metadata = self.workspace.repository.read()["files"][filepath]
        self.assertEqual(metadata["action"], "Work on a prop")
        self.assertEqual(metadata["scene"], "01")
        self.assertEqual(metadata["checklist"], {"Geometry is ready": False})
        self.assertFalse((self.workspace.root / "network").exists())

    def test_checkout_does_not_claim_unlisted_file_inside_a_project(self):
        project_directory = "/network/project"
        self.workspace.repository.transact_create_project(
            "checkout-initialize-project",
            "checkout-initialize",
            "Checkout Project",
            project_directory,
            {
                "scenes": [],
                "characters": [],
                "props": [],
                "status": "Not Started",
                "project_code": "AB",
            },
        )
        filepath = (
            f"{project_directory}/Scene 01/"
            "AB_Prop_01_Kitchen_Hammer_wip_01.blend"
        )

        request = self._submit_and_wait(
            "checkout",
            {"artist": "Blender Artist", "filepath": filepath},
        )

        self.assertEqual(request["status"], "completed")
        self.assertFalse(request["response"]["result"]["managed"])
        state = self.workspace.repository.read()
        self.assertNotIn("Blender Artist", state["artists"])
        self.assertNotIn(filepath, state["files"])

    def test_managed_checkout_conflict_is_marked_for_blender_safety(self):
        filepath = "/network/project/registered.blend"
        self.workspace.repository.transact_register_file_metadata(
            "register-conflicting-file",
            filepath,
            {"project_name": "Blender Project"},
        )
        first_checkout = self._submit_and_wait(
            "checkout",
            {"artist": "Artist One", "filepath": filepath},
        )
        self.assertTrue(first_checkout["response"]["result"]["managed"])

        rejected_checkout = self._submit_and_wait(
            "checkout",
            {"artist": "Artist Two", "filepath": filepath},
        )

        self.assertEqual(rejected_checkout["status"], "failed")
        self.assertTrue(rejected_checkout["response"]["managed"])

    def test_checkout_initializes_metadata_for_a_recent_all_files_entry(self):
        project_directory = "/network/project"
        self.workspace.repository.transact_create_project(
            "recent-entry-create-project",
            "recent-entry-project",
            "Blender Project",
            project_directory,
            {
                "scenes": [],
                "characters": [],
                "props": [],
                "status": "Not Started",
                "project_code": "AB",
            },
        )
        filepath = (
            f"{project_directory}/Scene 01/"
            "AB_Prop_01_Kitchen_Hammer_wip_01.blend"
        )

        def add_recent_entry(state):
            state.setdefault("artists", {}).setdefault("Previous Artist", {})[
                "recent_files"
            ] = [filepath]
            return True

        self.workspace.repository.transact(
            "seed-recent-all-files-entry",
            add_recent_entry,
        )
        request = self._submit_and_wait(
            "checkout",
            {"artist": "Blender Artist", "filepath": filepath},
        )

        self.assertEqual(request["status"], "completed")
        self.assertTrue(request["response"]["result"]["managed"])
        file_metadata = self.workspace.repository.read()["files"][filepath]
        self.assertEqual(file_metadata["action"], "Work on a prop")
        self.assertEqual(file_metadata["scene"], "01")
        self.assertEqual(file_metadata["setting"], "Kitchen")
        self.assertEqual(file_metadata["prop"], "Hammer")
        self.assertEqual(file_metadata["version"], "01")
        self.assertEqual(
            file_metadata["checklist"],
            SSOT_CHECKLISTS["Work on a prop"],
        )
        self.assertEqual(
            request["response"]["result"]["file_metadata"]["checklist"],
            SSOT_CHECKLISTS["Work on a prop"],
        )
