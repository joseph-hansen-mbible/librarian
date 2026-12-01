import time
import unittest

from fossa_blender.local_bridge import LocalMetadataBridge
from gui.metadata_bridge import GitMetadataBridgeProcessor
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
