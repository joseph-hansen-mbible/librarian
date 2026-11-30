import json
import multiprocessing
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from db.fossadb import FossaDB


def _simulate_user(network_path, artist, request_id, barrier):
    database = FossaDB(network_path)
    barrier.wait(timeout=30)

    for index in range(8):
        project_id = f"{artist}-{index}"
        database.SaveProject(
            project_id,
            f"{artist.title()} Project {index}",
            "Active",
            network_path,
            artist[:3].upper(),
        )
        database.RecordBlenderFileUse(
            artist,
            str(Path(network_path) / f"{project_id}.blend"),
            {
                "project_name": project_id,
                "status": "wip",
                "version": index + 1,
            },
        )
        database.UpdateBlenderFileChecklist(
            artist,
            str(Path(network_path) / f"{project_id}.blend"),
            {"saved": True},
        )

    if artist in {"bob", "cara"}:
        database.ResolveProjectStructureChange(
            "shared-project",
            request_id,
            artist,
            True,
        )


def _check_in(database, network_path, artist, filepath, sequence):
    artist_data = database.GetDatabaseSnapshot().get(artist, {})
    revision = artist_data.get("revision", 0) + 1
    network_cache_path = (
        Path(network_path)
        / "fossa"
        / f"cache-{artist}-{sequence}.flf"
    )
    network_cache_path.parent.mkdir(parents=True, exist_ok=True)
    network_cache_path.write_text(
        json.dumps(
            {
                "revision": revision,
                "blender_open": False,
                "current_file": "",
                "recent_files": [filepath],
                "current_file_checklist": {"checked in": True},
                "unlock_ssot_request": False,
                "ssot_unlock_count": 0,
                "current_file_notes": f"checked in by {artist}",
                "increment_from": "",
                "increment_to": "",
                "closing_file": filepath,
            }
        ),
        encoding="utf-8",
    )
    for _ in range(100):
        if database.TryUpdateFromNetworkCache(artist, network_cache_path):
            return
        time.sleep(0.01)
    raise TimeoutError(f"{artist} could not check in {filepath}")


def _simulate_rejection_and_file_workflows(
    network_path,
    artist,
    request_id,
    shared_filepath,
    barrier,
    result_queue,
):
    database = FossaDB(network_path)
    barrier.wait(timeout=30)

    database.SaveProject(
        f"{artist}-project",
        f"{artist.title()} Project",
        "Active",
        network_path,
        artist[:3].upper(),
    )
    shared_checkout = database.CanCheckOutBlenderFile(
        artist,
        shared_filepath,
    )
    barrier.wait(timeout=30)
    if shared_checkout:
        database.RecordBlenderFileUse(
            artist,
            shared_filepath,
            {"project_name": f"{artist}-shared", "version": 1},
        )
        _check_in(
            database,
            network_path,
            artist,
            shared_filepath,
            "shared",
        )

    barrier.wait(timeout=30)
    personal_filepath = str(Path(network_path) / f"{artist}.blend")
    if artist == "alice":
        database.MarkBlenderFileCreationPending(artist, personal_filepath)
        personal_checkout = database.CanCheckOutBlenderFile(
            artist,
            personal_filepath,
            allow_pending_create=True,
        )
    else:
        personal_checkout = database.CanCheckOutBlenderFile(
            artist,
            personal_filepath,
        )
    if not personal_checkout:
        raise RuntimeError(f"{artist} could not check out their personal file")
    database.RecordBlenderFileUse(
        artist,
        personal_filepath,
        {"project_name": f"{artist}-personal", "version": 1},
    )
    _check_in(
        database,
        network_path,
        artist,
        personal_filepath,
        "personal",
    )

    rejection = None
    if artist == "bob":
        rejection = database.ResolveProjectStructureChange(
            "rejected-project",
            request_id,
            artist,
            False,
        )
    result_queue.put((artist, shared_checkout, personal_checkout, rejection))


class FossaDBResilienceTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.network_path = Path(self.temporary_directory.name)
        self.database = FossaDB(self.network_path)

    def tearDown(self):
        self.database.local_database_marker_path.unlink(missing_ok=True)
        self.temporary_directory.cleanup()

    def test_missing_database_is_restored_from_backup(self):
        self.database.SaveProject(
            "project-1",
            "Project One",
            "Active",
            str(self.network_path),
            "ABC",
        )
        self.database.database_file_path.unlink()
        self.assertTrue(self.database.IsConnected())
        self.assertTrue(self.database.database_file_path.is_file())
        self.database.database_file_path.unlink()

        reopened = FossaDB(self.network_path)

        self.assertTrue(reopened.database_file_path.is_file())
        self.assertTrue(reopened.backup_file_path.is_file())
        self.assertIn("project-1", reopened.GetDatabaseSnapshot()["__projects__"])

    def test_corrupt_database_is_restored_from_backup(self):
        self.database.SaveProject(
            "project-1",
            "Project One",
            "Active",
            str(self.network_path),
            "ABC",
        )
        self.database.database_file_path.write_text("{", encoding="utf-8")

        reopened = FossaDB(self.network_path)

        self.assertIn("project-1", reopened.GetDatabaseSnapshot()["__projects__"])
        self.assertEqual(
            json.loads(reopened.database_file_path.read_text(encoding="utf-8")),
            json.loads(reopened.backup_file_path.read_text(encoding="utf-8")),
        )

    def test_missing_database_and_backup_do_not_recreate_empty_database(self):
        self.database.SaveProject(
            "project-1",
            "Project One",
            "Active",
            str(self.network_path),
            "ABC",
        )
        self.database.database_file_path.unlink()
        self.database.backup_file_path.unlink()

        with self.assertRaises(FileNotFoundError):
            FossaDB(self.network_path)

        self.assertFalse(self.database.database_file_path.exists())

    def test_local_initialization_marker_blocks_empty_recreation(self):
        self.database.database_file_path.unlink()
        self.database.backup_file_path.unlink()
        self.database.initialized_marker_path.unlink()

        with self.assertRaises(FileNotFoundError):
            FossaDB(self.network_path)

        self.assertFalse(self.database.database_file_path.exists())

    def test_unmounted_macos_smb_path_is_not_considered_available(self):
        network_path = "/Volumes/StudioShare/Library"
        self.assertFalse(
            FossaDB._MacVolumeIsMounted(
                network_path,
                mount_check=lambda path: path.startswith("/not-mounted"),
            )
        )
        self.assertTrue(
            FossaDB._MacVolumeIsMounted(
                network_path,
                mount_check=lambda path: path == "/Volumes/StudioShare",
            )
        )

        unavailable_path = self.network_path / "offline-share"
        unavailable_path.mkdir()
        with (
            patch("db.fossadb.sys.platform", "darwin"),
            patch.object(FossaDB, "_MacVolumeIsMounted", return_value=False),
        ):
            with self.assertRaises(FileNotFoundError):
                FossaDB(unavailable_path)

        self.assertFalse((unavailable_path / "fossa.db").exists())

    def test_failed_primary_replacement_preserves_database_and_backup(self):
        self.database.SaveProject(
            "project-1",
            "Project One",
            "Active",
            str(self.network_path),
            "ABC",
        )
        original_database = self.database.database_file_path.read_bytes()
        original_replace = os.replace

        def fail_primary_replacement(source, destination):
            if Path(destination) == self.database.database_file_path:
                raise OSError("simulated primary replacement failure")
            return original_replace(source, destination)

        with patch("db.fossadb.os.replace", side_effect=fail_primary_replacement):
            with self.assertRaises(OSError):
                self.database.SaveProject(
                    "project-2",
                    "Project Two",
                    "Active",
                    str(self.network_path),
                    "DEF",
                )

        self.assertEqual(
            self.database.database_file_path.read_bytes(),
            original_database,
        )
        self.assertEqual(
            json.loads(self.database.backup_file_path.read_text(encoding="utf-8")),
            json.loads(original_database),
        )

    def test_primary_deleted_mid_mutation_is_restored_before_write(self):
        self.database.SaveProject(
            "project-1",
            "Project One",
            "Active",
            str(self.network_path),
            "ABC",
        )
        original_write = self.database._WriteDatabase

        def delete_primary_then_write(database):
            self.database.database_file_path.unlink()
            return original_write(database)

        with patch.object(
            self.database,
            "_WriteDatabase",
            side_effect=delete_primary_then_write,
        ):
            self.database.SaveProject(
                "project-2",
                "Project Two",
                "Active",
                str(self.network_path),
                "DEF",
            )

        snapshot = self.database.GetDatabaseSnapshot()
        self.assertEqual(
            set(snapshot["__projects__"]),
            {"project-1", "project-2"},
        )
        self.assertEqual(
            json.loads(self.database.database_file_path.read_text(encoding="utf-8")),
            json.loads(self.database.backup_file_path.read_text(encoding="utf-8")),
        )

    def test_primary_deleted_after_backup_commit_is_restored_on_next_read(self):
        self.database.SaveProject(
            "project-1",
            "Project One",
            "Active",
            str(self.network_path),
            "ABC",
        )
        original_replace = os.replace
        backup_replacements = 0

        def delete_primary_after_latest_backup(source, destination):
            nonlocal backup_replacements
            result = original_replace(source, destination)
            if Path(destination) == self.database.backup_file_path:
                backup_replacements += 1
                if backup_replacements == 2:
                    self.database.database_file_path.unlink()
            return result

        with patch(
            "db.fossadb.os.replace",
            side_effect=delete_primary_after_latest_backup,
        ):
            self.database.SaveProject(
                "project-2",
                "Project Two",
                "Active",
                str(self.network_path),
                "DEF",
            )

        self.assertFalse(self.database.database_file_path.exists())
        backup_snapshot = json.loads(
            self.database.backup_file_path.read_text(encoding="utf-8")
        )
        self.assertEqual(
            set(backup_snapshot["__projects__"]),
            {"project-1", "project-2"},
        )
        self.assertTrue(self.database.IsConnected())
        self.assertTrue(self.database.database_file_path.is_file())
        self.assertEqual(
            set(self.database.GetDatabaseSnapshot()["__projects__"]),
            {"project-1", "project-2"},
        )

    def test_three_process_users_can_edit_and_approve_without_losing_data(self):
        self.database.SaveProject(
            "shared-project",
            "Shared Project",
            "Not Started",
            str(self.network_path),
            "ABC",
        )
        base_structure = {
            "scenes": [],
            "characters": [],
            "props": [],
            "status": "Not Started",
            "project_code": "ABC",
        }
        proposed_structure = {
            "scenes": [
                {
                    "name": "01",
                    "subtitle": "Opening",
                    "shots": ["01"],
                    "settings": ["Studio"],
                }
            ],
            "characters": ["Hero"],
            "props": ["Lantern"],
            "status": "Active",
            "project_code": "ABC",
        }
        request_id = "request-1"
        self.database.SubmitProjectStructureChange(
            "shared-project",
            "alice",
            request_id,
            proposed_structure,
            base_structure,
        )

        context = multiprocessing.get_context("spawn")
        barrier = context.Barrier(3)
        users = ("alice", "bob", "cara")
        processes = [
            context.Process(
                target=_simulate_user,
                args=(str(self.network_path), user, request_id, barrier),
            )
            for user in users
        ]
        for process in processes:
            process.start()
        for process in processes:
            process.join(timeout=60)

        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join()
                self.fail("A simulated user process did not finish")
            self.assertEqual(process.exitcode, 0)

        snapshot = self.database.GetDatabaseSnapshot()
        projects = snapshot["__projects__"]
        self.assertEqual(
            sum(project_id.startswith(("alice-", "bob-", "cara-")) for project_id in projects),
            24,
        )
        shared_project = projects["shared-project"]
        self.assertEqual(shared_project["status"], "Active")
        self.assertEqual(shared_project["characters"], ["Hero"])
        request = shared_project["structure_change_requests"][request_id]
        self.assertEqual(request["status"], "approved")
        self.assertEqual(set(request["approvals"]), {"bob", "cara"})
        self.assertTrue(self.database.backup_file_path.is_file())
        self.assertEqual(
            json.loads(self.database.database_file_path.read_text(encoding="utf-8")),
            json.loads(self.database.backup_file_path.read_text(encoding="utf-8")),
        )

    def test_three_users_reject_and_compete_to_check_out_then_check_in(self):
        self.database.SaveProject(
            "rejected-project",
            "Rejected Project",
            "Not Started",
            str(self.network_path),
            "ABC",
        )
        base_structure = {
            "scenes": [],
            "characters": [],
            "props": [],
            "status": "Not Started",
            "project_code": "ABC",
        }
        proposed_structure = {
            **base_structure,
            "characters": ["Must Not Be Added"],
            "status": "Active",
        }
        request_id = "rejection-request"
        self.database.SubmitProjectStructureChange(
            "rejected-project",
            "alice",
            request_id,
            proposed_structure,
            base_structure,
        )

        context = multiprocessing.get_context("spawn")
        barrier = context.Barrier(3)
        result_queue = context.Queue()
        shared_filepath = str(self.network_path / "shared.blend")
        processes = [
            context.Process(
                target=_simulate_rejection_and_file_workflows,
                args=(
                    str(self.network_path),
                    artist,
                    request_id,
                    shared_filepath,
                    barrier,
                    result_queue,
                ),
            )
            for artist in ("alice", "bob", "cara")
        ]
        for process in processes:
            process.start()
        for process in processes:
            process.join(timeout=60)

        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join()
                self.fail("A simulated user process did not finish")
            self.assertEqual(process.exitcode, 0)

        results = [result_queue.get(timeout=5) for _ in processes]
        self.assertEqual(sum(result[1] for result in results), 1)
        self.assertTrue(all(result[2] for result in results))
        self.assertEqual(
            next(result[3] for result in results if result[0] == "bob"),
            "rejected",
        )

        snapshot = self.database.GetDatabaseSnapshot()
        projects = snapshot["__projects__"]
        self.assertEqual(
            set(projects["rejected-project"]["characters"]),
            set(),
        )
        self.assertEqual(
            projects["rejected-project"]["structure_change_requests"][
                request_id
            ]["status"],
            "rejected",
        )
        self.assertEqual(
            projects["rejected-project"]["status"],
            "Not Started",
        )
        for artist in ("alice", "bob", "cara"):
            self.assertEqual(snapshot[artist]["current_file"], "")
            self.assertEqual(snapshot[artist]["blender_open"], False)
            self.assertIn(
                f"{artist}-project",
                projects,
            )
        file_index = snapshot["__blender_files__"]
        shared_file_record = file_index.get(
            str(Path(shared_filepath).expanduser().resolve())
        )
        self.assertIsNotNone(
            shared_file_record,
            f"Shared file metadata missing; found {list(file_index)}",
        )
        self.assertEqual(
            shared_file_record["checklist"],
            {"checked in": True},
        )
        for artist in ("alice", "bob", "cara"):
            personal_path = str(
                (self.network_path / f"{artist}.blend").resolve()
            )
            self.assertEqual(
                file_index[personal_path]["checklist"],
                {"checked in": True},
            )
            self.assertEqual(
                file_index[personal_path]["notes"],
                f"checked in by {artist}",
            )
        self.assertTrue(self.database.backup_file_path.is_file())
        self.assertEqual(
            json.loads(self.database.database_file_path.read_text(encoding="utf-8")),
            json.loads(self.database.backup_file_path.read_text(encoding="utf-8")),
        )


if __name__ == "__main__":
    unittest.main()
