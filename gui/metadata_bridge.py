from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from db.git_metadata_prototype import (
    GitMetadataConflict,
    GitMetadataError,
    GitMetadataRepository,
)
from gui.objects.BlenderFile import infer_file_metadata


class GitMetadataBridgeProcessor:
    def __init__(self, bridge, repository):
        self.bridge = bridge
        self.repository = repository
        self._executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="fossa-metadata",
        )
        self._future = None
        self.bridge.recover_processing()

    def poll(self):
        if self._future is not None:
            if not self._future.done():
                return
            self._future.result()
            self._future = None

        request = self.bridge.claim_next()
        if request is not None:
            self._future = self._executor.submit(self._process, request)

    def close(self):
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _process(self, request):
        request_id = request["request_id"]
        try:
            result = self._dispatch(request)
        except GitMetadataConflict as error:
            self.bridge.fail(
                request_id,
                error,
                details=(
                    {"managed": True}
                    if request.get("_is_all_files_entry") is True
                    else None
                ),
            )
        except GitMetadataError as error:
            if request["retry_offline"]:
                self.bridge.defer(request_id, error)
            else:
                self.bridge.fail(
                    request_id,
                    error,
                    details=(
                        {"managed": True}
                        if request.get("_is_all_files_entry") is True
                        else None
                    ),
                )
        except (OSError, TypeError, ValueError) as error:
            self.bridge.fail(
                request_id,
                error,
                details=(
                    {"managed": True}
                    if request.get("_is_all_files_entry") is True
                    else None
                ),
            )
        else:
            self.bridge.complete(request_id, result)

    def _dispatch(self, request):
        action = request["action"]
        payload = request["payload"]
        operation_id = request["request_id"]
        if action == "checkout":
            filepath = self._required_text(payload, "filepath")
            state = self.repository.read()
            request["_is_all_files_entry"] = self._is_managed_filepath(state, filepath)
            if not request["_is_all_files_entry"]:
                return {
                    "filepath": filepath,
                    "managed": False,
                    "file_metadata": {},
                }
            artist = self._required_text(payload, "artist")
            self.repository.transact_checkout(
                operation_id,
                artist,
                filepath,
                initial_metadata=infer_file_metadata(filepath),
            )
            state = self.repository.read_local()
            files = state.get("files", {})
            stored_filepath = GitMetadataRepository.resolve_known_file_path(state, filepath)
            file_metadata = (
                files.get(stored_filepath, {}) if isinstance(files, dict) else {}
            )
            return {
                "filepath": filepath,
                "managed": True,
                "file_metadata": deepcopy(file_metadata),
            }
        if action == "register_file":
            metadata = payload.get("metadata")
            if not isinstance(metadata, dict):
                raise ValueError("Bridge payload requires file metadata")
            self.repository.transact_register_file_metadata(
                operation_id,
                self._required_text(payload, "filepath"),
                metadata,
            )
            return {"registered": True}
        if action == "file_metadata":
            self.repository.transact_update_file_metadata(
                operation_id,
                self._required_text(payload, "artist"),
                self._required_text(payload, "filepath"),
                checklist=payload.get("checklist"),
                notes=payload.get("notes"),
                increment=payload.get("increment"),
            )
            return {"updated": True}
        if action == "checkin":
            self.repository.transact_checkin(
                operation_id,
                self._required_text(payload, "artist"),
                self._required_text(payload, "filepath"),
                checklist=payload.get("checklist"),
                notes=payload.get("notes"),
                increment=payload.get("increment"),
            )
            return {"checked_in": True}
        if action == "release_increment_checkout":
            self.repository.transact_release_increment_checkout(
                operation_id,
                self._required_text(payload, "artist"),
                self._required_text(payload, "source_filepath"),
                self._required_text(payload, "target_filepath"),
                checklist=payload.get("checklist"),
                notes=payload.get("notes"),
            )
            return {"checked_in": True}
        if action == "increment":
            self.repository.transact_increment(
                operation_id,
                self._required_text(payload, "artist"),
                self._required_text(payload, "source_filepath"),
                self._required_text(payload, "target_filepath"),
                checklist=payload.get("checklist"),
                notes=payload.get("notes"),
            )
            return {"increment_reserved": True}
        if action == "open_failure":
            artist = self._required_text(payload, "artist")
            filepath = self._required_text(payload, "filepath")
            message = self._required_text(payload, "message")
            self.repository.transact(
                operation_id,
                lambda state: self._record_open_failure(
                    state,
                    artist,
                    filepath,
                    message,
                ),
            )
            return {"recorded": True}
        if action == "refresh":
            return self.repository.read()
        raise ValueError(f"Unsupported Blender bridge action: {action!r}")

    @staticmethod
    def _required_text(payload, name):
        value = payload.get(name)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Bridge payload requires non-empty {name!r}")
        return value.strip()

    @staticmethod
    def _is_managed_filepath(state, filepath):
        return GitMetadataRepository.resolve_known_file_path(state, filepath) is not None

    @staticmethod
    def _record_open_failure(state, artist, filepath, message):
        filepath = (
            GitMetadataRepository.resolve_known_file_path(state, filepath) or filepath
        )
        files = state.setdefault("files", {})
        if not isinstance(files, dict):
            raise GitMetadataError("Files state must be a JSON object")
        file_metadata = files.setdefault(filepath, {})
        if not isinstance(file_metadata, dict):
            raise GitMetadataError(
                f"Metadata for {filepath!r} must be a JSON object"
            )
        file_metadata["last_open_failure"] = {
            "artist": artist,
            "message": message,
        }
        return True
