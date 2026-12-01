import json
import os
from copy import deepcopy
from pathlib import Path
from pathlib import PurePosixPath
import subprocess
import tempfile
from threading import RLock
from urllib.parse import urlsplit

from db.project_structure import ProjectStructure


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
            raise GitMetadataError(
                f"Git command failed ({arguments[0]}): {detail}"
            )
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
            raise GitMetadataError(
                f"Metadata file is invalid JSON: {error}"
            ) from error
        if not isinstance(state, dict):
            raise GitMetadataError("Metadata state must be a JSON object")
        version = state.get("schema_version", self.SCHEMA_VERSION)
        if (
            not isinstance(version, int)
            or isinstance(version, bool)
            or version != self.SCHEMA_VERSION
        ):
            raise GitMetadataError(
                f"Unsupported metadata schema version: {version!r}"
            )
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
        if (
            not operation_id
            or any(ord(character) < 32 or ord(character) == 127 for character in operation_id)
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

    def transact_checkout(self, operation_id, artist, filepath):
        artist = str(artist).strip()
        filepath = str(filepath).strip()
        if not artist or not filepath:
            raise ValueError("Artist and filepath must not be empty")

        def reserve(state):
            artists = state.setdefault("artists", {})
            if not isinstance(artists, dict):
                raise GitMetadataError("Artists state must be a JSON object")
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
            return True

        return self.transact(operation_id, reserve)

    @staticmethod
    def _file_metadata_updates(checklist, notes, increment):
        updates = {}
        if checklist is not None:
            if not isinstance(checklist, dict):
                raise ValueError("Checklist metadata must be a JSON object")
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

        def update(state):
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
            file_metadata.update(deepcopy(updates))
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

        def checkin(state):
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
            file_metadata.update(deepcopy(updates))
            file_metadata["last_checked_in_by"] = artist
            artist_state["current_file"] = ""
            artist_state["blender_open"] = False
            return True

        return self.transact(operation_id, checkin)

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
        updates = self._file_metadata_updates(
            checklist,
            notes,
            {"from": source_filepath, "to": target_filepath},
        )

        def increment(state):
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
            files[target_filepath].update(deepcopy(updates))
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
            return True

        return self.transact(operation_id, increment)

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
            raise GitMetadataConflict(
                f"Project {project_id!r} has no pending change"
            )
        return project, request

    @staticmethod
    def _normalize_project_structure(structure):
        if not isinstance(structure, dict):
            raise ValueError("Project structure must be a JSON object")
        return ProjectStructure.Normalize(structure)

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
            raise ValueError(
                "Project ID, name, and directory path must not be empty"
            )
        normalized_structure = self._normalize_project_structure(structure)

        def create(state):
            projects = state.setdefault("projects", {})
            if not isinstance(projects, dict):
                raise GitMetadataError("Projects state must be a JSON object")
            if project_id in projects:
                raise GitMetadataConflict(
                    f"Project {project_id!r} already exists"
                )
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
            raise ValueError(
                "Project ID, request ID, and requester must not be empty"
            )
        if (
            not isinstance(required_approvals, int)
            or isinstance(required_approvals, bool)
            or required_approvals < 1
        ):
            raise ValueError("Required approvals must be a positive integer")
        normalized_base = self._normalize_project_structure(base_structure)
        normalized_proposal = self._normalize_project_structure(
            proposed_structure
        )

        def submit(state):
            projects = state.setdefault("projects", {})
            if not isinstance(projects, dict):
                raise GitMetadataError("Projects state must be a JSON object")
            project = projects.get(project_id)
            if not isinstance(project, dict):
                raise GitMetadataConflict(
                    f"Project {project_id!r} does not exist"
                )
            current_structure = project.get("structure")
            if current_structure != normalized_base:
                raise GitMetadataConflict(
                    "Project changed since this proposal was prepared"
                )

            pending = project.get("pending_change")
            if isinstance(pending, dict) and pending.get("status") == "pending":
                raise GitMetadataConflict(
                    f"Project {project_id!r} already has a pending change"
                )
            history = project.setdefault("change_history", [])
            if not isinstance(history, list):
                raise GitMetadataError(
                    "Project change history must be a JSON array"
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
                    f"Project change request {request_id!r} already exists"
                )
            if isinstance(pending, dict):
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
            if (
                required_approvals is not None
                and threshold != required_approvals
            ):
                raise GitMetadataConflict(
                    "Approval threshold does not match the pending request"
                )
            approvals.append(reviewer)
            if len(approvals) >= threshold:
                base_structure = request.get("base_structure")
                proposed_structure = request.get("proposed_structure")
                if project.get("structure") != base_structure:
                    raise GitMetadataConflict(
                        "Project changed while the proposal was pending"
                    )
                if not isinstance(proposed_structure, dict):
                    raise GitMetadataError(
                        "Pending project proposal has no valid structure"
                    )
                project["structure"] = self._normalize_project_structure(
                    proposed_structure
                )
                request["status"] = "approved"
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

        def reject(state):
            _project, request = self._pending_project_change(state, project_id)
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
            raise ValueError(
                "Project ID, request ID, and requester must not be empty"
            )

        def withdraw(state):
            project, pending = self._pending_project_change(state, project_id)
            if pending.get("request_id") != request_id:
                raise GitMetadataConflict(
                    "The pending project change has changed"
                )
            if pending.get("requester") != requester:
                raise GitMetadataConflict(
                    "Only the requester can withdraw project changes"
                )
            history = project.setdefault("change_history", [])
            if not isinstance(history, list):
                raise GitMetadataError(
                    "Project change history must be a JSON array"
                )
            withdrawn = deepcopy(pending)
            withdrawn["status"] = "withdrawn"
            history.append(withdrawn)
            project["pending_change"] = None
            return True

        return self.transact(operation_id, withdraw)
