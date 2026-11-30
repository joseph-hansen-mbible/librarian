import datetime
import errno
import hashlib
import json
import os
import stat
import sys
import time
from pathlib import Path
import uuid
import re
import shutil
from copy import deepcopy

from db import file_lock
from db.project_methods import ProjectMethods
from db.project_structure import ProjectStructure
from workers.platform_dirs import PlatformDirs

DATABASE_REPLACE_RETRY_TIMEOUT_SECONDS = 10
DATABASE_REPLACE_RETRY_DELAY_SECONDS = 0.1
DATABASE_REPLACE_MAX_RETRY_DELAY_SECONDS = 1


class FossaDB(ProjectMethods):
    PROJECTS_KEY = ProjectMethods.PROJECTS_KEY
    PROJECT_STATUS_VALUES = ProjectStructure.PROJECT_STATUS_VALUES
    SCENE_NUMBER_PATTERN = ProjectStructure.SCENE_NUMBER_PATTERN
    SHOT_NAME_PATTERN = ProjectStructure.SHOT_NAME_PATTERN
    REQUIRED_PROJECT_APPROVALS = ProjectStructure.REQUIRED_APPROVALS
    
    def ResetStrandedCheckouts(self):
        """Discard every artist's current and pending Blender checkout."""
        with self._OpenDatabaseLock() as lock_file:
            self._FlockDatabase(lock_file, file_lock.LOCK_EX)
            try:
                database = self._ReadDatabase()
                cleared_artists = []

                for artist, artist_data in database.items():
                    if artist == "__blender_files__":
                        continue
                    if not isinstance(artist_data, dict):
                        continue

                    had_current_file = bool(artist_data.get("current_file"))
                    had_pending_file = bool(
                        artist_data.get("pending_create_file")
                    )
                    artist_data.pop("current_file", None)
                    artist_data.pop("pending_create_file", None)
                    artist_data.pop("unlock_ssot_request", None)
                    artist_data.pop("ssot_unlock_count", None)
                    artist_data.pop("current_file_checklist", None)
                    artist_data.pop("current_file_notes", None)
                    artist_data.pop("blender_open", None)
                    artist_data.pop("revision", None)

                    if had_current_file or had_pending_file:
                        cleared_artists.append(str(artist))

                files = database.get("__blender_files__", {})
                if isinstance(files, dict):
                    for file_record in files.values():
                        if not isinstance(file_record, dict):
                            continue
                        file_record.pop("unlock_requested", None)
                        file_record.pop("unlock_approval_names", None)
                        file_record.pop("unlock_approvals", None)
                        file_record.pop("unlock_ssot_ready", None)
                        file_record.pop("unlock_rejection_names", None)
                        file_record.pop("unlock_rejection_log", None)
                        file_record.pop("unlock_approval_log", None)

                self._WriteDatabase(database)

                (self.network_base_path / "fossa" / "cache.flf").unlink(
                    missing_ok=True
                )

                return cleared_artists
            finally:
                self._FlockDatabase(lock_file, file_lock.LOCK_UN)

    def __init__(self, network_base_path):
        self.network_base_path = Path(network_base_path).resolve()
        self.database_file_path = self.network_base_path / "fossa.db"
        self.backup_file_path = self.network_base_path / "fossa.db.bak"
        self.initialized_marker_path = (
            self.network_base_path / ".fossa.db.initialized"
        )
        network_path_hash = hashlib.sha256(
            os.fsencode(str(self.network_base_path))
        ).hexdigest()
        local_data_path = PlatformDirs(
            "Fossa",
            "Joseph Hansen",
        ).user_data_path
        self.local_database_marker_path = (
            local_data_path / f"network-db-{network_path_hash}.initialized"
        )
        self.lock_file_path = self.network_base_path / ".fossa.db.lock"
        self._storage_diagnostic_reported = False
        try:
            if (
                sys.platform == "darwin"
                and not self._MacVolumeIsMounted(
                    str(self.network_base_path)
                )
            ):
                raise FileNotFoundError(
                    "Configured SMB network volume is not mounted: "
                    f"{self.network_base_path}"
                )
            if not self.network_base_path.is_dir():
                raise FileNotFoundError(
                    f"FossaDB network path is unavailable: {self.network_base_path}"
                )
            self._EnsureDatabaseFile()
        except Exception as error:
            self._ReportFailure(f"FossaDB initialization failed: {error}")
            raise

    @staticmethod
    def _MacVolumeIsMounted(network_path, mount_check=None):
        if mount_check is None:
            mount_check = os.path.ismount
        network_path = str(network_path)
        volume_prefix = "/Volumes/"
        if network_path == "/Volumes":
            return False
        if not network_path.startswith(volume_prefix):
            return True

        candidate = "/Volumes"
        for component in network_path[len(volume_prefix):].split("/"):
            if not component:
                continue
            candidate = f"{candidate}/{component}"
            if mount_check(candidate):
                return True
        return False

    def _ReportFailure(self, message, network_base_path=None, artist="FossaDB"):
        if (
            sys.platform == "darwin"
            and not self._MacVolumeIsMounted(
                str(self.network_base_path)
            )
        ):
            print(f"FossaDB failure: {message}", file=sys.stderr)
            return False

        reporter = None
        try:
            from workers.core import FossaWorker, LFRoles

            reporter_path = Path(
                network_base_path or self.network_base_path
            ).resolve()
            db_root = self.network_base_path.resolve()
            if not reporter_path.is_relative_to(db_root):
                reporter_path = db_root
            reporter = FossaWorker(
                LFRoles.RECORDS,
                reporter_path,
                artist,
                self,
            )
            return reporter.LogToRecords(f"failure: {message}")
        except Exception:
            return False
        finally:
            if reporter is not None:
                try:
                    reporter.Destroy()
                except Exception:
                    pass

    def _EnsureDatabaseFile(self):
        with self._OpenDatabaseLock() as lock_file:
            self._FlockDatabase(lock_file, file_lock.LOCK_EX)
            try:
                if self.database_file_path.exists():
                    self._ReadDatabase()
                    self._AtomicCopy(
                        self.database_file_path,
                        self.backup_file_path,
                    )
                    self._MarkDatabaseInitialized()
                elif self.backup_file_path.exists():
                    self._ReadDatabase()
                    self._MarkDatabaseInitialized()
                elif (
                    self.initialized_marker_path.exists()
                    or self.local_database_marker_path.exists()
                ):
                    message = (
                        "Fossa database and its backup are both missing; "
                        "refusing to create an empty database"
                    )
                    self._ReportFailure(message)
                    raise FileNotFoundError(message)
                else:
                    if not self.network_base_path.is_dir():
                        raise FileNotFoundError(
                            "Fossa database is missing and the network path "
                            "is unavailable"
                        )
                    message = (
                        "Fossa database file was missing; the verified network "
                        "path is available, so recreating an empty database"
                    )
                    self._ReportFailure(message)
                    self._WriteDatabase({})
            finally:
                self._FlockDatabase(lock_file, file_lock.LOCK_UN)

    @staticmethod
    def _ReadDatabaseFile(database_path):
        with database_path.open(mode="r", encoding="utf-8") as file:
            database = json.load(file)
        if not isinstance(database, dict):
            raise ValueError(
                f"Fossa database must be a JSON object: {database_path}"
            )
        return database

    def _ReadDatabase(self):
        if not self.database_file_path.exists():
            if self.backup_file_path.is_file():
                return self._RestoreDatabaseFromBackup()
            message = (
                f"Fossa database file is missing and no backup is available: "
                f"{self.database_file_path}"
            )
            self._ReportFailure(message)
            raise FileNotFoundError(message)

        last_error = OSError("Fossa database read retry exhausted")
        for attempt in range(5):
            try:
                return self._ReadDatabaseFile(self.database_file_path)
            except (OSError, json.JSONDecodeError, UnicodeDecodeError) as error:
                last_error = error
                if isinstance(error, OSError):
                    if not self._storage_diagnostic_reported:
                        print(
                            "Fossa database storage diagnostic:",
                            self.DiagnoseDatabaseStorage(
                                self.network_base_path
                            ),
                            file=sys.stderr,
                        )
                        self._storage_diagnostic_reported = True
                if attempt < 4:
                    time.sleep((attempt + 1) * 0.05)
            except ValueError as error:
                last_error = error
                if attempt < 4:
                    time.sleep((attempt + 1) * 0.05)
        if (
            self.backup_file_path.is_file()
            and isinstance(
                last_error,
                (json.JSONDecodeError, UnicodeDecodeError, ValueError),
            )
        ):
            return self._RestoreDatabaseFromBackup()
        if isinstance(last_error, FileNotFoundError) and self.backup_file_path.is_file():
            return self._RestoreDatabaseFromBackup()
        if isinstance(last_error, (json.JSONDecodeError, UnicodeDecodeError)):
            message = f"Fossa database JSON is corrupt: {last_error}"
            self._ReportFailure(message)
            raise last_error
        if isinstance(last_error, ValueError):
            self._ReportFailure(str(last_error))
            raise last_error
        message = f"Fossa database read failed: {last_error}"
        self._ReportFailure(message)
        raise last_error

    def _RestoreDatabaseFromBackup(self):
        try:
            database = self._ReadDatabaseFile(self.backup_file_path)
        except (OSError, ValueError, json.JSONDecodeError, UnicodeDecodeError) as error:
            message = (
                f"Fossa database backup is unavailable or corrupt: "
                f"{self.backup_file_path}: {error}"
            )
            self._ReportFailure(message)
            raise RuntimeError(message) from error

        self._AtomicCopy(self.backup_file_path, self.database_file_path)
        self._ReportFailure(
            f"Restored Fossa database from backup: {self.backup_file_path}"
        )
        return database

    def _AtomicCopy(self, source_path, destination_path):
        temporary_path = Path(destination_path).with_name(
            f".{Path(destination_path).name}.{uuid.uuid4().hex}.tmp"
        )
        try:
            with Path(source_path).open("rb") as source:
                with temporary_path.open("xb") as destination:
                    shutil.copyfileobj(source, destination)
                    destination.flush()
                    os.fsync(destination.fileno())
            self._ReplaceFileWithRetry(temporary_path, destination_path)
            if os.name != "nt":
                try:
                    directory_fd = os.open(
                        str(Path(destination_path).parent),
                        os.O_RDONLY,
                    )
                    try:
                        os.fsync(directory_fd)
                    finally:
                        os.close(directory_fd)
                except OSError as error:
                    self._ReportFailure(
                        "Fossa database copy directory fsync failed "
                        f"after atomic replacement: {error}"
                    )
        finally:
            temporary_path.unlink(missing_ok=True)

    @staticmethod
    def _ReplaceFileWithRetry(source_path, destination_path):
        deadline = (
            time.monotonic() + DATABASE_REPLACE_RETRY_TIMEOUT_SECONDS
        )
        retry_delay = DATABASE_REPLACE_RETRY_DELAY_SECONDS
        transient_errors = {
            errno.EBUSY,
            errno.EACCES,
            errno.EPERM,
            getattr(errno, "ETXTBSY", errno.EBUSY),
        }

        while True:
            try:
                os.replace(source_path, destination_path)
                return
            except OSError as error:
                if error.errno not in transient_errors:
                    raise
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise
                time.sleep(min(retry_delay, remaining))
                retry_delay = min(
                    retry_delay * 2,
                    DATABASE_REPLACE_MAX_RETRY_DELAY_SECONDS,
                )

    def _MarkDatabaseInitialized(self):
        for marker_path in (
            self.initialized_marker_path,
            self.local_database_marker_path,
        ):
            marker_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with marker_path.open(mode="x", encoding="utf-8") as file:
                    file.write("initialized\n")
                    file.flush()
                    os.fsync(file.fileno())
            except FileExistsError:
                continue

    def IsConnected(self):
        if not self.network_base_path.is_dir():
            return False

        try:
            self.GetDatabaseSnapshot()
        except (OSError, RuntimeError, ValueError):
            return False
        return True

    def GetDatabaseSnapshot(self):
        """Return a consistent snapshot of the database JSON."""
        last_error = OSError("Fossa database lock retry exhausted")
        for attempt in range(5):
            try:
                with self._OpenDatabaseLock() as lock_file:
                    self._FlockDatabase(lock_file, file_lock.LOCK_EX)
                    try:
                        return self._ReadDatabase()
                    finally:
                        self._FlockDatabase(lock_file, file_lock.LOCK_UN)
            except OSError as error:
                last_error = error
                if attempt < 4:
                    time.sleep((attempt + 1) * 0.05)
        raise last_error

    def _OpenDatabaseLock(self):
        last_error = OSError("Fossa database lock open retry exhausted")
        for attempt in range(5):
            try:
                return self.lock_file_path.open(mode="a+", encoding="utf-8")
            except OSError as error:
                last_error = error
                if attempt < 4:
                    time.sleep((attempt + 1) * 0.05)
        raise last_error

    def _FlockDatabase(self, lock_file, operation):
        return file_lock.flock(
            lock_file.fileno(),
            operation,
            lock_path=self.lock_file_path,
        )

    @staticmethod
    def DiagnoseDatabaseStorage(network_base_path):
        """Inspect database and lock state without modifying the network path."""
        network_base_path = Path(network_base_path).expanduser()
        database_path = network_base_path / "fossa.db"
        backup_path = network_base_path / "fossa.db.bak"
        lock_path = network_base_path / ".fossa.db.lock"
        exclusive_lock_path = Path(f"{lock_path}.exclusive")
        diagnostic = {
            "network_path": str(network_base_path),
            "read_only": True,
            "network_path_is_dir": network_base_path.is_dir(),
            "network_volume_mounted": (
                FossaDB._MacVolumeIsMounted(str(network_base_path))
                if sys.platform == "darwin"
                else "not_checked"
            ),
            "database_path": str(database_path),
            "backup_path": str(backup_path),
            "lock_path": str(lock_path),
            "exclusive_lock_path": str(exclusive_lock_path),
            "remote_smb_handles_visible": False,
        }

        for label, path in (
            ("database", database_path),
            ("backup", backup_path),
            ("lock_file", lock_path),
        ):
            try:
                file_stat = path.stat()
                diagnostic[f"{label}_exists"] = True
                diagnostic[f"{label}_size"] = file_stat.st_size
                diagnostic[f"{label}_modified"] = (
                    datetime.datetime.fromtimestamp(
                        file_stat.st_mtime,
                        datetime.timezone.utc,
                    ).isoformat()
                )
                if label in {"database", "backup"}:
                    diagnostic[f"{label}_mode"] = oct(
                        stat.S_IMODE(file_stat.st_mode)
                    )
            except FileNotFoundError:
                diagnostic[f"{label}_exists"] = False
            except OSError as error:
                diagnostic[f"{label}_stat_error"] = (
                    f"{type(error).__name__}: errno={error.errno} {error}"
                )

        for label, path in (
            ("database", database_path),
            ("backup", backup_path),
        ):
            try:
                FossaDB._ReadDatabaseFile(path)
                diagnostic[f"{label}_json_status"] = "valid object"
            except FileNotFoundError:
                diagnostic[f"{label}_json_status"] = "missing"
            except (OSError, ValueError, UnicodeDecodeError) as error:
                diagnostic[f"{label}_json_status"] = (
                    f"{type(error).__name__}: errno={getattr(error, 'errno', None)} "
                    f"{error}"
                )

        try:
            diagnostic["exclusive_lock_exists"] = (
                exclusive_lock_path.exists()
            )
            if diagnostic["exclusive_lock_exists"]:
                diagnostic["exclusive_lock_owner"] = (
                    exclusive_lock_path.read_text(encoding="utf-8").strip()
                )
        except (OSError, UnicodeDecodeError) as error:
            diagnostic["exclusive_lock_read_error"] = (
                f"{type(error).__name__}: errno={getattr(error, 'errno', None)} "
                f"{error}"
            )

        try:
            diagnostic["temporary_files"] = sorted(
                path.name
                for path in network_base_path.iterdir()
                if path.name.startswith(".fossa.db.")
                and path.name.endswith(".tmp")
            )
        except OSError as error:
            diagnostic["temporary_files_error"] = (
                f"{type(error).__name__}: errno={error.errno} {error}"
            )

        return diagnostic

    def _WriteDatabase(self, database):
        if not isinstance(database, dict):
            message = "Refusing to write a Fossa database that is not a JSON object"
            self._ReportFailure(message)
            raise ValueError(message)

        if (
            not self.database_file_path.exists()
            and self.backup_file_path.is_file()
        ):
            self._RestoreDatabaseFromBackup()

        existing_path = (
            self.database_file_path
            if self.database_file_path.exists()
            else self.backup_file_path
        )
        if database == {} and existing_path.is_file():
            try:
                existing = self._ReadDatabaseFile(existing_path)
                if existing:
                    message = (
                        "Refusing to replace a non-empty Fossa database with an "
                        "empty object"
                    )
                    self._ReportFailure(message)
                    raise RuntimeError(message)
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
                message = "Refusing to replace a corrupted Fossa database"
                self._ReportFailure(message)
                raise RuntimeError(message)

        temporary_path = self.database_file_path.with_name(
            f".fossa.db.{uuid.uuid4().hex}.tmp"
        )
        try:
            with temporary_path.open(mode="x", encoding="utf-8") as file:
                json.dump(database, file)
                file.flush()
                os.fsync(file.fileno())

            if self.database_file_path.is_file():
                self._AtomicCopy(
                    self.database_file_path,
                    self.backup_file_path,
                )
            elif not self.backup_file_path.is_file():
                self._AtomicCopy(temporary_path, self.backup_file_path)

            self._ReplaceFileWithRetry(
                temporary_path,
                self.database_file_path,
            )
            if os.name != "nt":
                try:
                    directory_fd = os.open(
                        str(self.database_file_path.parent),
                        os.O_RDONLY,
                    )
                    try:
                        os.fsync(directory_fd)
                    finally:
                        os.close(directory_fd)
                except OSError as error:
                    message = (
                        "Fossa database directory fsync failed after "
                        f"atomic replacement: {error}"
                    )
                    self._ReportFailure(message)

            self._AtomicCopy(
                self.database_file_path,
                self.backup_file_path,
            )
            self._MarkDatabaseInitialized()
        finally:
            temporary_path.unlink(missing_ok=True)

    def TryUpdateFromNetworkCache(
        self, artist, network_cache_path, failure_reporter=None
    ):
        try:
            return self._TryUpdateFromNetworkCache(artist, network_cache_path)
        except Exception as error:
            message = (
                f"FossaDB cache update failed: "
                f"{type(error).__name__}: {error}"
            )
            if failure_reporter is None:
                self._ReportFailure(
                    message,
                    network_base_path=Path(network_cache_path).parent.parent,
                    artist=artist,
                )
            else:
                try:
                    failure_reporter(message)
                except Exception:
                    pass
            raise

    def CanCheckOutBlenderFile(
        self,
        artist,
        filepath,
        failure_reporter=None,
        network_base_path=None,
        allow_pending_create=False,
    ):
        """Return whether the file is free, reserving it for this artist on success."""
        try:
            return self._TryReserveBlenderFile(
                artist,
                filepath,
                allow_pending_create=allow_pending_create,
            )
        except Exception as error:
            message = (
                f"Blender file checkout check failed: "
                f"{type(error).__name__}: {error}"
            )
            if failure_reporter is None:
                self._ReportFailure(
                    message,
                    network_base_path=network_base_path,
                    artist=artist,
                )
            else:
                try:
                    failure_reporter(message)
                except Exception:
                    pass
            raise

    def MarkBlenderFileCreationPending(self, artist, filepath):
        artist = str(artist)
        if not artist:
            raise ValueError("Artist must not be empty")
        if not str(filepath):
            raise ValueError("Filepath must not be empty")
        requested_path = str(Path(filepath).expanduser().resolve())

        with self._OpenDatabaseLock() as lock_file:
            self._FlockDatabase(lock_file, file_lock.LOCK_EX)
            try:
                database = self._ReadDatabase()
                artist_data = database.get(artist, {})
                if not isinstance(artist_data, dict):
                    raise ValueError(
                        f"Cache data for {artist!r} must be a JSON object"
                    )

                current_file = artist_data.get("current_file")
                if current_file not in (None, ""):
                    if not isinstance(current_file, str):
                        raise ValueError(
                            f"Current file for {artist!r} must be a string"
                        )
                    raise RuntimeError(
                        f"{artist!r} already has an active Blender checkout"
                    )

                pending_file = artist_data.get("pending_create_file")
                if pending_file not in (None, "", requested_path):
                    raise RuntimeError(
                        f"{artist!r} already has a pending Blender file creation"
                    )

                for owner, owner_data in database.items():
                    if owner == "__blender_files__":
                        continue
                    if not isinstance(owner_data, dict):
                        continue
                    if owner == artist:
                        continue
                    for field in ("current_file", "pending_create_file"):
                        owned_path = owner_data.get(field)
                        if not isinstance(owned_path, str) or not owned_path:
                            continue
                        if (
                            Path(owned_path).expanduser().resolve()
                            == Path(requested_path)
                        ):
                            raise RuntimeError(
                                f"{owner!r} already owns Blender file "
                                f"{requested_path}"
                            )
                artist_data["pending_create_file"] = requested_path
                database[artist] = artist_data
                self._WriteDatabase(database)
                return requested_path
            finally:
                self._FlockDatabase(lock_file, file_lock.LOCK_UN)

    def ClearBlenderFileCreationPending(self, artist, filepath):
        artist = str(artist)
        requested_path = str(Path(filepath).expanduser().resolve())

        with self._OpenDatabaseLock() as lock_file:
            self._FlockDatabase(lock_file, file_lock.LOCK_EX)
            try:
                database = self._ReadDatabase()
                artist_data = database.get(artist)
                if not isinstance(artist_data, dict):
                    return False
                if artist_data.get("pending_create_file") != requested_path:
                    return False
                del artist_data["pending_create_file"]
                self._WriteDatabase(database)
                return True
            finally:
                self._FlockDatabase(lock_file, file_lock.LOCK_UN)

    def UpdateBlenderFileChecklist(self, artist, filepath, checklist):
        artist = str(artist)
        if not artist:
            raise ValueError("Artist must not be empty")
        requested_path = str(Path(filepath).expanduser().resolve())
        if not isinstance(checklist, dict):
            raise ValueError("Blender file checklist must be a JSON object")
        if any(
            not isinstance(key, str) or not isinstance(value, bool)
            for key, value in checklist.items()
        ):
            raise ValueError(
                "Blender file checklist keys must be text and values must be booleans"
            )

        with self._OpenDatabaseLock() as lock_file:
            self._FlockDatabase(lock_file, file_lock.LOCK_EX)
            try:
                database = self._ReadDatabase()
                files = database.setdefault("__blender_files__", {})
                if not isinstance(files, dict):
                    raise ValueError("Blender file index must be a JSON object")
                file_record = files.get(requested_path, {})
                if not isinstance(file_record, dict):
                    raise ValueError(
                        f"Blender file metadata for {requested_path!r} "
                        "must be a JSON object"
                    )
                file_record["checklist"] = dict(checklist)
                files[requested_path] = file_record

                artist_data = database.get(artist)
                if isinstance(artist_data, dict):
                    artist_data["current_file_checklist"] = dict(checklist)
                self._WriteDatabase(database)
                return True
            finally:
                self._FlockDatabase(lock_file, file_lock.LOCK_UN)

    def _MakeBlenderFileSSOTLocked(self, database, filepath):
        requested_path = str(Path(filepath).expanduser().resolve())
        files = database.setdefault("__blender_files__", {})
        if not isinstance(files, dict):
            raise ValueError("Blender file index must be a JSON object")

        file_record = files.get(requested_path)
        if not isinstance(file_record, dict):
            raise ValueError("Unknown Blender file")

        checklist = file_record.get("checklist", {})
        if not isinstance(checklist, dict) or not checklist:
            raise ValueError("This Blender file has no SSOT checklist")
        if any(value is not True for value in checklist.values()):
            raise ValueError("The SSOT checklist must be complete")

        approval_count = file_record.get("unlock_approvals", 0)
        if not isinstance(approval_count, int) or isinstance(approval_count, bool):
            approval_count = 0
        if approval_count < self.REQUIRED_PROJECT_APPROVALS:
            raise ValueError("Two SSOT approvals are required")

        source_path = Path(requested_path)
        if not source_path.is_file():
            raise FileNotFoundError(
                f"Cannot make SSOT: Blender file does not exist: {source_path}"
            )
        target_path = source_path.with_name(
            re.sub(r"_wip_", "_ssot_", source_path.name, flags=re.IGNORECASE)
        )
        if target_path == source_path:
            stem = source_path.stem
            if stem.lower().endswith("_wip"):
                stem = stem[:-4] + "_ssot"
            else:
                stem = re.sub(r"wip", "ssot", stem, flags=re.IGNORECASE)
            target_path = source_path.with_name(stem + source_path.suffix)
        if target_path == source_path:
            raise ValueError("Could not derive an SSOT Blender filename")

        target_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_path, target_path)

        ssot_record = deepcopy(file_record)
        ssot_record["filepath"] = str(target_path)
        ssot_record["status"] = "ssot"
        ssot_record["unlock_requested"] = False
        ssot_record["unlock_ssot_ready"] = False
        ssot_record["unlock_approvals"] = approval_count
        ssot_record["checklist"] = dict(checklist)
        ssot_record["notes"] = (
            file_record["notes"]
            if isinstance(file_record.get("notes"), str)
            else ""
        )
        files[str(target_path)] = ssot_record
        return str(target_path)

    def MakeBlenderFileSSOT(self, artist, filepath):
        artist = str(artist)
        requested_path = str(Path(filepath).expanduser().resolve())
        with self._OpenDatabaseLock() as lock_file:
            self._FlockDatabase(lock_file, file_lock.LOCK_EX)
            try:
                database = self._ReadDatabase()
                target_path = self._MakeBlenderFileSSOTLocked(
                    database,
                    requested_path,
                )
                self._WriteDatabase(database)
                return target_path
            finally:
                self._FlockDatabase(lock_file, file_lock.LOCK_UN)

    def UpdateBlenderFileNotes(self, artist, filepath, notes):
        artist = str(artist)
        requested_path = str(Path(filepath).expanduser().resolve())
        if not artist:
            raise ValueError("Artist must not be empty")
        if not isinstance(notes, str):
            raise ValueError("Blender file notes must be text")

        with self._OpenDatabaseLock() as lock_file:
            self._FlockDatabase(lock_file, file_lock.LOCK_EX)
            try:
                database = self._ReadDatabase()
                files = database.setdefault("__blender_files__", {})
                if not isinstance(files, dict):
                    raise ValueError("Blender file index must be a JSON object")
                file_record = files.get(requested_path)
                if not isinstance(file_record, dict):
                    raise ValueError(
                        f"Blender file metadata for {requested_path!r} "
                        "must be a JSON object"
                    )
                file_record["notes"] = notes
                files[requested_path] = file_record

                artist_data = database.get(artist)
                if isinstance(artist_data, dict):
                    artist_data["current_file_notes"] = notes
                self._WriteDatabase(database)
                return True
            finally:
                self._FlockDatabase(lock_file, file_lock.LOCK_UN)

    def RequestSSOTUnlock(self, artist, filepath):
        artist = str(artist)
        requested_path = str(Path(filepath).expanduser().resolve())
        if not artist:
            raise ValueError("Artist must not be empty")

        with self._OpenDatabaseLock() as lock_file:
            self._FlockDatabase(lock_file, file_lock.LOCK_EX)
            try:
                database = self._ReadDatabase()
                artist_data = database.get(artist)
                if not isinstance(artist_data, dict):
                    raise ValueError(f"Unknown artist {artist!r}")
                if artist_data.get("current_file") != requested_path:
                    raise ValueError("Only the checked-out artist can request unlock")

                files = database.setdefault("__blender_files__", {})
                if not isinstance(files, dict):
                    raise ValueError("Blender file index must be a JSON object")
                file_record = files.get(requested_path, {})
                if not isinstance(file_record, dict):
                    file_record = {}
                checklist = file_record.get("checklist", {})
                if not isinstance(checklist, dict) or not checklist:
                    raise ValueError("This Blender file has no SSOT checklist")
                if any(value is not True for value in checklist.values()):
                    raise ValueError("The SSOT checklist must be complete")

                file_record["unlock_approval_names"] = []
                file_record["unlock_approvals"] = 0
                file_record["unlock_requested"] = True
                file_record["unlock_rejection_names"] = []
                file_record["unlock_approval_log"] = []
                file_record["unlock_rejection_log"] = []
                files[requested_path] = file_record
                artist_data["unlock_ssot_request"] = True
                artist_data["ssot_unlock_count"] = 0
                database[artist] = artist_data
                self._WriteDatabase(database)
                return True
            finally:
                self._FlockDatabase(lock_file, file_lock.LOCK_UN)

    def RejectSSOTUnlock(self, artist, filepath, reviewer):
        artist = str(artist)
        reviewer = str(reviewer)
        requested_path = str(Path(filepath).expanduser().resolve())
        if not reviewer:
            raise ValueError("Reviewer must not be empty")
        if reviewer == artist:
            raise ValueError("The checked-out artist cannot reject their own unlock")

        with self._OpenDatabaseLock() as lock_file:
            self._FlockDatabase(lock_file, file_lock.LOCK_EX)
            try:
                database = self._ReadDatabase()
                files = database.setdefault("__blender_files__", {})
                if not isinstance(files, dict):
                    raise ValueError("Blender file index must be a JSON object")
                file_record = files.get(requested_path, {})
                if not isinstance(file_record, dict):
                    raise ValueError("Unknown Blender file")
                if not file_record.get("unlock_requested", False):
                    raise ValueError("No SSOT unlock has been requested")

                rejections = file_record.get("unlock_rejection_names", [])
                if not isinstance(rejections, list):
                    rejections = []
                rejections = [name for name in rejections if isinstance(name, str)]
                if reviewer not in rejections:
                    rejections.append(reviewer)
                rejection_log = file_record.get("unlock_rejection_log", [])
                if not isinstance(rejection_log, list):
                    rejection_log = []
                rejection_log.append(
                    {
                        "reviewer": reviewer,
                        "decision": "rejected",
                        "timestamp": datetime.datetime.now(
                            datetime.timezone.utc
                        ).isoformat(),
                    }
                )
                file_record["unlock_rejection_names"] = rejections
                file_record["unlock_rejection_log"] = rejection_log
                file_record["unlock_requested"] = False
                file_record["unlock_approval_names"] = []
                file_record["unlock_approvals"] = 0
                files[requested_path] = file_record

                owner_data = database.get(artist)
                if isinstance(owner_data, dict):
                    owner_data["unlock_ssot_request"] = False
                    owner_data["ssot_unlock_count"] = 0
                    database[artist] = owner_data
                self._WriteDatabase(database)
                return True
            finally:
                self._FlockDatabase(lock_file, file_lock.LOCK_UN)

    def ApproveSSOTUnlock(self, artist, filepath, reviewer):
        artist = str(artist)
        reviewer = str(reviewer)
        requested_path = str(Path(filepath).expanduser().resolve())
        if not reviewer:
            raise ValueError("Reviewer must not be empty")
        if reviewer == artist:
            raise ValueError("The checked-out artist cannot approve their own unlock")

        with self._OpenDatabaseLock() as lock_file:
            self._FlockDatabase(lock_file, file_lock.LOCK_EX)
            try:
                database = self._ReadDatabase()
                files = database.setdefault("__blender_files__", {})
                if not isinstance(files, dict):
                    raise ValueError("Blender file index must be a JSON object")
                file_record = files.get(requested_path, {})
                if not isinstance(file_record, dict):
                    raise ValueError("Unknown Blender file")
                if not file_record.get("unlock_requested", False):
                    raise ValueError("No SSOT unlock has been requested")

                approvals = file_record.get("unlock_approval_names", [])
                if not isinstance(approvals, list):
                    approvals = []
                approvals = [name for name in approvals if isinstance(name, str)]
                if len(approvals) >= self.REQUIRED_PROJECT_APPROVALS:
                    raise ValueError("This SSOT unlock already has two approvals")
                if reviewer in approvals:
                    raise ValueError(f"{reviewer} has already approved this unlock")

                approvals.append(reviewer)
                approvals = approvals[:self.REQUIRED_PROJECT_APPROVALS]
                approval_log = file_record.get("unlock_approval_log", [])
                if not isinstance(approval_log, list):
                    approval_log = []
                approval_log.append(
                    {
                        "reviewer": reviewer,
                        "decision": "approved",
                        "timestamp": datetime.datetime.now(
                            datetime.timezone.utc
                        ).isoformat(),
                    }
                )
                file_record["unlock_approval_log"] = approval_log
                approval_count = len(approvals)
                file_record["unlock_approval_names"] = approvals
                file_record["unlock_approvals"] = approval_count
                if approval_count >= self.REQUIRED_PROJECT_APPROVALS:
                    self._MakeBlenderFileSSOTLocked(
                        database,
                        requested_path,
                    )
                    file_record = files[requested_path]
                    file_record["unlock_ssot_ready"] = True
                    file_record["unlock_requested"] = False
                files[requested_path] = file_record

                owner_data = database.get(artist)
                if isinstance(owner_data, dict):
                    owner_data["ssot_unlock_count"] = approval_count
                    database[artist] = owner_data
                self._WriteDatabase(database)
                return approval_count
            finally:
                self._FlockDatabase(lock_file, file_lock.LOCK_UN)

    def RecordBlenderFileUse(self, artist, filepath, metadata):
        artist = str(artist)
        if not artist:
            raise ValueError("Artist must not be empty")
        if not str(filepath):
            raise ValueError("Filepath must not be empty")
        if not isinstance(metadata, dict):
            raise ValueError("Blender file metadata must be a JSON object")
        requested_path = str(Path(filepath).expanduser().resolve())
        opened_at = datetime.datetime.now(datetime.timezone.utc).isoformat(
            timespec="seconds"
        )

        with self._OpenDatabaseLock() as lock_file:
            self._FlockDatabase(lock_file, file_lock.LOCK_EX)
            try:
                database = self._ReadDatabase()
                files = database.setdefault("__blender_files__", {})
                if not isinstance(files, dict):
                    raise ValueError("Blender file index must be a JSON object")
                file_record = files.get(requested_path, {})
                if not isinstance(file_record, dict):
                    raise ValueError(
                        f"Blender file metadata for {requested_path!r} "
                        "must be a JSON object"
                    )

                opened_by = file_record.get("last_opened_by_artist", {})
                if not isinstance(opened_by, dict):
                    raise ValueError(
                        f"Open history for {requested_path!r} must be a JSON object"
                    )
                file_record.update(metadata)
                opened_by[artist] = opened_at
                file_record["last_opened_by_artist"] = opened_by
                files[requested_path] = file_record
                self._WriteDatabase(database)
                return opened_at
            finally:
                self._FlockDatabase(lock_file, file_lock.LOCK_UN)

    def _TryReserveBlenderFile(
        self,
        artist,
        filepath,
        allow_pending_create=False,
    ):
        artist = str(artist)
        if not artist:
            raise ValueError("Artist must not be empty")
        requested_path = Path(filepath).expanduser().resolve()
        if not str(filepath):
            raise ValueError("Filepath must not be empty")

        with self._OpenDatabaseLock() as lock_file:
            for attempt in range(5):
                try:
                    self._FlockDatabase(lock_file, file_lock.LOCK_EX)
                    break
                except BlockingIOError:
                    if attempt == 4:
                        return False
                    time.sleep((attempt + 1) * 0.02)

            try:
                database = self._ReadDatabase()
                artist_data = database.get(artist, {})
                if not isinstance(artist_data, dict):
                    raise ValueError(
                        f"Cache data for {artist!r} must be a JSON object"
                    )
                current_file = artist_data.get("current_file")
                if current_file not in (None, ""):
                    if not isinstance(current_file, str):
                        raise ValueError(
                            f"Current file for {artist!r} must be a string"
                        )
                    return False
                pending_file = artist_data.get("pending_create_file")
                if pending_file not in (None, ""):
                    if not isinstance(pending_file, str):
                        raise ValueError(
                            f"Pending file for {artist!r} must be a string"
                        )
                    if (
                        Path(pending_file).expanduser().resolve()
                        != requested_path
                    ):
                        return False
                    if not allow_pending_create:
                        return False
                elif allow_pending_create:
                    return False

                for owner, cache_data in database.items():
                    if not isinstance(cache_data, dict):
                        raise ValueError(
                            f"Cache data for {owner!r} must be a JSON object"
                        )
                    if owner == artist:
                        continue
                    if owner == "__blender_files__":
                        continue

                    current_file = cache_data.get("current_file")
                    if current_file not in (None, ""):
                        if not isinstance(current_file, str):
                            raise ValueError(
                                f"Current file for {owner!r} must be a string"
                            )
                        if (
                            Path(current_file).expanduser().resolve()
                            == requested_path
                        ):
                            return False

                    pending_file = cache_data.get("pending_create_file")
                    if pending_file not in (None, ""):
                        if not isinstance(pending_file, str):
                            raise ValueError(
                                f"Pending file for {owner!r} must be a string"
                            )
                        if (
                            Path(pending_file).expanduser().resolve()
                            == requested_path
                        ):
                            return False

                artist_data["current_file"] = str(requested_path)
                if artist_data.get("pending_create_file") == str(requested_path):
                    artist_data.pop("pending_create_file", None)
                database[artist] = artist_data
                self._WriteDatabase(database)
                return True
            finally:
                self._FlockDatabase(lock_file, file_lock.LOCK_UN)

    def _TryUpdateFromNetworkCache(self, artist, network_cache_path):
        network_cache_path = Path(network_cache_path)
        with self._OpenDatabaseLock() as lock_file:
            try:
                self._FlockDatabase(lock_file, file_lock.LOCK_EX | file_lock.LOCK_NB)
            except BlockingIOError:
                return False

            try:
                if not network_cache_path.exists():
                    return True

                with network_cache_path.open(mode="r", encoding="utf-8") as file:
                    cache_data = json.load(file)
                if not isinstance(cache_data, dict):
                    raise ValueError("Network cache must be a JSON object")

                database = self._ReadDatabase()
                artist = str(artist)
                artist_data = database.get(artist, {})
                if not isinstance(artist_data, dict):
                    raise ValueError(
                        f"Cache data for {artist!r} must be a JSON object"
                    )

                cache_revision = cache_data.get("revision")
                if (
                    not isinstance(cache_revision, int)
                    or isinstance(cache_revision, bool)
                    or cache_revision < 0
                ):
                    if "revision" in cache_data:
                        raise ValueError(
                            "Network cache revision must be a non-negative integer"
                        )
                    existing_revision = artist_data.get("revision", 0)
                    if (
                        not isinstance(existing_revision, int)
                        or isinstance(existing_revision, bool)
                        or existing_revision < 0
                    ):
                        existing_revision = 0
                    cache_revision = existing_revision + 1
                    cache_data["revision"] = cache_revision
                if "blender_open" not in cache_data:
                    cache_data["blender_open"] = bool(
                        cache_data.get("current_file")
                    )
                existing_revision = artist_data.get("revision")
                if (
                    isinstance(existing_revision, int)
                    and not isinstance(existing_revision, bool)
                    and cache_revision < existing_revision
                ):
                    network_cache_path.unlink(missing_ok=True)
                    return True

                if cache_data.get("blender_open") is False:
                    closing_file = cache_data.get("closing_file", "")
                    if closing_file:
                        closing_file = str(
                            Path(closing_file).expanduser().resolve()
                        )
                        active_checkout = artist_data.get("current_file", "")
                        if isinstance(active_checkout, str) and active_checkout:
                            active_checkout = str(
                                Path(active_checkout).expanduser().resolve()
                            )
                        if active_checkout != closing_file:
                            increment_from = cache_data.get(
                                "increment_from",
                                "",
                            )
                            increment_to = cache_data.get(
                                "increment_to",
                                "",
                            )
                            if increment_from:
                                increment_from = str(
                                    Path(increment_from)
                                    .expanduser()
                                    .resolve()
                                )
                            if increment_to:
                                increment_to = str(
                                    Path(increment_to)
                                    .expanduser()
                                    .resolve()
                                )
                            if not (
                                active_checkout == increment_from
                                and closing_file == increment_to
                                and increment_to
                                and Path(increment_to).is_file()
                            ):
                                network_cache_path.unlink(missing_ok=True)
                                return True

                    incoming_checklist = cache_data.get(
                        "current_file_checklist",
                        {},
                    )
                    if not isinstance(incoming_checklist, dict):
                        incoming_checklist = {}
                    cache_data["current_file_checklist"] = dict(
                        incoming_checklist
                    )

                    incoming_notes = cache_data.get(
                        "current_file_notes",
                        "",
                    )
                    if not isinstance(incoming_notes, str):
                        incoming_notes = ""
                    cache_data["current_file_notes"] = incoming_notes

                    closing_file = artist_data.get("current_file", "")
                    if isinstance(closing_file, str) and closing_file:
                        files = database.setdefault("__blender_files__", {})
                        if isinstance(files, dict):
                            closing_record = files.get(closing_file)
                            if isinstance(closing_record, dict):
                                closing_record["checklist"] = dict(
                                    incoming_checklist
                                )
                                closing_record["notes"] = incoming_notes

                    cache_data["unlock_ssot_request"] = bool(
                        artist_data.get("unlock_ssot_request", False)
                    )
                    unlock_count = artist_data.get("ssot_unlock_count", 0)
                    if not isinstance(unlock_count, int):
                        unlock_count = 0
                    cache_data["ssot_unlock_count"] = unlock_count

                increment_from = str(cache_data.get("increment_from", "") or "")
                increment_to = str(cache_data.get("increment_to", "") or "")
                if increment_from or increment_to:
                    increment_from = str(
                        Path(increment_from).expanduser().resolve()
                    ) if increment_from else ""
                    increment_to = str(
                        Path(increment_to).expanduser().resolve()
                    ) if increment_to else ""
                    if (
                        not increment_from
                        or not increment_to
                        or increment_from == increment_to
                        or not Path(increment_to).is_file()
                    ):
                        raise ValueError(
                            "Invalid incremental Blender save cache"
                        )
                    active_checkout = artist_data.get("current_file")
                    if active_checkout == increment_to:
                        increment_from = ""
                    elif active_checkout != increment_from:
                        raise ValueError(
                            "Incremental save no longer matches the active checkout"
                        )

                    if increment_from:
                        files = database.setdefault("__blender_files__", {})
                        if not isinstance(files, dict):
                            raise ValueError(
                                "Blender file index must be a JSON object"
                            )
                        old_record = files.get(increment_from, {})
                        if not isinstance(old_record, dict):
                            old_record = {}
                        new_record = dict(old_record)
                        checklist = cache_data.get(
                            "current_file_checklist",
                            {},
                        )
                        if not isinstance(checklist, dict):
                            checklist = {}
                        notes = cache_data.get("current_file_notes", "")
                        if not isinstance(notes, str):
                            notes = ""
                        new_record["checklist"] = dict(checklist)
                        new_record["notes"] = notes
                        version_suffix = Path(
                            increment_to
                        ).stem.rsplit("_", 1)[-1]
                        new_record["version"] = (
                            int(version_suffix)
                            if version_suffix.isdigit()
                            else old_record.get("version", 1)
                        )
                        new_record["filepath"] = increment_to
                        opened_by = new_record.get(
                            "last_opened_by_artist",
                            {},
                        )
                        if not isinstance(opened_by, dict):
                            opened_by = {}
                        opened_by[artist] = datetime.datetime.now(
                            datetime.timezone.utc
                        ).isoformat(timespec="seconds")
                        new_record["last_opened_by_artist"] = opened_by
                        files[increment_to] = new_record
                        artist_data["current_file"] = increment_to
                        artist_data["current_file_checklist"] = dict(
                            checklist
                        )
                        artist_data["current_file_notes"] = notes

                existing_recent_files = artist_data.get("recent_files", [])
                if not isinstance(existing_recent_files, list):
                    raise ValueError(
                        f"Recent files for {artist!r} must be a JSON array"
                    )
                incoming_recent_files = cache_data.get("recent_files", [])
                if not isinstance(incoming_recent_files, list):
                    raise ValueError(
                        f"Recent files for {artist!r} must be a JSON array"
                    )

                recent_files = []
                for filepath in (
                    existing_recent_files + incoming_recent_files
                ):
                    if filepath in recent_files:
                        recent_files.remove(filepath)
                    recent_files.append(filepath)
                cache_data["recent_files"] = recent_files
                if "pending_create_file" in artist_data:
                    cache_data["pending_create_file"] = artist_data[
                        "pending_create_file"
                    ]
                checklist = cache_data.get("current_file_checklist", {})
                if not isinstance(checklist, dict):
                    checklist = {}
                notes = cache_data.get("current_file_notes", "")
                if not isinstance(notes, str):
                    notes = ""
                current_file = cache_data.get("current_file", "")
                if isinstance(current_file, str) and current_file:
                    if (
                        not increment_from
                        and artist_data.get("current_file") != current_file
                    ):
                        network_cache_path.unlink(missing_ok=True)
                        return True
                    artist_data["current_file"] = str(
                        Path(current_file).expanduser().resolve()
                    )
                    files = database.setdefault("__blender_files__", {})
                    if isinstance(files, dict):
                        file_record = files.get(
                            str(Path(current_file).expanduser().resolve())
                        )
                        if isinstance(file_record, dict):
                            file_record["checklist"] = dict(checklist)
                            file_record["notes"] = notes
                    artist_data["current_file_checklist"] = dict(checklist)
                    artist_data["current_file_notes"] = notes
                elif current_file == "":
                    artist_data["current_file"] = ""
                    artist_data.pop("pending_create_file", None)
                    artist_data["current_file_checklist"] = dict(checklist)
                    artist_data["current_file_notes"] = notes

                cache_data.pop("increment_from", None)
                cache_data.pop("increment_to", None)
                if "pending_create_file" in artist_data:
                    cache_data["pending_create_file"] = artist_data[
                        "pending_create_file"
                    ]
                artist_data["revision"] = cache_data.get("revision", 0)
                artist_data["blender_open"] = bool(
                    cache_data.get("blender_open", False)
                )
                artist_data["recent_files"] = list(recent_files)
                artist_data["current_file_checklist"] = dict(checklist)
                artist_data["current_file_notes"] = notes
                artist_data["unlock_ssot_request"] = bool(
                    cache_data.get("unlock_ssot_request", False)
                )
                artist_data["ssot_unlock_count"] = cache_data.get(
                    "ssot_unlock_count", 0
                )
                database[artist] = artist_data
                self._WriteDatabase(database)
                network_cache_path.unlink()
                return True
            finally:
                self._FlockDatabase(lock_file, file_lock.LOCK_UN)
