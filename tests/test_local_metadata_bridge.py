from pathlib import Path
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
import time

from fossa_blender.local_bridge import LocalMetadataBridge


class LocalMetadataBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temporary_directory.name) / "bridge.sqlite3"
        self.bridge = LocalMetadataBridge(self.database_path)

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_request_lifecycle_is_durable_until_acknowledged(self):
        request_id = self.bridge.enqueue(
            "file_metadata",
            {"filepath": "/share/scene.blend", "notes": "updated"},
        )

        request = self.bridge.claim_next()
        self.assertEqual(request["request_id"], request_id)
        self.assertEqual(request["payload"]["notes"], "updated")
        self.assertTrue(self.bridge.complete(request_id, {"saved": True}))

        result = self.bridge.get(request_id)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["response"]["result"], {"saved": True})
        self.assertTrue(self.bridge.acknowledge(request_id))
        self.assertIsNone(self.bridge.get(request_id))

    def test_request_ids_are_idempotent_but_cannot_be_reused_for_other_data(self):
        payload = {"artist": "Artist A"}
        self.bridge.enqueue("checkout", payload, request_id="operation-1")
        self.bridge.enqueue("checkout", payload, request_id="operation-1")

        with self.assertRaisesRegex(ValueError, "reused with different data"):
            self.bridge.enqueue(
                "checkout",
                {"artist": "Artist B"},
                request_id="operation-1",
            )

        self.assertEqual(self.bridge.claim_next()["payload"], payload)

    def test_offline_updates_remain_queued_and_expose_unsynced_status(self):
        request_id = self.bridge.enqueue(
            "file_metadata",
            {"filepath": "/share/scene.blend"},
            retry_offline=True,
        )
        self.bridge.claim_next()

        self.assertTrue(self.bridge.defer(request_id, "remote unavailable"))
        result = self.bridge.get(request_id)
        self.assertEqual(result["status"], "queued")
        self.assertEqual(result["response"]["status"], "unsynced")
        self.assertGreater(result["next_attempt_at"], time.time())

    def test_three_producers_can_enqueue_without_losing_requests(self):
        def enqueue(index):
            return self.bridge.enqueue(
                "file_metadata",
                {"artist": f"Artist {index}"},
                request_id=f"request-{index}",
                retry_offline=True,
            )

        with ThreadPoolExecutor(max_workers=3) as executor:
            request_ids = list(executor.map(enqueue, range(3)))

        claimed = [self.bridge.claim_next() for _ in range(3)]
        self.assertCountEqual(
            request_ids,
            [request["request_id"] for request in claimed],
        )
        self.assertIsNone(self.bridge.claim_next())

    def test_processing_requests_can_be_recovered_after_fossa_restarts(self):
        request_id = self.bridge.enqueue("checkin", {"artist": "Artist A"})
        self.bridge.claim_next()

        self.assertEqual(self.bridge.recover_processing(), 1)
        self.assertEqual(self.bridge.get(request_id)["status"], "queued")
        self.assertEqual(self.bridge.claim_next()["request_id"], request_id)

    def test_requests_can_be_restored_by_blender_artist_after_restart(self):
        matching_id = self.bridge.enqueue(
            "file_metadata",
            {"artist": "Artist A", "filepath": "/share/scene.blend"},
            retry_offline=True,
        )
        self.bridge.enqueue(
            "file_metadata",
            {"artist": "Artist B", "filepath": "/share/other.blend"},
            retry_offline=True,
        )

        requests = self.bridge.requests_for_artist("Artist A")
        self.assertEqual([request["request_id"] for request in requests], [matching_id])

    def test_blender_command_is_claimed_once_and_reports_completion(self):
        command_id = self.bridge.enqueue_blender_command(
            "create_file",
            {
                "filepath": "/share/new-file.blend",
                "checklist": {"File is ready": False},
            },
            command_id="create-command",
        )

        self.assertFalse(
            self.bridge.complete_blender_command(command_id, {"saved": True})
        )
        command = self.bridge.claim_blender_command(command_id)
        self.assertEqual(command["payload"]["filepath"], "/share/new-file.blend")
        self.assertIsNone(self.bridge.claim_blender_command(command_id))
        self.assertTrue(
            self.bridge.complete_blender_command(
                command_id,
                {"filepath": "/share/new-file.blend"},
            )
        )
        completed = self.bridge.get_blender_command(command_id)
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(
            completed["response"]["result"]["filepath"],
            "/share/new-file.blend",
        )

    def test_blender_command_failures_are_reported_to_fossa(self):
        command_id = self.bridge.enqueue_blender_command(
            "create_file",
            {"filepath": "/share/existing.blend"},
        )
        self.bridge.claim_blender_command(command_id)

        self.assertTrue(
            self.bridge.fail_blender_command(
                command_id,
                "Target already exists",
            )
        )
        failed = self.bridge.get_blender_command(command_id)
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(
            failed["response"]["error"],
            "Target already exists",
        )

    def test_timed_out_queued_blender_command_cannot_be_claimed_later(self):
        command_id = self.bridge.enqueue_blender_command(
            "create_file",
            {"filepath": "/share/new-file.blend"},
        )

        self.assertTrue(
            self.bridge.fail_queued_blender_command(
                command_id,
                "Blender did not respond",
            )
        )
        self.assertIsNone(self.bridge.claim_blender_command(command_id))
        self.assertEqual(
            self.bridge.get_blender_command(command_id)["status"],
            "failed",
        )


if __name__ == "__main__":
    unittest.main()
