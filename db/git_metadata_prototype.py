import json
import os
import re
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from pathlib import PurePosixPath
import subprocess
import tempfile
from threading import RLock
from urllib.parse import urlsplit
from uuid import uuid4

from db.project_structure import ProjectStructure
from gui.objects.BlenderFile import (
    normalize_checklist_definitions,
    project_codes,
    project_id_for_filepath,
    reconcile_file_checklist,
)


class GitMetadataError(RuntimeError):
    pass


class GitMetadataConflict(GitMetadataError):
    pass


class GitMetadataRepository:
    """Optimistic metadata store backed by one Git branch.

    The mutation callback may run more than once. It must be deterministic and
    must not perform side effects outside the provided state.
    """

    OPERATION_ID_TRAILER = "Fossa-Operation-ID:"
    OPERATION_RESULT_TRAILER = "Fossa-Operation-Result:"
    SCHEMA_VERSION = 1
    LEGACY_SSOT_PROMOTION_FIELDS = {
        "ssot_promotion_requested": "unlock_requested",
        "ssot_promotion_request_id": "unlock_request_id",
        "ssot_promotion_requested_by": "unlock_requested_by",
        "ssot_promotion_requested_at": "unlock_requested_at",
        "ssot_promotion_approval_names": "unlock_approval_names",
        "ssot_promotion_rejection_names": "unlock_rejection_names",
        "ssot_promotion_approvals": "unlock_approvals",
        "ssot_promotion_ready": "unlock_ssot_ready",
        "ssot_promotion_history": "ssot_unlock_history",
        "ssot_promotion_approval_log": "unlock_approval_log",
        "ssot_promotion_rejection_log": "unlock_rejection_log",
    }

    @staticmethod
    def resolve_known_file_path(state, filepath):
        paths = set()
        files = state.get("files", {})
        if not isinstance(files, dict):
            raise GitMetadataError("Files state must be a JSON object")
        paths.update(path for path in files if isinstance(path, str) and path)
        artists = state.get("artists", {})
        if not isinstance(artists, dict):
            raise GitMetadataError("Artists state must be a JSON object")
        for artist_state in artists.values():
            if not isinstance(artist_state, dict):
                continue
            current = artist_state.get("current_file")
            if isinstance(current, str) and current:
                paths.add(current)
            recent = artist_state.get("recent_files", [])
            if isinstance(recent, list):
                paths.update(
                    path for path in recent if isinstance(path, str) and path
                )

        def identity(path):
            normalized = os.path.normcase(os.path.normpath(path))
            if os.path.isabs(normalized):
                return os.path.normcase(os.path.realpath(normalized))
            return normalized

        requested = identity(filepath)
        matches = [path for path in paths if identity(path) == requested]
        if len(matches) > 1:
            raise GitMetadataConflict(
                f"Multiple metadata paths refer to {filepath!r}: {sorted(matches)!r}"
            )
        return matches[0] if matches else None

    @classmethod
    def connect(
        cls,
        remote_url,
        working_tree,
        author_name,
        author_email,
        branch="main",
        metadata_path="metadata.json",
        max_retries=8,
    ):
        remote_url = str(remote_url).strip()
        working_tree = Path(working_tree).resolve()
        if not working_tree.exists():
            return cls.clone(
                remote_url,
                working_tree,
                author_name,
                author_email,
                branch=branch,
                metadata_path=metadata_path,
                max_retries=max_retries,
            )

        repository = cls(
            working_tree,
            author_name,
            author_email,
            branch=branch,
            metadata_path=metadata_path,
            max_retries=max_retries,
        )
        configured_remote = repository._run_git(
            "remote",
            "get-url",
            "origin",
        ).stdout.strip()
        configured_path = Path(configured_remote)
        requested_path = Path(remote_url)
        if configured_path.exists() and requested_path.exists():
            same_remote = configured_path.resolve() == requested_path.resolve()
        else:
            same_remote = configured_remote.rstrip("/") == remote_url.rstrip("/")
        if not same_remote:
            raise GitMetadataError(
                "Existing metadata clone points to a different remote; "
                "refusing to use it"
            )
        repository.read()
        return repository

    @classmethod
    def clone(
        cls,
        remote_url,
        working_tree,
        author_name,
        author_email,
        branch="main",
        metadata_path="metadata.json",
        max_retries=8,
    ):
        remote_url = str(remote_url).strip()
        if not remote_url:
            raise ValueError("Git remote URL must not be empty")
        working_tree = Path(working_tree).resolve()
        if not Path(remote_url).exists():
            parsed_url = urlsplit(remote_url)
            if parsed_url.scheme.lower() != "https":
                raise ValueError("Git metadata remotes must use HTTPS")
            if (
                not parsed_url.hostname
                or parsed_url.username is not None
                or parsed_url.password is not None
                or parsed_url.query
                or parsed_url.fragment
            ):
                raise ValueError(
                    "Git remote URLs must not contain credentials or query data"
                )

        if working_tree.exists():
            raise FileExistsError(
                f"Git metadata working tree already exists: {working_tree}"
            )
        working_tree.parent.mkdir(parents=True, exist_ok=True)

        with tempfile.TemporaryDirectory(
            prefix=".fossa-clone-",
            dir=working_tree.parent,
        ) as temporary_directory:
            clone_path = Path(temporary_directory) / "repository"
            environment = os.environ.copy()
            environment["GIT_TERMINAL_PROMPT"] = "0"
            result = subprocess.run(
                [
                    "git",
                    "clone",
                    "--quiet",
                    "--single-branch",
                    "--branch",
                    str(branch),
                    remote_url,
                    str(clone_path),
                ],
                cwd=temporary_directory,
                env=environment,
                text=True,
                capture_output=True,
                check=False,
            )
            if result.returncode:
                detail = result.stderr.strip() or result.stdout.strip()
                raise GitMetadataError(f"Git clone failed: {detail}")

            temporary_repository = cls(
                clone_path,
                author_name,
                author_email,
                branch=branch,
                metadata_path=metadata_path,
                max_retries=max_retries,
            )
            temporary_repository.read()
            os.replace(clone_path, working_tree)

        return cls(
            working_tree,
            author_name,
            author_email,
            branch=branch,
            metadata_path=metadata_path,
            max_retries=max_retries,
        )

    def __init__(
        self,
        working_tree,
        author_name,
        author_email,
        branch="main",
        metadata_path="metadata.json",
        max_retries=8,
    ):
        self.working_tree = Path(working_tree).resolve()
        self.author_name = str(author_name)
        self.author_email = str(author_email)
        self.branch = str(branch)
        metadata_path = str(metadata_path)
        metadata_relative_path = PurePosixPath(metadata_path)
        if (
            not metadata_path
            or "\\" in metadata_path
            or metadata_relative_path.is_absolute()
            or not metadata_relative_path.parts
            or any(part in {"", ".", ".."} for part in metadata_relative_path.parts)
            or metadata_relative_path.parts[0] == ".git"
        ):
            raise ValueError("Metadata path must be a safe repository-relative path")
        if (
            not isinstance(max_retries, int)
            or isinstance(max_retries, bool)
            or max_retries < 1
        ):
            raise ValueError("Maximum retries must be a positive integer")
        self.metadata_path = metadata_relative_path.as_posix()
        self.max_retries = max_retries
        self._operation_lock = RLock()
        self._validate_working_tree()

    def _run_git(self, *arguments, check=True):
        environment = os.environ.copy()
        environment["GIT_TERMINAL_PROMPT"] = "0"
        result = subprocess.run(
            ["git", *arguments],
            cwd=self.working_tree,
            env=environment,
            text=True,
            capture_output=True,
            check=False,
        )
        if check and result.returncode:
            detail = result.stderr.strip() or result.stdout.strip()
            raise GitMetadataError(f"Git command failed ({arguments[0]}): {detail}")
        return result

    def _validate_working_tree(self):
        result = self._run_git("rev-parse", "--show-toplevel")
        root = Path(result.stdout.strip()).resolve()
        if root != self.working_tree:
            raise ValueError(
                f"Git working tree must be its own root: {self.working_tree}"
            )
        current_branch = self._run_git(
            "branch",
            "--show-current",
        ).stdout.strip()
        if current_branch != self.branch:
            raise ValueError(
                f"Expected branch {self.branch!r}, found {current_branch!r}"
            )
        remotes = self._run_git("remote").stdout.splitlines()
        if "origin" not in remotes:
            raise ValueError("Git metadata repository requires an origin remote")

    def _fetch(self):
        self._run_git("fetch", "--quiet", "origin")
        remote_ref = f"refs/remotes/origin/{self.branch}"
        return self._run_git("rev-parse", remote_ref).stdout.strip()

    def _read_state(self, remote_head):
        matching_paths = self._run_git(
            "ls-tree",
            "-r",
            "--name-only",
            remote_head,
            "--",
            self.metadata_path,
        ).stdout.splitlines()
        if self.metadata_path not in matching_paths:
            return {
                "schema_version": self.SCHEMA_VERSION,
                "artists": {},
                "files": {},
                "projects": {},
            }

        contents = self._run_git(
            "show",
            f"{remote_head}:{self.metadata_path}",
        ).stdout
        try:
            state = json.loads(contents)
        except json.JSONDecodeError as error:
            raise GitMetadataError(f"Metadata file is invalid JSON: {error}") from error
        if not isinstance(state, dict):
            raise GitMetadataError("Metadata state must be a JSON object")
        version = state.get("schema_version", self.SCHEMA_VERSION)
        if (
            not isinstance(version, int)
            or isinstance(version, bool)
            or version != self.SCHEMA_VERSION
        ):
            raise GitMetadataError(f"Unsupported metadata schema version: {version!r}")
        if "checklists" in state:
            try:
                state["checklists"] = self._validate_checklist_definitions(
                    state["checklists"]
                )
            except ValueError as error:
                raise GitMetadataError(
                    f"Checklist definitions are invalid: {error}"
                ) from error
        return self._normalize_legacy_ssot_promotion_fields(state)

    @classmethod
    def _normalize_legacy_ssot_promotion_fields(cls, state):
        files = state.get("files", {})
        if not isinstance(files, dict):
            return state
        for metadata in files.values():
            if not isinstance(metadata, dict):
                continue
            for current_name, legacy_name in cls.LEGACY_SSOT_PROMOTION_FIELDS.items():
                if current_name not in metadata and legacy_name in metadata:
                    metadata[current_name] = metadata[legacy_name]
                metadata.pop(legacy_name, None)
        return state

    def read(self):
        with self._operation_lock:
            remote_head = self._fetch()
            return self._read_state(remote_head)

    def read_local(self):
        with self._operation_lock:
            local_head = self._run_git("rev-parse", "HEAD").stdout.strip()
            return self._read_state(local_head)

    def _ensure_clean_working_tree(self):
        status = self._run_git(
            "status",
            "--porcelain",
            "--untracked-files=all",
        ).stdout.strip()
        if status:
            raise GitMetadataError(
                "Git metadata working tree has local changes; refusing to reset it"
            )

    def _find_operation_result(self, remote_head, operation_id):
        operation_marker = f"{self.OPERATION_ID_TRAILER} {operation_id}"
        matching_commits = self._run_git(
            "log",
            remote_head,
            "--format=%H",
            "--fixed-strings",
            f"--grep={operation_marker}",
        ).stdout.splitlines()
        for commit in matching_commits:
            message = self._run_git(
                "show",
                "-s",
                "--format=%B",
                commit,
            ).stdout
            lines = message.splitlines()
            if operation_marker not in lines:
                continue
            result_lines = [
                line[len(self.OPERATION_RESULT_TRAILER) :].strip()
                for line in lines
                if line.startswith(self.OPERATION_RESULT_TRAILER)
            ]
            if len(result_lines) != 1:
                raise GitMetadataError(
                    f"Git operation {operation_id!r} has an invalid result receipt"
                )
            try:
                return True, json.loads(result_lines[0])
            except json.JSONDecodeError as error:
                raise GitMetadataError(
                    f"Git operation {operation_id!r} has an invalid result receipt"
                ) from error
        return False, None

    def _push(self):
        return self._run_git(
            "push",
            "--quiet",
            "origin",
            f"HEAD:refs/heads/{self.branch}",
            check=False,
        )

    def transact(self, operation_id, mutation):
        operation_id = str(operation_id).strip()
        if not operation_id or any(
            ord(character) < 32 or ord(character) == 127 for character in operation_id
        ):
            raise ValueError("Operation ID must be a non-empty single line")
        if not callable(mutation):
            raise TypeError("Mutation must be callable")

        with self._operation_lock:
            return self._transact_locked(operation_id, mutation)

    def _transact_locked(self, operation_id, mutation):
        for _attempt in range(self.max_retries):
            base_head = self._fetch()
            self._ensure_clean_working_tree()
            already_applied, previous_result = self._find_operation_result(
                base_head,
                operation_id,
            )
            if already_applied:
                return previous_result
            self._run_git("reset", "--hard", base_head)
            state = self._read_state(base_head)
            state.setdefault("schema_version", self.SCHEMA_VERSION)

            try:
                json_result = json.dumps(
                    mutation(state),
                    sort_keys=True,
                    separators=(",", ":"),
                    allow_nan=False,
                )
                serialized_state = json.dumps(
                    state,
                    sort_keys=True,
                    indent=2,
                    allow_nan=False,
                )
            except (TypeError, ValueError) as error:
                raise GitMetadataError(
                    f"Metadata mutation produced invalid JSON: {error}"
                ) from error

            destination_path = self.working_tree.joinpath(
                *PurePosixPath(self.metadata_path).parts
            )
            destination_path.parent.mkdir(parents=True, exist_ok=True)
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{destination_path.name}.",
                suffix=".tmp",
                dir=destination_path.parent,
            )
            temporary_path = Path(temporary_name)
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8") as file:
                    file.write(serialized_state)
                    file.write("\n")
                    file.flush()
                    os.fsync(file.fileno())
                os.replace(temporary_path, destination_path)
            finally:
                temporary_path.unlink(missing_ok=True)

            self._run_git("add", "--", self.metadata_path)
            self._run_git(
                "-c",
                f"user.name={self.author_name}",
                "-c",
                f"user.email={self.author_email}",
                "commit",
                "--allow-empty",
                "--quiet",
                "-m",
                "Fossa metadata transaction",
                "-m",
                (
                    f"{self.OPERATION_ID_TRAILER} {operation_id}\n"
                    f"{self.OPERATION_RESULT_TRAILER} {json_result}"
                ),
            )
            push_result = self._push()
            if push_result.returncode == 0:
                return json.loads(json_result)

            try:
                current_remote_head = self._fetch()
            except GitMetadataError as error:
                raise GitMetadataError(
                    "Could not synchronize metadata to the Git remote: "
                    f"{push_result.stderr.strip() or error}"
                ) from error
            already_applied, previous_result = self._find_operation_result(
                current_remote_head,
                operation_id,
            )
            if already_applied:
                return previous_result
            if current_remote_head == base_head:
                detail = push_result.stderr.strip() or push_result.stdout.strip()
                raise GitMetadataError(
                    f"Git push failed without a remote update: {detail}"
                )

        raise GitMetadataConflict(
            f"Metadata changed during all {self.max_retries} retry attempts"
        )

    def transact_publish_fossa_version(
        self,
        operation_id,
        artist,
        version,
    ):
        artist = str(artist).strip()
        if not artist:
            raise ValueError("Artist must not be empty")
        if not isinstance(version, int) or isinstance(version, bool) or version <= 0:
            raise ValueError("Fossa version must be a positive integer")

        def publish(state):
            artists = state.setdefault("artists", {})
            if not isinstance(artists, dict):
                raise GitMetadataError("Artists state must be a JSON object")
            artist_state = artists.setdefault(artist, {})
            if not isinstance(artist_state, dict):
                raise GitMetadataError(
                    f"Artist state for {artist!r} must be a JSON object"
                )
            artist_state["fossa_version"] = version
            return True

        return self.transact(operation_id, publish)

    def transact_checkout(
        self,
        operation_id,
        artist,
        filepath,
        *,
        initial_metadata=None,
    ):
        artist = str(artist).strip()
        filepath = str(filepath).strip()
        if not artist or not filepath:
            raise ValueError("Artist and filepath must not be empty")
        if initial_metadata is None:
            initial_metadata = {}
        if not isinstance(initial_metadata, dict):
            raise ValueError("Initial file metadata must be a JSON object")
        initial_metadata = deepcopy(initial_metadata)
        initial_checklist = initial_metadata.get("checklist")
        if initial_checklist is not None and (
            not isinstance(initial_checklist, dict)
            or any(
                not isinstance(name, str) or not isinstance(checked, bool)
                for name, checked in initial_checklist.items()
            )
        ):
            raise ValueError("Initial checklist must map names to booleans")
        opened_at = datetime.now(timezone.utc).isoformat()
        requested_filepath = filepath

        def reserve(state):
            filepath = (
                self.resolve_known_file_path(state, requested_filepath)
                or requested_filepath
            )
            artists = state.setdefault("artists", {})
            if not isinstance(artists, dict):
                raise GitMetadataError("Artists state must be a JSON object")
            files = state.setdefault("files", {})
            if not isinstance(files, dict):
                raise GitMetadataError("Files state must be a JSON object")
            file_metadata = files.get(filepath, {})
            if not isinstance(file_metadata, dict):
                raise GitMetadataError(
                    f"Metadata for {filepath!r} must be a JSON object"
                )
            requested_project = initial_metadata.get("project_id")
            stored_project = file_metadata.get("project_id")
            if (
                requested_project
                and not stored_project
                and file_metadata.get("project_name")
            ):
                stored_project = project_id_for_filepath(
                    filepath, state.get("projects"), file_metadata
                )
            if requested_project and stored_project and requested_project != stored_project:
                raise GitMetadataConflict(
                    "The selected project does not match the file's stored project"
                )
            if str(file_metadata.get("status", "")).casefold() == "ssot":
                raise GitMetadataConflict(
                    "SSOT files cannot be checked out as the main Blender file"
                )
            for other_artist, artist_state in artists.items():
                if (
                    other_artist != artist
                    and isinstance(artist_state, dict)
                    and artist_state.get("current_file") == filepath
                ):
                    raise GitMetadataConflict(
                        f"{filepath!r} is checked out by {other_artist!r}"
                    )

            artist_state = artists.setdefault(artist, {})
            if not isinstance(artist_state, dict):
                raise GitMetadataError(
                    f"Artist state for {artist!r} must be a JSON object"
                )
            current_file = artist_state.get("current_file", "")
            if current_file not in ("", filepath):
                raise GitMetadataConflict(
                    f"{artist!r} already has {current_file!r} checked out"
                )
            if initial_metadata:
                file_metadata = files.setdefault(filepath, {})
                if not isinstance(file_metadata, dict):
                    raise GitMetadataError(
                        f"Metadata for {filepath!r} must be a JSON object"
                    )
                for name, value in initial_metadata.items():
                    if name == "checklist":
                        existing_checklist = file_metadata.get(name, {})
                        if not isinstance(existing_checklist, dict) or any(
                            not isinstance(item_name, str)
                            or not isinstance(checked, bool)
                            for item_name, checked in existing_checklist.items()
                        ):
                            raise GitMetadataError(
                                f"Checklist metadata for {filepath!r} is invalid"
                            )
                        file_metadata[name] = {
                            **value,
                            **existing_checklist,
                        }
                    elif (
                        name not in file_metadata
                        or file_metadata[name] is None
                        or file_metadata[name] == ""
                    ):
                        file_metadata[name] = deepcopy(value)
            if filepath in files:
                self._reconcile_file_metadata(state, filepath, file_metadata)
            artist_state["current_file"] = filepath
            artist_state["blender_open"] = True
            recent_files = artist_state.setdefault("recent_files", [])
            if not isinstance(recent_files, list):
                raise GitMetadataError(
                    f"Recent files for {artist!r} must be a JSON array"
                )
            if filepath in recent_files:
                recent_files.remove(filepath)
            recent_files.append(filepath)
            recent_file_opened_at = artist_state.setdefault(
                "recent_file_opened_at",
                {},
            )
            if not isinstance(recent_file_opened_at, dict):
                raise GitMetadataError(
                    f"Recent file timestamps for {artist!r} must be a JSON object"
                )
            recent_file_opened_at[filepath] = opened_at
            return True

        return self.transact(operation_id, reserve)

    def transact_register_file_metadata(
        self,
        operation_id,
        filepath,
        metadata,
    ):
        filepath = str(filepath).strip()
        if not filepath:
            raise ValueError("Filepath must not be empty")
        if not isinstance(metadata, dict):
            raise ValueError("File metadata must be a JSON object")
        normalized_metadata = deepcopy(metadata)
        if "action" in normalized_metadata and (
            not isinstance(normalized_metadata["action"], str)
            or not normalized_metadata["action"].strip()
        ):
            raise ValueError("File action must be non-empty text")
        if "checklist" in normalized_metadata and (
            not isinstance(normalized_metadata["checklist"], dict)
            or any(
                not isinstance(name, str) or not isinstance(checked, bool)
                for name, checked in normalized_metadata["checklist"].items()
            )
        ):
            raise ValueError("File checklist must map names to booleans")

        requested_filepath = filepath

        def register(state):
            filepath = (
                self.resolve_known_file_path(state, requested_filepath)
                or requested_filepath
            )
            files = state.setdefault("files", {})
            if not isinstance(files, dict):
                raise GitMetadataError("Files state must be a JSON object")
            file_metadata = files.setdefault(filepath, {})
            if not isinstance(file_metadata, dict):
                raise GitMetadataError(
                    f"Metadata for {filepath!r} must be a JSON object"
                )
            for name, value in normalized_metadata.items():
                if name in file_metadata and file_metadata[name] != value:
                    raise GitMetadataConflict(
                        f"File metadata for {filepath!r} changed before registration"
                    )
            file_metadata.update(deepcopy(normalized_metadata))
            self._reconcile_file_metadata(state, filepath, file_metadata)
            return True

        return self.transact(operation_id, register)

    def transact_cleanup_deleted_files(self, operation_id, filepaths):
        if not isinstance(filepaths, list):
            raise ValueError("Deleted file paths must be a list")
        normalized_paths = list(
            dict.fromkeys(
                filepath.strip()
                for filepath in filepaths
                if isinstance(filepath, str) and filepath.strip()
            )
        )

        def cleanup(state):
            files = state.setdefault("files", {})
            artists = state.setdefault("artists", {})
            if not isinstance(files, dict) or not isinstance(artists, dict):
                raise GitMetadataError("Files and artists must be JSON objects")
            removed = 0
            for filepath in normalized_paths:
                if any(
                    isinstance(artist_state, dict)
                    and artist_state.get("current_file") == filepath
                    for artist_state in artists.values()
                ):
                    continue

                changed = filepath in files
                files.pop(filepath, None)
                for artist_state in artists.values():
                    if not isinstance(artist_state, dict):
                        continue
                    recent_files = artist_state.get("recent_files")
                    if isinstance(recent_files, list):
                        filtered = [
                            recent for recent in recent_files if recent != filepath
                        ]
                        changed = changed or len(filtered) != len(recent_files)
                        artist_state["recent_files"] = filtered
                    timestamps = artist_state.get("recent_file_opened_at")
                    if isinstance(timestamps, dict):
                        changed = timestamps.pop(filepath, None) is not None or changed
                removed += int(changed)
            return removed

        return self.transact(operation_id, cleanup)

    def transact_register_missing_incrementals(self, operation_id, entries):
        if not isinstance(entries, list):
            raise ValueError("Incremental registrations must be a list")
        normalized_entries = []
        seen_paths = set()
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError("Each incremental registration must be an object")
            filepath = str(entry.get("filepath", "")).strip()
            metadata = entry.get("metadata")
            if not filepath or not isinstance(metadata, dict):
                raise ValueError("Incremental registration requires path and metadata")
            if filepath in seen_paths:
                raise ValueError(f"Duplicate incremental registration for {filepath!r}")
            seen_paths.add(filepath)
            normalized_metadata = deepcopy(metadata)
            if "checklist" in normalized_metadata and (
                not isinstance(normalized_metadata["checklist"], dict)
                or any(
                    not isinstance(name, str) or not isinstance(checked, bool)
                    for name, checked in normalized_metadata["checklist"].items()
                )
            ):
                raise ValueError("Incremental checklist must map names to booleans")
            normalized_entries.append((filepath, normalized_metadata))

        def register(state):
            files = state.setdefault("files", {})
            artists = state.setdefault("artists", {})
            if not isinstance(files, dict) or not isinstance(artists, dict):
                raise GitMetadataError("Files and artists must be JSON objects")
            added = 0
            for filepath, metadata in normalized_entries:
                filepath = self.resolve_known_file_path(state, filepath) or filepath
                if filepath in files:
                    existing = files[filepath]
                    if not isinstance(existing, dict):
                        raise GitMetadataError(
                            f"Metadata for {filepath!r} must be a JSON object"
                        )
                    continue
                owner = next(
                    (
                        artist
                        for artist, artist_state in artists.items()
                        if isinstance(artist_state, dict)
                        and artist_state.get("current_file") == filepath
                    ),
                    None,
                )
                if owner is not None:
                    raise GitMetadataConflict(
                        f"{filepath!r} is checked out by {owner!r}"
                    )
                files[filepath] = deepcopy(metadata)
                self._reconcile_file_metadata(state, filepath, files[filepath])
                added += 1
            return added

        return self.transact(operation_id, register)

    @staticmethod
    def _file_metadata_updates(checklist, notes, increment):
        updates = {}
        if checklist is not None:
            if not isinstance(checklist, dict) or any(
                not isinstance(name, str) or not isinstance(checked, bool)
                for name, checked in checklist.items()
            ):
                raise ValueError("Checklist metadata must map names to booleans")
            updates["checklist"] = deepcopy(checklist)
        if notes is not None:
            if not isinstance(notes, str):
                raise ValueError("File notes must be text")
            updates["notes"] = notes
        if increment is not None:
            if not isinstance(increment, dict):
                raise ValueError("Increment metadata must be a JSON object")
            updates["increment"] = deepcopy(increment)
        if not updates:
            raise ValueError("At least one file metadata field must be provided")
        return updates

    @staticmethod
    def _reconcile_file_metadata(state, filepath, metadata):
        checklist = reconcile_file_checklist(
            filepath,
            metadata,
            state.get("checklists"),
            state.get("projects"),
        )
        if checklist is not None:
            metadata["checklist"] = checklist
            project_id = project_id_for_filepath(
                filepath, state.get("projects"), metadata
            )
            if project_id is not None:
                metadata["project_id"] = project_id
        return checklist

    @classmethod
    def _apply_file_metadata_updates(cls, state, filepath, metadata, updates):
        updates = deepcopy(updates)
        if "checklist" in updates:
            previous = metadata.get("checklist", {})
            if not isinstance(previous, dict):
                raise GitMetadataError(f"Checklist metadata for {filepath!r} is invalid")
            updates["checklist"] = {**previous, **updates["checklist"]}
        metadata.update(updates)
        cls._reconcile_file_metadata(state, filepath, metadata)

    def transact_update_file_metadata(
        self,
        operation_id,
        artist,
        filepath,
        *,
        checklist=None,
        notes=None,
        increment=None,
    ):
        artist = str(artist).strip()
        filepath = str(filepath).strip()
        if not artist or not filepath:
            raise ValueError("Artist and filepath must not be empty")
        updates = self._file_metadata_updates(checklist, notes, increment)
        requested_filepath = filepath

        def update(state):
            filepath = (
                self.resolve_known_file_path(state, requested_filepath)
                or requested_filepath
            )
            artists = state.setdefault("artists", {})
            if not isinstance(artists, dict):
                raise GitMetadataError("Artists state must be a JSON object")
            artist_state = artists.get(artist)
            if (
                not isinstance(artist_state, dict)
                or artist_state.get("current_file") != filepath
            ):
                raise GitMetadataConflict(
                    f"{artist!r} does not have {filepath!r} checked out"
                )

            files = state.setdefault("files", {})
            if not isinstance(files, dict):
                raise GitMetadataError("Files state must be a JSON object")
            file_metadata = files.setdefault(filepath, {})
            if not isinstance(file_metadata, dict):
                raise GitMetadataError(
                    f"Metadata for {filepath!r} must be a JSON object"
                )
            self._apply_file_metadata_updates(state, filepath, file_metadata, updates)
            return True

        return self.transact(operation_id, update)

    def transact_checkin(
        self,
        operation_id,
        artist,
        filepath,
        *,
        checklist=None,
        notes=None,
        increment=None,
    ):
        artist = str(artist).strip()
        filepath = str(filepath).strip()
        if not artist or not filepath:
            raise ValueError("Artist and filepath must not be empty")
        updates = (
            self._file_metadata_updates(checklist, notes, increment)
            if any(value is not None for value in (checklist, notes, increment))
            else {}
        )
        requested_filepath = filepath

        def checkin(state):
            filepath = (
                self.resolve_known_file_path(state, requested_filepath)
                or requested_filepath
            )
            artists = state.setdefault("artists", {})
            if not isinstance(artists, dict):
                raise GitMetadataError("Artists state must be a JSON object")
            artist_state = artists.get(artist)
            if (
                not isinstance(artist_state, dict)
                or artist_state.get("current_file") != filepath
            ):
                raise GitMetadataConflict(
                    f"{artist!r} does not have {filepath!r} checked out"
                )

            files = state.setdefault("files", {})
            if not isinstance(files, dict):
                raise GitMetadataError("Files state must be a JSON object")
            file_metadata = files.setdefault(filepath, {})
            if not isinstance(file_metadata, dict):
                raise GitMetadataError(
                    f"Metadata for {filepath!r} must be a JSON object"
                )
            self._apply_file_metadata_updates(state, filepath, file_metadata, updates)
            file_metadata["last_checked_in_by"] = artist
            artist_state["current_file"] = ""
            artist_state["blender_open"] = False
            return True

        return self.transact(operation_id, checkin)

    def transact_release_increment_checkout(
        self,
        operation_id,
        artist,
        source_filepath,
        target_filepath,
        *,
        checklist=None,
        notes=None,
    ):
        artist = str(artist).strip()
        source_filepath = str(source_filepath).strip()
        target_filepath = str(target_filepath).strip()
        if not artist or not source_filepath or not target_filepath:
            raise ValueError("Artist and both filepaths must not be empty")
        if source_filepath == target_filepath:
            raise ValueError("Increment source and target must differ")
        updates = (
            self._file_metadata_updates(checklist, notes, None)
            if checklist is not None or notes is not None
            else {}
        )
        requested_source = source_filepath
        requested_target = target_filepath

        def release(state):
            source_filepath = (
                self.resolve_known_file_path(state, requested_source)
                or requested_source
            )
            target_filepath = (
                self.resolve_known_file_path(state, requested_target)
                or requested_target
            )
            artists = state.setdefault("artists", {})
            if not isinstance(artists, dict):
                raise GitMetadataError("Artists state must be a JSON object")
            artist_state = artists.get(artist)
            if not isinstance(artist_state, dict):
                raise GitMetadataConflict(f"{artist!r} has no active checkout")
            filepath = artist_state.get("current_file")
            if filepath not in {source_filepath, target_filepath}:
                raise GitMetadataConflict(
                    f"{artist!r} does not have either increment endpoint checked out"
                )

            files = state.setdefault("files", {})
            if not isinstance(files, dict):
                raise GitMetadataError("Files state must be a JSON object")
            file_metadata = files.setdefault(filepath, {})
            if not isinstance(file_metadata, dict):
                raise GitMetadataError(
                    f"Metadata for {filepath!r} must be a JSON object"
                )
            self._apply_file_metadata_updates(state, filepath, file_metadata, updates)
            file_metadata["last_checked_in_by"] = artist
            artist_state["current_file"] = ""
            artist_state["blender_open"] = False
            return True

        return self.transact(operation_id, release)

    def transact_release_checkout(
        self,
        operation_id,
        owner,
        filepath,
        released_by,
        reason,
    ):
        owner = str(owner).strip()
        filepath = str(filepath).strip()
        released_by = str(released_by).strip()
        if not owner or not filepath or not released_by:
            raise ValueError(
                "Checkout owner, filepath, and releasing artist must not be empty"
            )
        if not isinstance(reason, str) or reason not in {
            "crashed_blender",
            "failed_open",
        }:
            raise ValueError(f"Unsupported checkout release reason {reason!r}")
        released_at = datetime.now(timezone.utc).isoformat()
        requested_filepath = filepath

        def release(state):
            filepath = (
                self.resolve_known_file_path(state, requested_filepath)
                or requested_filepath
            )
            artists = state.setdefault("artists", {})
            if not isinstance(artists, dict):
                raise GitMetadataError("Artists state must be a JSON object")
            artist_state = artists.get(owner)
            if (
                not isinstance(artist_state, dict)
                or artist_state.get("current_file") != filepath
            ):
                raise GitMetadataConflict(
                    f"{owner!r} no longer has {filepath!r} checked out"
                )
            releases = state.setdefault("checkout_releases", [])
            if not isinstance(releases, list):
                raise GitMetadataError("Checkout release history must be a JSON array")
            releases.append(
                {
                    "owner": owner,
                    "filepath": filepath,
                    "released_by": released_by,
                    "released_at": released_at,
                    "reason": reason,
                }
            )
            artist_state["current_file"] = ""
            artist_state["blender_open"] = False
            return True

        return self.transact(operation_id, release)

    def transact_release_crashed_checkout(
        self,
        operation_id,
        owner,
        filepath,
        released_by,
    ):
        return self.transact_release_checkout(
            operation_id,
            owner,
            filepath,
            released_by,
            "crashed_blender",
        )

    def transact_increment(
        self,
        operation_id,
        artist,
        source_filepath,
        target_filepath,
        *,
        checklist=None,
        notes=None,
    ):
        artist = str(artist).strip()
        source_filepath = str(source_filepath).strip()
        target_filepath = str(target_filepath).strip()
        if not artist or not source_filepath or not target_filepath:
            raise ValueError("Artist and both filepaths must not be empty")
        if source_filepath == target_filepath:
            raise ValueError("Increment target must differ from the source file")
        opened_at = datetime.now(timezone.utc).isoformat()
        updates = self._file_metadata_updates(
            checklist,
            notes,
            {"from": source_filepath, "to": target_filepath},
        )
        requested_source = source_filepath
        requested_target = target_filepath

        def increment(state):
            source_filepath = (
                self.resolve_known_file_path(state, requested_source) or requested_source
            )
            known_target = self.resolve_known_file_path(state, requested_target)
            target_filepath = known_target or requested_target
            if (
                known_target is None
                and os.path.realpath(os.path.dirname(requested_source))
                == os.path.realpath(os.path.dirname(requested_target))
            ):
                target_filepath = os.path.join(
                    os.path.dirname(source_filepath), os.path.basename(requested_target)
                )
            if source_filepath == target_filepath:
                raise GitMetadataConflict(
                    "Increment target must differ from the source file"
                )
            resolved_updates = {
                **updates,
                "increment": {"from": source_filepath, "to": target_filepath},
            }
            artists = state.setdefault("artists", {})
            if not isinstance(artists, dict):
                raise GitMetadataError("Artists state must be a JSON object")
            artist_state = artists.get(artist)
            if (
                not isinstance(artist_state, dict)
                or artist_state.get("current_file") != source_filepath
            ):
                raise GitMetadataConflict(
                    f"{artist!r} does not have {source_filepath!r} checked out"
                )
            for other_artist, other_state in artists.items():
                if (
                    other_artist != artist
                    and isinstance(other_state, dict)
                    and other_state.get("current_file") == target_filepath
                ):
                    raise GitMetadataConflict(
                        f"{target_filepath!r} is checked out by {other_artist!r}"
                    )

            files = state.setdefault("files", {})
            if not isinstance(files, dict):
                raise GitMetadataError("Files state must be a JSON object")
            if target_filepath in files:
                raise GitMetadataConflict(
                    f"Increment target {target_filepath!r} already has metadata"
                )
            source_metadata = files.get(source_filepath, {})
            if not isinstance(source_metadata, dict):
                raise GitMetadataError(
                    f"Metadata for {source_filepath!r} must be a JSON object"
                )
            files[target_filepath] = deepcopy(source_metadata)
            self._apply_file_metadata_updates(
                state, target_filepath, files[target_filepath], resolved_updates
            )
            artist_state["current_file"] = target_filepath
            artist_state["blender_open"] = True
            recent_files = artist_state.setdefault("recent_files", [])
            if not isinstance(recent_files, list):
                raise GitMetadataError(
                    f"Recent files for {artist!r} must be a JSON array"
                )
            if target_filepath in recent_files:
                recent_files.remove(target_filepath)
            recent_files.append(target_filepath)
            recent_file_opened_at = artist_state.setdefault(
                "recent_file_opened_at",
                {},
            )
            if not isinstance(recent_file_opened_at, dict):
                raise GitMetadataError(
                    f"Recent file timestamps for {artist!r} must be a JSON object"
                )
            recent_file_opened_at[target_filepath] = opened_at
            return True

        return self.transact(operation_id, increment)

    @staticmethod
    def _ssot_target_filepath(filepath):
        source = Path(filepath)
        name = re.sub(r"_wip_", "_ssot_", source.name, flags=re.IGNORECASE)
        if name == source.name:
            stem = source.stem
            if stem.casefold().endswith("_wip"):
                stem = stem[:-4] + "_ssot"
            else:
                stem = re.sub(r"wip", "ssot", stem, flags=re.IGNORECASE)
            name = stem + source.suffix
        if name == source.name:
            raise ValueError("Could not derive an SSOT Blender filename")
        return str(source.with_name(name))

    def transact_request_ssot_promotion(self, operation_id, artist, filepath):
        artist = str(artist).strip()
        filepath = str(filepath).strip()
        if not artist or not filepath:
            raise ValueError("Artist and filepath must not be empty")
        requested_at = datetime.now(timezone.utc).isoformat()

        def request(state):
            artists = state.setdefault("artists", {})
            files = state.setdefault("files", {})
            if not isinstance(artists, dict) or not isinstance(files, dict):
                raise GitMetadataError(
                    "Artists and files metadata must be JSON objects"
                )
            if any(
                isinstance(artist_state, dict)
                and artist_state.get("current_file") == filepath
                for artist_state in artists.values()
            ):
                raise GitMetadataConflict(
                    "Check in this Blender file before requesting SSOT approval"
                )
            file_metadata = files.get(filepath)
            if not isinstance(file_metadata, dict):
                raise GitMetadataConflict("Unknown Blender file")
            self._reconcile_file_metadata(state, filepath, file_metadata)
            checklist = file_metadata.get("checklist", {})
            if not isinstance(checklist, dict) or not checklist:
                raise GitMetadataConflict("This Blender file has no SSOT checklist")
            if any(value is not True for value in checklist.values()):
                raise GitMetadataConflict("The SSOT checklist must be complete")
            if str(file_metadata.get("status", "wip")).casefold() == "ssot":
                raise GitMetadataConflict("This Blender file is already SSOT")
            if file_metadata.get("ssot_promotion_ready"):
                raise GitMetadataConflict(
                    "This Blender file has already been promoted to SSOT"
                )
            if file_metadata.get("ssot_promotion_requested") or file_metadata.get(
                "ssot_promotion_pending"
            ):
                raise GitMetadataConflict(
                    "An SSOT promotion is already pending for this file"
                )
            history = file_metadata.setdefault("ssot_promotion_history", [])
            if not isinstance(history, list):
                raise GitMetadataError("SSOT promotion history must be a JSON array")
            approval_log = file_metadata.setdefault(
                "ssot_promotion_approval_log",
                [],
            )
            rejection_log = file_metadata.setdefault(
                "ssot_promotion_rejection_log",
                [],
            )
            if not isinstance(approval_log, list) or not isinstance(
                rejection_log,
                list,
            ):
                raise GitMetadataError(
                    "SSOT promotion approval and rejection logs must be JSON arrays"
                )
            file_metadata["ssot_promotion_requested"] = True
            file_metadata["ssot_promotion_request_id"] = operation_id
            file_metadata["ssot_promotion_requested_by"] = artist
            file_metadata["ssot_promotion_requested_at"] = requested_at
            file_metadata["ssot_promotion_approval_names"] = []
            file_metadata["ssot_promotion_rejection_names"] = []
            file_metadata["ssot_promotion_approvals"] = 0
            file_metadata["ssot_promotion_ready"] = False
            history.append(
                {
                    "request_id": operation_id,
                    "requester": artist,
                    "requested_at": requested_at,
                    "status": "pending",
                    "approvals": [],
                    "rejections": [],
                }
            )
            return True

        return self.transact(operation_id, request)

    def transact_withdraw_ssot_promotion(self, operation_id, artist, filepath):
        artist = str(artist).strip()
        filepath = str(filepath).strip()
        if not artist or not filepath:
            raise ValueError("Artist and filepath must not be empty")
        withdrawn_at = datetime.now(timezone.utc).isoformat()

        def withdraw(state):
            files = state.setdefault("files", {})
            if not isinstance(files, dict):
                raise GitMetadataError("Files metadata must be a JSON object")
            file_metadata = files.get(filepath)
            if not isinstance(file_metadata, dict):
                raise GitMetadataConflict("Unknown Blender file")
            promotion = file_metadata.get("ssot_promotion_pending")
            if (
                not file_metadata.get("ssot_promotion_requested")
                and not isinstance(promotion, dict)
                and not file_metadata.get("ssot_promotion_ready")
            ):
                raise GitMetadataConflict("No pending SSOT promotion can be withdrawn")
            if file_metadata.get("ssot_promotion_requested_by") != artist:
                raise GitMetadataConflict(
                    "Only the requester can withdraw this SSOT promotion"
                )
            target_filepath = (
                promotion.get("target_filepath")
                if isinstance(promotion, dict)
                else None
            )
            if not isinstance(target_filepath, str):
                try:
                    target_filepath = self._ssot_target_filepath(filepath)
                except ValueError:
                    target_filepath = None
            target_metadata = files.get(target_filepath)
            if (
                isinstance(target_metadata, dict)
                and str(target_metadata.get("status", "")).casefold() == "ssot"
            ):
                raise GitMetadataConflict(
                    "The SSOT copy already exists and cannot be withdrawn"
                )
            history = file_metadata.get("ssot_promotion_history")
            if not isinstance(history, list):
                raise GitMetadataError("SSOT promotion history must be a JSON array")
            request_id = file_metadata.get("ssot_promotion_request_id")
            request_record = next(
                (
                    item
                    for item in history
                    if isinstance(item, dict) and item.get("request_id") == request_id
                ),
                None,
            )
            if request_record is None:
                raise GitMetadataError("SSOT promotion request history is missing")
            request_record["status"] = "withdrawn"
            request_record["withdrawn_by"] = artist
            request_record["withdrawn_at"] = withdrawn_at
            file_metadata["ssot_promotion_requested"] = False
            file_metadata["ssot_promotion_approval_names"] = []
            file_metadata["ssot_promotion_rejection_names"] = []
            file_metadata["ssot_promotion_approvals"] = 0
            file_metadata["ssot_promotion_ready"] = False
            file_metadata.pop("ssot_promotion_pending", None)
            return True

        return self.transact(operation_id, withdraw)

    def transact_approve_ssot_promotion(
        self,
        operation_id,
        filepath,
        reviewer,
    ):
        filepath = str(filepath).strip()
        reviewer = str(reviewer).strip()
        if not filepath or not reviewer:
            raise ValueError("Filepath and reviewer must not be empty")
        decided_at = datetime.now(timezone.utc).isoformat()

        def approve(state):
            files = state.setdefault("files", {})
            if not isinstance(files, dict):
                raise GitMetadataError("Files metadata must be a JSON object")
            file_metadata = files.get(filepath)
            if not isinstance(file_metadata, dict):
                raise GitMetadataConflict("Unknown Blender file")
            if not file_metadata.get("ssot_promotion_requested"):
                raise GitMetadataConflict("No SSOT promotion has been requested")
            self._reconcile_file_metadata(state, filepath, file_metadata)
            checklist = file_metadata.get("checklist", {})
            if (
                not isinstance(checklist, dict)
                or not checklist
                or any(value is not True for value in checklist.values())
            ):
                raise GitMetadataConflict("The current SSOT checklist must be complete")
            requester = file_metadata.get("ssot_promotion_requested_by")
            if reviewer == requester:
                raise GitMetadataConflict(
                    "The requester cannot approve their own SSOT promotion"
                )
            approvals = file_metadata.setdefault(
                "ssot_promotion_approval_names",
                [],
            )
            rejections = file_metadata.setdefault(
                "ssot_promotion_rejection_names",
                [],
            )
            if not isinstance(approvals, list) or not isinstance(rejections, list):
                raise GitMetadataError(
                    "SSOT promotion approvals and rejections must be JSON arrays"
                )
            if reviewer in approvals:
                raise GitMetadataConflict(
                    f"{reviewer!r} has already approved this SSOT promotion"
                )
            if reviewer in rejections:
                raise GitMetadataConflict(
                    f"{reviewer!r} has already rejected this SSOT promotion"
                )
            if any(not isinstance(name, str) for name in approvals + rejections):
                raise GitMetadataError("SSOT promotion reviewer names must be text")
            approvals.append(reviewer)
            approval_log = file_metadata.setdefault(
                "ssot_promotion_approval_log",
                [],
            )
            if not isinstance(approval_log, list):
                raise GitMetadataError(
                    "SSOT promotion approval log must be a JSON array"
                )
            approval_log.append(
                {
                    "reviewer": reviewer,
                    "decision": "approved",
                    "timestamp": decided_at,
                }
            )
            file_metadata["ssot_promotion_approvals"] = len(approvals)
            history = file_metadata.get("ssot_promotion_history")
            request_id = file_metadata.get("ssot_promotion_request_id")
            if not isinstance(history, list):
                raise GitMetadataError("SSOT promotion history must be a JSON array")
            request_record = next(
                (
                    item
                    for item in history
                    if isinstance(item, dict) and item.get("request_id") == request_id
                ),
                None,
            )
            if request_record is None:
                raise GitMetadataError("SSOT promotion request history is missing")
            request_record["approvals"] = list(approvals)
            promotion = None
            if len(approvals) >= 2:
                target_filepath = self._ssot_target_filepath(filepath)
                existing_target = self.resolve_known_file_path(state, target_filepath)
                if existing_target in files:
                    raise GitMetadataConflict(
                        f"SSOT target {target_filepath!r} already has metadata"
                    )
                promotion = {
                    "promotion_id": operation_id,
                    "source_filepath": filepath,
                    "target_filepath": target_filepath,
                    "approved_by": reviewer,
                    "approved_at": decided_at,
                }
                file_metadata["ssot_promotion_pending"] = promotion
                file_metadata["ssot_promotion_requested"] = False
                request_record["status"] = "approved"
                request_record["target_filepath"] = target_filepath
                request_record["approved_by"] = reviewer
                request_record["approved_at"] = decided_at
            return {
                "approval_count": len(approvals),
                "promotion": deepcopy(promotion),
            }

        return self.transact(operation_id, approve)

    def transact_reject_ssot_promotion(
        self,
        operation_id,
        filepath,
        reviewer,
    ):
        filepath = str(filepath).strip()
        reviewer = str(reviewer).strip()
        if not filepath or not reviewer:
            raise ValueError("Filepath and reviewer must not be empty")
        decided_at = datetime.now(timezone.utc).isoformat()

        def reject(state):
            files = state.setdefault("files", {})
            if not isinstance(files, dict):
                raise GitMetadataError("Files metadata must be a JSON object")
            file_metadata = files.get(filepath)
            if not isinstance(file_metadata, dict):
                raise GitMetadataConflict("Unknown Blender file")
            if not file_metadata.get("ssot_promotion_requested"):
                raise GitMetadataConflict("No SSOT promotion has been requested")
            if reviewer == file_metadata.get("ssot_promotion_requested_by"):
                raise GitMetadataConflict(
                    "The requester cannot reject their own SSOT promotion"
                )
            approvals = file_metadata.setdefault(
                "ssot_promotion_approval_names",
                [],
            )
            rejections = file_metadata.setdefault(
                "ssot_promotion_rejection_names",
                [],
            )
            if not isinstance(approvals, list) or not isinstance(rejections, list):
                raise GitMetadataError(
                    "SSOT promotion approvals and rejections must be JSON arrays"
                )
            if reviewer in approvals:
                raise GitMetadataConflict(
                    f"{reviewer!r} has already approved this SSOT transition"
                )
            if reviewer in rejections:
                raise GitMetadataConflict(
                    f"{reviewer!r} has already rejected this SSOT transition"
                )
            rejections.append(reviewer)
            rejection_log = file_metadata.setdefault(
                "ssot_promotion_rejection_log",
                [],
            )
            if not isinstance(rejection_log, list):
                raise GitMetadataError(
                    "SSOT promotion rejection log must be a JSON array"
                )
            rejection_log.append(
                {
                    "reviewer": reviewer,
                    "decision": "rejected",
                    "timestamp": decided_at,
                }
            )
            file_metadata["ssot_promotion_requested"] = False
            history = file_metadata.get("ssot_promotion_history")
            request_id = file_metadata.get("ssot_promotion_request_id")
            if not isinstance(history, list):
                raise GitMetadataError("SSOT promotion history must be a JSON array")
            request_record = next(
                (
                    item
                    for item in history
                    if isinstance(item, dict) and item.get("request_id") == request_id
                ),
                None,
            )
            if request_record is None:
                raise GitMetadataError("SSOT promotion request history is missing")
            request_record["status"] = "rejected"
            request_record["rejections"] = list(rejections)
            request_record["rejected_at"] = decided_at
            return True

        return self.transact(operation_id, reject)

    def transact_approve_ssot_unlock(self, operation_id, filepath, reviewer):
        filepath = str(filepath).strip()
        reviewer = str(reviewer).strip()
        if not filepath or not reviewer:
            raise ValueError("Filepath and reviewer must not be empty")
        decided_at = datetime.now(timezone.utc).isoformat()
        unlock_id = uuid4().hex

        def approve(state):
            files = state.setdefault("files", {})
            if not isinstance(files, dict):
                raise GitMetadataError("Files metadata must be a JSON object")
            ssot_metadata = files.get(filepath)
            if (
                not isinstance(ssot_metadata, dict)
                or str(ssot_metadata.get("status", "")).casefold() != "ssot"
            ):
                raise GitMetadataConflict("Selected Blender file is not SSOT")

            source_filepath = ssot_metadata.get("ssot_source_filepath")
            if not isinstance(source_filepath, str) or source_filepath not in files:
                source_filepath = None
                for candidate_filepath, candidate_metadata in files.items():
                    if (
                        candidate_filepath == filepath
                        or not isinstance(candidate_metadata, dict)
                        or str(candidate_metadata.get("status", "wip")).casefold()
                        == "ssot"
                    ):
                        continue
                    history = candidate_metadata.get("ssot_promotion_history", [])
                    if isinstance(history, list) and any(
                        isinstance(record, dict)
                        and record.get("target_filepath") == filepath
                        for record in history
                    ):
                        if source_filepath is not None:
                            raise GitMetadataConflict(
                                "Multiple WIP files reference this SSOT copy"
                            )
                        source_filepath = candidate_filepath
            if not isinstance(source_filepath, str):
                raise GitMetadataConflict("Could not find the WIP file for this SSOT")

            approvals = ssot_metadata.setdefault("ssot_unlock_approval_names", [])
            if not isinstance(approvals, list) or any(
                not isinstance(name, str) for name in approvals
            ):
                raise GitMetadataError("SSOT unlock approvals must be a JSON array")
            if len(set(approvals)) != len(approvals):
                raise GitMetadataError("SSOT unlock approvals must be distinct")
            if len(approvals) >= 2:
                ssot_metadata["ssot_unlock_ready"] = True
                ssot_metadata.setdefault("ssot_unlock_id", unlock_id)
                return {
                    "approval_count": len(approvals),
                    "ready": True,
                    "source_filepath": source_filepath,
                    "unlock_id": ssot_metadata["ssot_unlock_id"],
                }
            if reviewer in approvals:
                raise GitMetadataConflict(
                    f"{reviewer!r} has already approved this SSOT unlock"
                )
            approvals.append(reviewer)
            approval_log = ssot_metadata.setdefault("ssot_unlock_approval_log", [])
            if not isinstance(approval_log, list):
                raise GitMetadataError("SSOT unlock approval log must be a JSON array")
            approval_log.append(
                {
                    "reviewer": reviewer,
                    "decision": "approved",
                    "timestamp": decided_at,
                }
            )
            ssot_metadata["ssot_unlock_ready"] = len(approvals) >= 2
            if ssot_metadata["ssot_unlock_ready"]:
                ssot_metadata["ssot_unlock_id"] = unlock_id
            return {
                "approval_count": len(approvals),
                "ready": ssot_metadata["ssot_unlock_ready"],
                "source_filepath": source_filepath,
                "unlock_id": ssot_metadata.get("ssot_unlock_id"),
            }

        return self.transact(operation_id, approve)

    def transact_complete_ssot_unlock(
        self,
        operation_id,
        filepath,
        source_filepath,
        deleted,
        unlock_id=None,
    ):
        filepath = str(filepath).strip()
        source_filepath = str(source_filepath).strip()
        if not filepath or not source_filepath:
            raise ValueError("SSOT and WIP filepaths must not be empty")
        if not isinstance(deleted, bool):
            raise ValueError("Deleted must be a boolean")

        def complete(state):
            files = state.setdefault("files", {})
            artists = state.setdefault("artists", {})
            if not isinstance(files, dict) or not isinstance(artists, dict):
                raise GitMetadataError("Files and artists must be JSON objects")
            ssot_metadata = files.get(filepath)
            if (
                not isinstance(ssot_metadata, dict)
                or str(ssot_metadata.get("status", "")).casefold() != "ssot"
                or ssot_metadata.get("ssot_unlock_ready") is not True
            ):
                raise GitMetadataConflict("SSOT unlock does not have two approvals")
            if unlock_id is not None and ssot_metadata.get("ssot_unlock_id") != unlock_id:
                raise GitMetadataConflict("The SSOT unlock has changed")
            linked_source = ssot_metadata.get("ssot_source_filepath")
            if linked_source is not None and linked_source != source_filepath:
                raise GitMetadataConflict("SSOT unlock source filepath has changed")
            source_metadata = files.get(source_filepath)
            if not isinstance(source_metadata, dict):
                raise GitMetadataConflict("Unknown WIP file for SSOT unlock")
            if str(source_metadata.get("status", "wip")).casefold() == "ssot":
                raise GitMetadataConflict("SSOT source reference is not a WIP file")

            if deleted:
                source_metadata["ssot_promotion_approval_names"] = []
                source_metadata["ssot_promotion_approvals"] = 0
                source_metadata["ssot_promotion_ready"] = False
                files.pop(filepath, None)
                for artist_state in artists.values():
                    if not isinstance(artist_state, dict):
                        continue
                    recent_files = artist_state.get("recent_files", [])
                    if isinstance(recent_files, list):
                        artist_state["recent_files"] = [
                            recent for recent in recent_files if recent != filepath
                        ]
                    recent_opened_at = artist_state.get("recent_file_opened_at")
                    if isinstance(recent_opened_at, dict):
                        recent_opened_at.pop(filepath, None)
            return {"deleted": deleted}

        return self.transact(operation_id, complete)

    transact_request_ssot_unlock = transact_request_ssot_promotion
    transact_withdraw_ssot_unlock = transact_withdraw_ssot_promotion
    transact_reject_ssot_unlock = transact_reject_ssot_promotion

    def transact_discard_pending_ssot_copy(self, operation_id, artist, filepath):
        artist = str(artist).strip()
        filepath = str(filepath).strip()
        if not artist or not filepath:
            raise ValueError("Artist and filepath must not be empty")
        discarded_at = datetime.now(timezone.utc).isoformat()

        def discard(state):
            files = state.setdefault("files", {})
            if not isinstance(files, dict):
                raise GitMetadataError("Files metadata must be a JSON object")
            file_metadata = files.get(filepath)
            if not isinstance(file_metadata, dict):
                raise GitMetadataConflict("Unknown Blender file")
            promotion = file_metadata.get("ssot_promotion_pending")
            promotion_ready = bool(file_metadata.get("ssot_promotion_ready"))
            if not isinstance(promotion, dict) and not promotion_ready:
                raise GitMetadataConflict("No pending SSOT copy exists")
            target_filepath = (
                promotion.get("target_filepath")
                if isinstance(promotion, dict)
                else self._ssot_target_filepath(filepath)
            )
            if not isinstance(target_filepath, str) or not target_filepath:
                raise GitMetadataError("Pending SSOT copy target is invalid")
            target_metadata = files.get(target_filepath)
            if (
                isinstance(target_metadata, dict)
                and str(target_metadata.get("status", "")).casefold() == "ssot"
            ) or Path(target_filepath).is_file():
                raise GitMetadataConflict(
                    "The SSOT copy already exists and cannot be discarded"
                )

            history = file_metadata.get("ssot_promotion_history")
            if not isinstance(history, list):
                raise GitMetadataError("SSOT promotion history must be a JSON array")
            request_id = file_metadata.get("ssot_promotion_request_id")
            request_record = next(
                (
                    item
                    for item in history
                    if isinstance(item, dict) and item.get("request_id") == request_id
                ),
                None,
            )
            if request_record is None:
                raise GitMetadataError("SSOT promotion request history is missing")
            request_record["status"] = "discarded"
            request_record["discarded_by"] = artist
            request_record["discarded_at"] = discarded_at
            request_record["discarded_target_filepath"] = target_filepath
            file_metadata["ssot_promotion_requested"] = False
            file_metadata["ssot_promotion_approval_names"] = []
            file_metadata["ssot_promotion_rejection_names"] = []
            file_metadata["ssot_promotion_approvals"] = 0
            file_metadata["ssot_promotion_ready"] = False
            file_metadata.pop("ssot_promotion_pending", None)
            return target_filepath

        return self.transact(operation_id, discard)

    def transact_complete_ssot_copy(
        self,
        operation_id,
        source_filepath,
        target_filepath,
        promotion_id,
    ):
        source_filepath = str(source_filepath).strip()
        target_filepath = str(target_filepath).strip()
        promotion_id = str(promotion_id).strip()
        if not source_filepath or not target_filepath or not promotion_id:
            raise ValueError("Source, target, and promotion IDs must not be empty")
        completed_at = datetime.now(timezone.utc).isoformat()

        def complete(state):
            files = state.setdefault("files", {})
            if not isinstance(files, dict):
                raise GitMetadataError("Files metadata must be a JSON object")
            source_metadata = files.get(source_filepath)
            if not isinstance(source_metadata, dict):
                raise GitMetadataConflict("Unknown SSOT source file")
            promotion = source_metadata.get("ssot_promotion_pending")
            if (
                not isinstance(promotion, dict)
                or promotion.get("promotion_id") != promotion_id
                or promotion.get("target_filepath") != target_filepath
            ):
                raise GitMetadataConflict("The pending SSOT promotion has changed")
            existing_target = self.resolve_known_file_path(state, target_filepath)
            if existing_target in files:
                raise GitMetadataConflict(
                    f"SSOT target {target_filepath!r} already has metadata"
                )
            target_metadata = deepcopy(source_metadata)
            target_metadata["status"] = "ssot"
            target_metadata["ssot_source_filepath"] = source_filepath
            target_metadata["ssot_promotion_requested"] = False
            target_metadata["ssot_promotion_ready"] = False
            target_metadata.pop("ssot_promotion_pending", None)
            files[target_filepath] = target_metadata
            source_metadata["ssot_promotion_ready"] = True
            source_metadata.pop("ssot_promotion_pending", None)
            promotion_history = source_metadata.get("ssot_promotion_history")
            request_id = source_metadata.get("ssot_promotion_request_id")
            if not isinstance(promotion_history, list):
                raise GitMetadataError("SSOT promotion history must be a JSON array")
            request_record = next(
                (
                    item
                    for item in promotion_history
                    if isinstance(item, dict) and item.get("request_id") == request_id
                ),
                None,
            )
            if request_record is None:
                raise GitMetadataError("SSOT promotion request history is missing")
            request_record["status"] = "completed"
            request_record["completed_at"] = completed_at
            target_metadata["ssot_promotion_history"] = deepcopy(promotion_history)
            history = state.setdefault("ssot_promotions", [])
            if not isinstance(history, list):
                raise GitMetadataError("SSOT promotion history must be a JSON array")
            history.append(
                {
                    "source_filepath": source_filepath,
                    "target_filepath": target_filepath,
                    "requested_by": source_metadata.get(
                        "ssot_promotion_requested_by",
                        "",
                    ),
                    "approved_by": promotion.get("approved_by", ""),
                    "completed_at": completed_at,
                }
            )
            return target_filepath

        return self.transact(operation_id, complete)

    @staticmethod
    def _pending_project_change(state, project_id):
        projects = state.setdefault("projects", {})
        if not isinstance(projects, dict):
            raise GitMetadataError("Projects state must be a JSON object")
        project = projects.get(project_id)
        if not isinstance(project, dict):
            raise GitMetadataConflict(f"Project {project_id!r} does not exist")
        request = project.get("pending_change")
        if not isinstance(request, dict) or request.get("status") != "pending":
            raise GitMetadataConflict(f"Project {project_id!r} has no pending change")
        return project, request

    @staticmethod
    def _normalize_project_structure(structure):
        if not isinstance(structure, dict):
            raise ValueError("Project structure must be a JSON object")
        return ProjectStructure.Normalize(structure)

    @staticmethod
    def _validate_checklist_definitions(definitions):
        if not isinstance(definitions, dict):
            raise ValueError("Checklist definitions must be a JSON object")
        normalized = normalize_checklist_definitions(definitions)
        if normalized != definitions:
            raise ValueError("Checklist definitions must be complete and normalized")
        return normalized

    @staticmethod
    def _pending_checklist_change(state, request_id):
        request = state.get("pending_checklist_change")
        if not isinstance(request, dict) or request.get("status") != "pending":
            raise GitMetadataConflict("There is no pending checklist change")
        if request.get("request_id") != request_id:
            raise GitMetadataConflict("The pending checklist change has changed")
        return request

    @staticmethod
    def _ensure_ssot_checklists_editable(projects, decision):
        if not isinstance(projects, dict):
            raise GitMetadataError("Projects state must be a JSON object")
        for project_id, project in projects.items():
            structure = project.get("structure", {}) if isinstance(project, dict) else {}
            status = structure.get("status") if isinstance(structure, dict) else None
            if status in {"Active", "Postponed"}:
                raise GitMetadataConflict(
                    f"SSOT checklists cannot be {decision} while a project "
                    f"is {status.lower()} ({project_id})"
                )

    def transact_submit_checklist_change(
        self,
        operation_id,
        request_id,
        requester,
        base_checklists,
        proposed_checklists,
    ):
        request_id = str(request_id).strip()
        requester = str(requester).strip()
        if not request_id or not requester:
            raise ValueError("Request ID and requester must not be empty")
        normalized_base = self._validate_checklist_definitions(base_checklists)
        normalized_proposal = self._validate_checklist_definitions(
            proposed_checklists
        )
        if normalized_base == normalized_proposal:
            raise ValueError("Checklist changes must include at least one edit")
        requested_at = datetime.now(timezone.utc).isoformat()

        def submit(state):
            current = state.get("checklists")
            if current is None:
                current = normalize_checklist_definitions()
            current = self._validate_checklist_definitions(current)
            if current != normalized_base:
                raise GitMetadataConflict(
                    "Checklists changed since this proposal was prepared"
                )
            pending = state.get("pending_checklist_change")
            if isinstance(pending, dict) and pending.get("status") == "pending":
                raise GitMetadataConflict(
                    "Another checklist change is already awaiting approval"
                )
            history = state.setdefault("checklist_change_history", [])
            if not isinstance(history, list):
                raise GitMetadataError(
                    "Checklist change history must be a JSON array"
                )
            if any(
                isinstance(change, dict)
                and change.get("request_id") == request_id
                for change in history
            ) or (
                isinstance(pending, dict)
                and pending.get("request_id") == request_id
            ):
                raise GitMetadataConflict(
                    f"Checklist change request {request_id!r} already exists"
                )

            if current["ssot"] != normalized_proposal["ssot"]:
                self._ensure_ssot_checklists_editable(state.get("projects", {}), "changed")

            state["checklists"] = deepcopy(current)
            state["pending_checklist_change"] = {
                "request_id": request_id,
                "requester": requester,
                "base_checklists": deepcopy(normalized_base),
                "proposed_checklists": deepcopy(normalized_proposal),
                "status": "pending",
                "approvals": [],
                "rejections": [],
                "required_approvals": ProjectStructure.REQUIRED_APPROVALS,
                "requested_at": requested_at,
            }
            return request_id

        return self.transact(operation_id, submit)

    def transact_approve_checklist_change(self, operation_id, request_id, reviewer):
        request_id = str(request_id).strip()
        reviewer = str(reviewer).strip()
        if not request_id or not reviewer:
            raise ValueError("Request ID and reviewer must not be empty")
        decided_at = datetime.now(timezone.utc).isoformat()

        def approve(state):
            request = self._pending_checklist_change(state, request_id)
            if reviewer == request.get("requester"):
                raise GitMetadataConflict(
                    "The requester cannot approve their own checklist change"
                )
            approvals = request.setdefault("approvals", [])
            rejections = request.setdefault("rejections", [])
            if not isinstance(approvals, list) or not isinstance(rejections, list):
                raise GitMetadataError(
                    "Checklist approvals and rejections must be JSON arrays"
                )
            if reviewer in approvals:
                raise GitMetadataConflict(
                    f"{reviewer!r} has already approved this checklist change"
                )
            if reviewer in rejections:
                raise GitMetadataConflict(
                    f"{reviewer!r} has already rejected this checklist change"
                )
            approvals.append(reviewer)
            required = request.get("required_approvals")
            if required != ProjectStructure.REQUIRED_APPROVALS:
                raise GitMetadataError("Checklist approval threshold is invalid")
            if len(approvals) >= required:
                projects = state.get("projects", {})
                base = self._validate_checklist_definitions(request.get("base_checklists"))
                current = self._validate_checklist_definitions(state.get("checklists", {}))
                if current != base:
                    raise GitMetadataConflict(
                        "Checklists changed while the proposal was pending"
                    )
                proposed = self._validate_checklist_definitions(
                    request.get("proposed_checklists")
                )
                request["base_checklists"] = base
                request["proposed_checklists"] = proposed
                if current["ssot"] != proposed["ssot"]:
                    self._ensure_ssot_checklists_editable(projects, "approved")
                files = state.get("files", {})
                if not isinstance(files, dict):
                    raise GitMetadataError("Files state must be a JSON object")
                for filepath, metadata in files.items():
                    if not isinstance(filepath, str) or not isinstance(metadata, dict):
                        raise GitMetadataError("File metadata is invalid")
                    if (
                        str(metadata.get("status", "")).casefold() == "ssot"
                        or metadata.get("ssot_promotion_ready")
                    ):
                        continue
                    before = reconcile_file_checklist(filepath, metadata, current, projects)
                    after = reconcile_file_checklist(filepath, metadata, proposed, projects)
                    if before is None or before == after:
                        continue
                    if isinstance(metadata.get("ssot_promotion_pending"), dict):
                        raise GitMetadataConflict(
                            f"Complete or discard the pending SSOT copy for {filepath!r} "
                            "before approving this checklist change"
                        )
                    if metadata.get("ssot_promotion_requested"):
                        history = metadata.get("ssot_promotion_history")
                        if not isinstance(history, list):
                            raise GitMetadataError("SSOT promotion history is invalid")
                        request_record = next(
                            (
                                record for record in history
                                if isinstance(record, dict)
                                and record.get("request_id")
                                == metadata.get("ssot_promotion_request_id")
                            ),
                            None,
                        )
                        if request_record is None:
                            raise GitMetadataError("SSOT promotion request history is missing")
                        request_record["status"] = "invalidated"
                        request_record["invalidated_at"] = decided_at
                        request_record["invalidation_reason"] = "checklist_changed"
                        metadata["ssot_promotion_requested"] = False
                        metadata["ssot_promotion_approval_names"] = []
                        metadata["ssot_promotion_rejection_names"] = []
                        metadata["ssot_promotion_approvals"] = 0
                    metadata["checklist"] = after
                    project_id = project_id_for_filepath(filepath, projects, metadata)
                    if project_id is not None:
                        metadata["project_id"] = project_id
                state["checklists"] = proposed
                request["status"] = "approved"
                request["decided_at"] = decided_at
                self._archive_checklist_change(state, request)
            return len(approvals)

        return self.transact(operation_id, approve)

    def transact_reject_checklist_change(self, operation_id, request_id, reviewer):
        request_id = str(request_id).strip()
        reviewer = str(reviewer).strip()
        if not request_id or not reviewer:
            raise ValueError("Request ID and reviewer must not be empty")
        decided_at = datetime.now(timezone.utc).isoformat()

        def reject(state):
            request = self._pending_checklist_change(state, request_id)
            if reviewer == request.get("requester"):
                raise GitMetadataConflict(
                    "The requester cannot reject their own checklist change"
                )
            approvals = request.setdefault("approvals", [])
            rejections = request.setdefault("rejections", [])
            if not isinstance(approvals, list) or not isinstance(rejections, list):
                raise GitMetadataError(
                    "Checklist approvals and rejections must be JSON arrays"
                )
            if reviewer in approvals:
                raise GitMetadataConflict(
                    f"{reviewer!r} has already approved this checklist change"
                )
            if reviewer in rejections:
                raise GitMetadataConflict(
                    f"{reviewer!r} has already rejected this checklist change"
                )
            rejections.append(reviewer)
            request["status"] = "rejected"
            request["decided_at"] = decided_at
            self._archive_checklist_change(state, request)
            return True

        return self.transact(operation_id, reject)

    def transact_withdraw_checklist_change(self, operation_id, request_id, requester):
        request_id = str(request_id).strip()
        requester = str(requester).strip()
        if not request_id or not requester:
            raise ValueError("Request ID and requester must not be empty")
        withdrawn_at = datetime.now(timezone.utc).isoformat()

        def withdraw(state):
            request = self._pending_checklist_change(state, request_id)
            if request.get("requester") != requester:
                raise GitMetadataConflict(
                    "Only the requester can withdraw checklist changes"
                )
            request["status"] = "withdrawn"
            request["decided_at"] = withdrawn_at
            self._archive_checklist_change(state, request)
            return True

        return self.transact(operation_id, withdraw)

    @staticmethod
    def _archive_checklist_change(state, request):
        history = state.setdefault("checklist_change_history", [])
        if not isinstance(history, list):
            raise GitMetadataError("Checklist change history must be a JSON array")
        history.append(deepcopy(request))
        state["pending_checklist_change"] = None

    @staticmethod
    def _ensure_project_code_available(projects, project_id, structure):
        code = structure.get("project_code", "").strip().casefold()
        if not code:
            return
        for other_id, other_project in projects.items():
            if other_id != project_id and code in project_codes(other_project):
                raise GitMetadataConflict(
                    f"Project code {structure['project_code']!r} is already "
                    f"used or reserved by project {other_id!r}"
                )

    def transact_create_project(
        self,
        operation_id,
        project_id,
        name,
        directory_path,
        structure,
    ):
        project_id = str(project_id).strip()
        name = str(name).strip()
        directory_path = str(directory_path).strip()
        if not project_id or not name or not directory_path:
            raise ValueError("Project ID, name, and directory path must not be empty")
        normalized_structure = self._normalize_project_structure(structure)

        def create(state):
            projects = state.setdefault("projects", {})
            if not isinstance(projects, dict):
                raise GitMetadataError("Projects state must be a JSON object")
            if project_id in projects:
                raise GitMetadataConflict(f"Project {project_id!r} already exists")
            self._ensure_project_code_available(projects, project_id, normalized_structure)
            projects[project_id] = {
                "name": name,
                "directory_path": directory_path,
                "structure": deepcopy(normalized_structure),
                "pending_change": None,
                "change_history": [],
            }
            return project_id

        return self.transact(operation_id, create)

    def transact_submit_project_change(
        self,
        operation_id,
        project_id,
        request_id,
        requester,
        base_structure,
        proposed_structure,
        required_approvals=2,
    ):
        project_id = str(project_id).strip()
        request_id = str(request_id).strip()
        requester = str(requester).strip()
        if not project_id or not request_id or not requester:
            raise ValueError("Project ID, request ID, and requester must not be empty")
        if (
            not isinstance(required_approvals, int)
            or isinstance(required_approvals, bool)
            or required_approvals < 1
        ):
            raise ValueError("Required approvals must be a positive integer")
        normalized_base = self._normalize_project_structure(base_structure)
        normalized_proposal = self._normalize_project_structure(proposed_structure)
        requested_at = datetime.now(timezone.utc).isoformat()

        def submit(state):
            projects = state.setdefault("projects", {})
            if not isinstance(projects, dict):
                raise GitMetadataError("Projects state must be a JSON object")
            project = projects.get(project_id)
            if not isinstance(project, dict):
                raise GitMetadataConflict(f"Project {project_id!r} does not exist")
            current_structure = self._normalize_project_structure(
                project.get("structure")
            )
            if current_structure != normalized_base:
                raise GitMetadataConflict(
                    "Project changed since this proposal was prepared"
                )
            if current_structure["project_code"] != normalized_proposal["project_code"]:
                self._ensure_project_code_available(
                    projects, project_id, normalized_proposal
                )

            pending = project.get("pending_change")
            if isinstance(pending, dict) and pending.get("status") == "pending":
                raise GitMetadataConflict(
                    f"Project {project_id!r} already has a pending change"
                )
            history = project.setdefault("change_history", [])
            if not isinstance(history, list):
                raise GitMetadataError("Project change history must be a JSON array")
            if any(
                isinstance(change, dict) and change.get("request_id") == request_id
                for change in history
            ) or (
                isinstance(pending, dict) and pending.get("request_id") == request_id
            ):
                raise GitMetadataConflict(
                    f"Project change request {request_id!r} already exists"
                )
            if isinstance(pending, dict) and not any(
                isinstance(change, dict)
                and change.get("request_id") == pending.get("request_id")
                for change in history
            ):
                history.append(deepcopy(pending))
            project["pending_change"] = {
                "request_id": request_id,
                "requester": requester,
                "base_structure": deepcopy(normalized_base),
                "proposed_structure": deepcopy(normalized_proposal),
                "status": "pending",
                "approvals": [],
                "rejections": [],
                "required_approvals": required_approvals,
                "requested_at": requested_at,
            }
            return request_id

        return self.transact(operation_id, submit)

    def transact_approval(
        self,
        operation_id,
        project_id,
        reviewer,
        required_approvals=None,
    ):
        project_id = str(project_id).strip()
        reviewer = str(reviewer).strip()
        if not project_id or not reviewer:
            raise ValueError("Project ID and reviewer must not be empty")
        if required_approvals is not None and (
            not isinstance(required_approvals, int)
            or isinstance(required_approvals, bool)
            or required_approvals < 1
        ):
            raise ValueError("Required approvals must be a positive integer")
        decided_at = datetime.now(timezone.utc).isoformat()

        def approve(state):
            project, request = self._pending_project_change(state, project_id)
            if reviewer == request.get("requester"):
                raise GitMetadataConflict(
                    "The requester cannot approve their own project change"
                )
            approvals = request.setdefault("approvals", [])
            rejections = request.setdefault("rejections", [])
            if not isinstance(approvals, list) or not isinstance(rejections, list):
                raise GitMetadataError("Approvals must be a JSON array")
            if reviewer in approvals:
                raise GitMetadataConflict(
                    f"{reviewer!r} has already approved this change"
                )
            if reviewer in rejections:
                raise GitMetadataConflict(
                    f"{reviewer!r} has already rejected this change"
                )
            threshold = request.get("required_approvals", 2)
            if (
                not isinstance(threshold, int)
                or isinstance(threshold, bool)
                or threshold < 1
            ):
                raise GitMetadataError(
                    "Project approval threshold must be a positive integer"
                )
            if required_approvals is not None and threshold != required_approvals:
                raise GitMetadataConflict(
                    "Approval threshold does not match the pending request"
                )
            approvals.append(reviewer)
            if len(approvals) >= threshold:
                base_structure = self._normalize_project_structure(
                    request.get("base_structure")
                )
                proposed_structure = request.get("proposed_structure")
                current_structure = self._normalize_project_structure(
                    project.get("structure")
                )
                if current_structure != base_structure:
                    raise GitMetadataConflict(
                        "Project changed while the proposal was pending"
                    )
                if not isinstance(proposed_structure, dict):
                    raise GitMetadataError(
                        "Pending project proposal has no valid structure"
                    )
                normalized_proposal = self._normalize_project_structure(proposed_structure)
                if current_structure["project_code"] != normalized_proposal["project_code"]:
                    self._ensure_project_code_available(
                        state["projects"], project_id, normalized_proposal
                    )
                project["structure"] = normalized_proposal
                request["status"] = "approved"
                request["decided_at"] = decided_at
                self._archive_project_change(project, request)
            return len(approvals)

        return self.transact(operation_id, approve)

    def transact_rejection(
        self,
        operation_id,
        project_id,
        reviewer,
    ):
        project_id = str(project_id).strip()
        reviewer = str(reviewer).strip()
        if not project_id or not reviewer:
            raise ValueError("Project ID and reviewer must not be empty")
        decided_at = datetime.now(timezone.utc).isoformat()

        def reject(state):
            project, request = self._pending_project_change(state, project_id)
            if reviewer == request.get("requester"):
                raise GitMetadataConflict(
                    "The requester cannot reject their own project change"
                )
            approvals = request.setdefault("approvals", [])
            rejections = request.setdefault("rejections", [])
            if not isinstance(approvals, list) or not isinstance(rejections, list):
                raise GitMetadataError(
                    "Project approvals and rejections must be JSON arrays"
                )
            if reviewer in approvals:
                raise GitMetadataConflict(
                    f"{reviewer!r} has already approved this change"
                )
            if reviewer in rejections:
                raise GitMetadataConflict(
                    f"{reviewer!r} has already rejected this change"
                )
            rejections.append(reviewer)
            request["status"] = "rejected"
            request["decided_at"] = decided_at
            self._archive_project_change(project, request)
            return True

        return self.transact(operation_id, reject)

    def transact_withdraw_project_change(
        self,
        operation_id,
        project_id,
        request_id,
        requester,
    ):
        project_id = str(project_id).strip()
        request_id = str(request_id).strip()
        requester = str(requester).strip()
        if not project_id or not request_id or not requester:
            raise ValueError("Project ID, request ID, and requester must not be empty")
        withdrawn_at = datetime.now(timezone.utc).isoformat()

        def withdraw(state):
            project, pending = self._pending_project_change(state, project_id)
            if pending.get("request_id") != request_id:
                raise GitMetadataConflict("The pending project change has changed")
            if pending.get("requester") != requester:
                raise GitMetadataConflict(
                    "Only the requester can withdraw project changes"
                )
            history = project.setdefault("change_history", [])
            if not isinstance(history, list):
                raise GitMetadataError("Project change history must be a JSON array")
            withdrawn = deepcopy(pending)
            withdrawn["status"] = "withdrawn"
            withdrawn["decided_at"] = withdrawn_at
            history.append(withdrawn)
            project["pending_change"] = None
            return True

        return self.transact(operation_id, withdraw)

    @staticmethod
    def _archive_project_change(project, request):
        history = project.setdefault("change_history", [])
        if not isinstance(history, list):
            raise GitMetadataError("Project change history must be a JSON array")
        history.append(deepcopy(request))
        project["pending_change"] = None
