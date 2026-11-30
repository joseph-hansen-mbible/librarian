import errno
import json
import multiprocessing
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from db import file_lock
from db.fossadb import FossaDB
from workers.core import FossaWorker
from workers.models import LFRoles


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


def _simulate_smb_user(
    network_path,
    run_number,
    artist,
    approval_project_id,
    request_id,
    barrier,
    result_queue,
):
    successful_projects = []
    successful_files = []
    successful_approvals = []
    failed_operations = []
    barrier.wait(timeout=120)
    try:
        database = FossaDB(network_path)
    except OSError as error:
        result_queue.put(
            (
                artist,
                successful_projects,
                successful_files,
                successful_approvals,
                [str(error)],
            )
        )
        return

    for index in range(4):
        project_id = f"users-{run_number}-{artist}-{index}"
        try:
            database.SaveProject(
                project_id,
                f"{artist.title()} Project {index}",
                "Active",
                network_path,
                "MAC",
            )
        except OSError as error:
            failed_operations.append(f"project {project_id}: {error}")
        else:
            successful_projects.append(project_id)

    filepath = str(Path(network_path) / f"{run_number}-{artist}.blend")
    try:
        if not database.CanCheckOutBlenderFile(artist, filepath):
            raise OSError(f"{artist} could not check out {filepath}")
        database.RecordBlenderFileUse(
            artist,
            filepath,
            {
                "project_name": f"{run_number}-{artist}",
                "version": 1,
            },
        )
        database.UpdateBlenderFileChecklist(
            artist,
            filepath,
            {"checked in": True},
        )
        _check_in(
            database,
            network_path,
            artist,
            filepath,
            f"smb-{run_number}",
        )
    except OSError as error:
        failed_operations.append(f"checkout/check-in {filepath}: {error}")
    else:
        successful_files.append(filepath)

    if artist in {"user1", "user2"}:
        try:
            status = database.ResolveProjectStructureChange(
                approval_project_id,
                request_id,
                artist,
                True,
            )
        except OSError as error:
            failed_operations.append(f"approval {approval_project_id}: {error}")
        else:
            successful_approvals.append((approval_project_id, status))

    result_queue.put(
        (
            artist,
            successful_projects,
            successful_files,
            successful_approvals,
            failed_operations,
        )
    )


def _increment_atomic_lock_counter(
    lock_path,
    counter_path,
    iterations,
    barrier,
    result_queue,
):
    failures = []
    barrier.wait(timeout=60)
    for _ in range(iterations):
        try:
            with Path(lock_path).open(mode="a+", encoding="utf-8") as lock_file:
                file_lock.flock(
                    lock_file.fileno(),
                    file_lock.LOCK_EX,
                    lock_path=lock_path,
                )
                try:
                    with Path(counter_path).open(
                        mode="r+",
                        encoding="utf-8",
                    ) as counter_file:
                        value = int(counter_file.read())
                        time.sleep(0.01)
                        counter_file.seek(0)
                        counter_file.write(str(value + 1))
                        counter_file.truncate()
                        counter_file.flush()
                        os.fsync(counter_file.fileno())
                finally:
                    file_lock.flock(
                        lock_file.fileno(),
                        file_lock.LOCK_UN,
                        lock_path=lock_path,
                    )
        except Exception as error:
            failures.append(f"{type(error).__name__}: {error}")
            break
    result_queue.put(failures)


def _remove_smb_test_directory(path):
    last_error = None
    for attempt in range(10):
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError as error:
            if error.errno not in (errno.EBUSY, errno.ENOTEMPTY):
                raise
            last_error = error
            time.sleep(min(0.1 * (attempt + 1), 0.5))
    raise last_error


@contextmanager
def _smb_test_temporary_directory(shared_root):
    path = Path(
        tempfile.mkdtemp(
            prefix=".fossa-db-multiuser-",
            dir=shared_root,
        )
    )
    try:
        yield path
    except BaseException:
        try:
            _remove_smb_test_directory(path)
        except OSError as error:
            print(
                f"Could not clean SMB test directory {path}: {error}",
                file=sys.stderr,
            )
        raise
    else:
        _remove_smb_test_directory(path)


class FossaDBResilienceTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.network_path = Path(self.temporary_directory.name)
        self.database = FossaDB(self.network_path)

    def tearDown(self):
        self.database.local_database_marker_path.unlink(missing_ok=True)
        self.temporary_directory.cleanup()

    def test_database_storage_diagnostic_is_read_only(self):
        exclusive_lock_path = Path(
            f"{self.database.lock_file_path}.exclusive"
        )
        owner_token = "LHLM459774:1234:diagnostic-test\n"
        exclusive_lock_path.write_text(owner_token, encoding="utf-8")
        before = {
            path.name: path.read_bytes()
            for path in self.network_path.iterdir()
            if path.is_file()
        }

        diagnostic = FossaDB.DiagnoseDatabaseStorage(self.network_path)

        after = {
            path.name: path.read_bytes()
            for path in self.network_path.iterdir()
            if path.is_file()
        }
        self.assertEqual(after, before)
        self.assertTrue(diagnostic["read_only"])
        self.assertEqual(diagnostic["database_json_status"], "valid object")
        self.assertEqual(diagnostic["backup_json_status"], "valid object")
        self.assertTrue(diagnostic["exclusive_lock_exists"])
        self.assertEqual(diagnostic["exclusive_lock_owner"], owner_token.strip())
        self.assertEqual(diagnostic["temporary_files"], [])

    def test_legacy_network_cache_without_revision_or_open_flag_is_migrated(self):
        artist = "Legacy Blender Artist"
        filepath = self.network_path / "LegacyRig_wip_01.blend"
        filepath.write_bytes(b"test blend file")
        filepath_string = str(filepath.resolve())
        self.assertTrue(
            self.database.CanCheckOutBlenderFile(artist, filepath_string)
        )
        self.database.RecordBlenderFileUse(
            artist,
            filepath_string,
            {"project_name": "Legacy Rig", "version": 1},
        )

        network_cache_path = self.network_path / "fossa" / "cache.flf"
        network_cache_path.parent.mkdir(parents=True, exist_ok=True)
        network_cache_path.write_text(
            json.dumps(
                {
                    "current_file": filepath_string,
                    "recent_files": [filepath_string],
                    "current_file_checklist": {"Approved": True},
                    "unlock_ssot_request": False,
                    "ssot_unlock_count": 0,
                    "current_file_notes": "Saved while Blender was open",
                    "increment_from": "",
                    "increment_to": "",
                    "closing_file": "",
                }
            ),
            encoding="utf-8",
        )

        self.assertTrue(
            self.database.TryUpdateFromNetworkCache(
                artist,
                network_cache_path,
            )
        )
        snapshot = self.database.GetDatabaseSnapshot()
        artist_data = snapshot[artist]
        self.assertEqual(artist_data["current_file"], filepath_string)
        self.assertTrue(artist_data["blender_open"])
        self.assertGreaterEqual(artist_data["revision"], 1)
        record = snapshot["__blender_files__"][filepath_string]
        self.assertEqual(record["checklist"], {"Approved": True})
        self.assertEqual(
            record["notes"],
            "Saved while Blender was open",
        )

    def test_worker_checkout_cache_includes_revision_and_open_state(self):
        artist = "Cache Worker Artist"
        filepath = self.network_path / "WorkerRig_wip_01.blend"
        filepath.write_bytes(b"test blend file")
        app_data = self.network_path / "app-data"

        with patch.dict(os.environ, {"LOCALAPPDATA": str(app_data)}):
            worker = FossaWorker(
                LFRoles.CACHING,
                self.network_path,
                artist,
                self.database,
            )
            self.assertTrue(worker.CheckOutBlenderFile(filepath))

        artist_data = self.database.GetDatabaseSnapshot()[artist]
        self.assertEqual(artist_data["current_file"], str(filepath.resolve()))
        self.assertTrue(artist_data["blender_open"])
        self.assertIsInstance(artist_data["revision"], int)
        self.assertGreaterEqual(artist_data["revision"], 1)

    @unittest.skipIf(os.name == "nt", "POSIX flock behavior only")
    def test_posix_file_lock_retries_transient_contention(self):
        attempts = 0

        def lock_with_contention(file_descriptor, operation):
            nonlocal attempts
            attempts += 1
            if attempts <= 6:
                raise BlockingIOError(errno.EAGAIN, "lock is contended")

        with (
            patch(
                "db.file_lock.fcntl.flock",
                side_effect=lock_with_contention,
            ),
            patch("db.file_lock.time.sleep") as sleep,
        ):
            file_lock.flock(1, file_lock.LOCK_EX)

        self.assertEqual(attempts, 7)
        self.assertEqual(sleep.call_count, 6)

    def test_atomic_create_lock_is_exclusive_and_released(self):
        lock_path = self.network_path / ".fossa.db.lock"
        first_handle = lock_path.open(mode="a+", encoding="utf-8")
        second_handle = lock_path.open(mode="a+", encoding="utf-8")
        try:
            file_lock.flock(
                first_handle.fileno(),
                file_lock.LOCK_EX,
                lock_path=lock_path,
            )
            with self.assertRaises(BlockingIOError):
                file_lock.flock(
                    second_handle.fileno(),
                    file_lock.LOCK_EX | file_lock.LOCK_NB,
                    lock_path=lock_path,
                )

            file_lock.flock(
                first_handle.fileno(),
                file_lock.LOCK_UN,
                lock_path=lock_path,
            )
            file_lock.flock(
                second_handle.fileno(),
                file_lock.LOCK_EX | file_lock.LOCK_NB,
                lock_path=lock_path,
            )
            file_lock.flock(
                second_handle.fileno(),
                file_lock.LOCK_UN,
                lock_path=lock_path,
            )
        finally:
            first_handle.close()
            second_handle.close()

        self.assertFalse(Path(f"{lock_path}.exclusive").exists())

    def test_atomic_create_lock_serializes_process_writes(self):
        context = multiprocessing.get_context("spawn")
        lock_path = self.network_path / ".atomic-process-probe.lock"
        counter_path = self.network_path / ".atomic-process-probe.counter"
        counter_path.write_text("0", encoding="utf-8")
        users = 4
        iterations = 10
        barrier = context.Barrier(users)
        result_queue = context.Queue()
        processes = [
            context.Process(
                target=_increment_atomic_lock_counter,
                args=(
                    str(lock_path),
                    str(counter_path),
                    iterations,
                    barrier,
                    result_queue,
                ),
            )
            for _ in range(users)
        ]
        for process in processes:
            process.start()
        for process in processes:
            process.join(timeout=60)
            if process.is_alive():
                process.terminate()
                process.join()
                self.fail("Atomic-create lock process probe timed out")
            self.assertEqual(process.exitcode, 0)
        failures = [
            failure
            for _ in processes
            for failure in result_queue.get(timeout=10)
        ]
        result_queue.close()
        result_queue.join_thread()

        self.assertFalse(failures, failures)
        self.assertEqual(
            int(counter_path.read_text(encoding="utf-8")),
            users * iterations,
        )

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
            patch("db.fossadb.PlatformDirs") as platform_dirs,
        ):
            platform_dirs.return_value.user_data_path = self.network_path
            with self.assertRaises(FileNotFoundError):
                FossaDB(unavailable_path)

        self.assertFalse((unavailable_path / "fossa.db").exists())

    def test_macos_smb_volume_supports_one_through_five_concurrent_users(self):
        """Use a disposable database on the SMB volume, never the live one."""
        if sys.platform != "darwin":
            self.skipTest("SMB volume stress test requires macOS")
        shared_root_value = os.environ.get("FOSSA_SMB_TEST_ROOT")
        if not shared_root_value:
            self.skipTest(
                "Set FOSSA_SMB_TEST_ROOT to a mounted SMB share to run this test"
            )

        shared_root = Path(shared_root_value).expanduser().resolve()
        self.assertTrue(shared_root.is_dir(), shared_root)
        self.assertTrue(
            FossaDB._MacVolumeIsMounted(str(shared_root)),
            f"Not mounted under /Volumes: {shared_root}",
        )

        context = multiprocessing.get_context("spawn")
        with _smb_test_temporary_directory(shared_root) as temporary_path:
            network_path = temporary_path
            database = FossaDB(network_path)
            probe_counter_path = network_path / ".fossa-lock-probe"
            probe_counter_path.write_text("0", encoding="utf-8")
            probe_users = 4
            probe_iterations = 20
            probe_barrier = context.Barrier(probe_users)
            probe_queue = context.Queue()
            probe_processes = [
                context.Process(
                    target=_increment_atomic_lock_counter,
                    args=(
                        str(database.lock_file_path),
                        str(probe_counter_path),
                        probe_iterations,
                        probe_barrier,
                        probe_queue,
                    ),
                )
                for _ in range(probe_users)
            ]
            for process in probe_processes:
                process.start()
            for process in probe_processes:
                process.join(timeout=120)
                if process.is_alive():
                    process.terminate()
                    process.join()
                    self.fail("SMB lock serialization probe timed out")
                self.assertEqual(process.exitcode, 0)
            probe_failures = [
                failure
                for _ in probe_processes
                for failure in probe_queue.get(timeout=10)
            ]
            probe_queue.close()
            probe_queue.join_thread()
            self.assertFalse(
                probe_failures,
                f"SMB lock serialization probe errored: {probe_failures}",
            )
            self.assertEqual(
                int(probe_counter_path.read_text(encoding="utf-8")),
                probe_users * probe_iterations,
                "SMB exclusive-create locks did not serialize writes; "
                "shared database use is unsafe on this volume",
            )
            self.addCleanup(
                database.local_database_marker_path.unlink,
                missing_ok=True,
            )
            database.SaveProject(
                "smb-baseline",
                "SMB Baseline",
                "Active",
                str(network_path),
                "MAC",
            )
            all_successful_projects = set()
            all_successful_files = set()

            for user_count in range(1, 6):
                approval_project_id = f"smb-approval-{user_count}"
                request_id = f"smb-request-{user_count}"
                base_structure = {
                    "scenes": [],
                    "characters": [],
                    "props": [],
                    "status": "Not Started",
                    "project_code": "MAC",
                }
                proposed_structure = {
                    **base_structure,
                    "characters": [f"Hero{user_count}"],
                    "status": "Active",
                }
                database.SaveProject(
                    approval_project_id,
                    f"SMB Approval Project {user_count}",
                    "Not Started",
                    str(network_path),
                    "MAC",
                )
                database.SubmitProjectStructureChange(
                    approval_project_id,
                    "requester",
                    request_id,
                    proposed_structure,
                    base_structure,
                )
                barrier = context.Barrier(user_count)
                result_queue = context.Queue()
                artists = [
                    f"user{index}"
                    for index in range(1, user_count + 1)
                ]
                processes = [
                    context.Process(
                        target=_simulate_smb_user,
                        args=(
                            str(network_path),
                            user_count,
                            artist,
                            approval_project_id,
                            request_id,
                            barrier,
                            result_queue,
                        ),
                    )
                    for artist in artists
                ]
                for process in processes:
                    process.start()
                for process in processes:
                    process.join(timeout=180)

                for process in processes:
                    if process.is_alive():
                        process.terminate()
                        process.join()
                        self.fail(
                            f"SMB user process did not finish with "
                            f"{user_count} users"
                        )
                    self.assertEqual(process.exitcode, 0)

                results = [
                    result_queue.get(timeout=10)
                    for _ in processes
                ]
                result_queue.close()
                result_queue.join_thread()
                failures = []
                approval_results = []
                for (
                    artist,
                    projects,
                    files,
                    approvals,
                    operation_failures,
                ) in results:
                    self.assertTrue(
                        projects or files or approvals,
                        f"{artist} completed no operations: "
                        f"{operation_failures}",
                    )
                    all_successful_projects.update(projects)
                    all_successful_files.update(files)
                    approval_results.extend(approvals)
                    failures.extend(operation_failures)
                self.assertLessEqual(
                    len(failures),
                    1,
                    f"Too many failed SMB writes with {user_count} users: "
                    f"{failures}",
                )
                if failures:
                    print(
                        f"Tolerated failed SMB operation(s) with "
                        f"{user_count} users: {failures}",
                        file=sys.stderr,
                    )
                self.assertEqual(
                    len(approval_results),
                    min(user_count, 2),
                )

                snapshot = database.GetDatabaseSnapshot()
                self.assertIn("smb-baseline", snapshot["__projects__"])
                request = snapshot["__projects__"][approval_project_id][
                    "structure_change_requests"
                ][request_id]
                if user_count == 1:
                    self.assertEqual(request["status"], "pending")
                    self.assertEqual(request["approvals"], ["user1"])
                else:
                    self.assertEqual(request["status"], "approved")
                    self.assertEqual(set(request["approvals"]), {"user1", "user2"})
                missing_projects = all_successful_projects.difference(
                    snapshot["__projects__"]
                )
                self.assertFalse(
                    missing_projects,
                    f"Successful project writes were lost with "
                    f"{user_count} users: {sorted(missing_projects)}",
                )
                file_index = snapshot.get("__blender_files__", {})
                missing_files = all_successful_files.difference(file_index)
                self.assertFalse(
                    missing_files,
                    f"Successful file writes were lost with "
                    f"{user_count} users: {sorted(missing_files)}",
                )
                for filepath in all_successful_files:
                    file_record = snapshot["__blender_files__"][filepath]
                    self.assertEqual(
                        file_record["checklist"],
                        {"checked in": True},
                    )
                    self.assertEqual(
                        file_record["notes"],
                        f"checked in by {Path(filepath).stem.split('-', 1)[1]}",
                    )
                    artist = Path(filepath).stem.split("-", 1)[1]
                    self.assertEqual(snapshot[artist]["current_file"], "")

                backup_snapshot = json.loads(
                    database.backup_file_path.read_text(encoding="utf-8")
                )
                self.assertIn(
                    "smb-baseline",
                    backup_snapshot["__projects__"],
                )
                missing_backup_projects = all_successful_projects.difference(
                    backup_snapshot["__projects__"]
                )
                self.assertFalse(
                    missing_backup_projects,
                    f"Backup missed successful project writes with "
                    f"{user_count} users: "
                    f"{sorted(missing_backup_projects)}",
                )
                self.assertTrue(
                    all_successful_files.issubset(
                        backup_snapshot.get("__blender_files__", {})
                    ),
                    f"Backup missed successful file writes with "
                    f"{user_count} users",
                )

            database.database_file_path.unlink()
            recovered = FossaDB(network_path)
            recovered_snapshot = recovered.GetDatabaseSnapshot()
            self.assertIn("smb-baseline", recovered_snapshot["__projects__"])
            self.assertTrue(
                all_successful_projects.issubset(
                    recovered_snapshot["__projects__"]
                )
            )
            self.assertTrue(
                all_successful_files.issubset(
                    recovered_snapshot.get("__blender_files__", {})
                )
            )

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

    def test_transient_busy_primary_replacement_is_retried(self):
        self.database.SaveProject(
            "project-1",
            "Project One",
            "Active",
            str(self.network_path),
            "ABC",
        )
        original_replace = os.replace
        busy_failures_remaining = 2

        def fail_transiently(source, destination):
            nonlocal busy_failures_remaining
            if (
                Path(destination) == self.database.database_file_path
                and busy_failures_remaining
            ):
                busy_failures_remaining -= 1
                raise OSError(errno.EBUSY, "Resource busy")
            return original_replace(source, destination)

        with patch("db.fossadb.os.replace", side_effect=fail_transiently):
            self.database.SaveProject(
                "project-2",
                "Project Two",
                "Active",
                str(self.network_path),
                "DEF",
            )

        self.assertEqual(busy_failures_remaining, 0)
        snapshot = self.database.GetDatabaseSnapshot()
        self.assertEqual(
            set(snapshot["__projects__"]),
            {"project-1", "project-2"},
        )
        self.assertEqual(
            json.loads(
                self.database.backup_file_path.read_text(encoding="utf-8")
            ),
            snapshot,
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
