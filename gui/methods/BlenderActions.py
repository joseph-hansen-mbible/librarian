"""Compatibility adapters for Git-backed Blender file actions."""

import importlib
from pathlib import Path
import subprocess
import sys
from tkinter import messagebox
from uuid import uuid4

from methods.Populators import Populators


def _StopAllBlenderSessionMonitors():
    try:
        blender_session = importlib.import_module("workers.blender_session")
    except ModuleNotFoundError as error:
        if error.name not in {"workers", "workers.blender_session"}:
            raise
        return
    try:
        blender_session.BlenderSessionMonitor.StopAll()
    except Exception as error:
        print(
            f"Failed to stop Blender session monitors: {error}",
            file=sys.stderr,
        )


def FossaExecuteCommand(ref):
    execute = getattr(ref, "_execute_command", None)
    if not callable(execute):
        messagebox.showerror(
            "Could not create Blender file",
            "The Git-backed Blender command handler is unavailable.",
            parent=ref.main_window,
        )
        return False
    return execute()


def _LaunchBlender(ref):
    executable = Path(ref.blender_file_path_variable.get()).expanduser()
    if not executable.exists():
        raise RuntimeError("The configured Blender executable does not exist.")
    if sys.platform == "darwin" and executable.suffix.lower() == ".app":
        return subprocess.Popen(["open", "-a", str(executable)])
    return subprocess.Popen([str(executable)])


def _ReportBlenderSessionFailure(ref, message):
    if getattr(ref, "_close_application_started", False):
        return

    def show_error():
        if not getattr(ref, "_close_application_started", False):
            messagebox.showerror(
                "Blender session error",
                message,
                parent=ref.main_window,
            )

    try:
        ref.main_window.after(0, show_error)
    except Exception as error:
        print(f"Could not show Blender session error: {error}", file=sys.stderr)


def _StopBlenderSessionMonitor(ref):
    monitor = getattr(ref, "_blender_session_monitor", None)
    if monitor is not None:
        monitor.Stop()
        ref._blender_session_monitor = None


def _CheckInBlenderFile(ref, artist, worker_path=None):
    repository = getattr(ref, "repository", None)
    if repository is None:
        raise RuntimeError("The Git metadata repository is not connected.")
    artist_state = repository.read_local().get("artists", {}).get(artist, {})
    filepath = artist_state.get("current_file")
    if not isinstance(filepath, str) or not filepath:
        raise RuntimeError(f"{artist!r} does not have a Blender file checked out.")
    repository.transact_checkin(uuid4().hex, artist, filepath)
    return True


def _RollbackBlenderCheckout(ref, artist, worker_path=None):
    _StopBlenderSessionMonitor(ref)
    repository = getattr(ref, "repository", None)
    if repository is None:
        return RuntimeError("The Git metadata repository is not connected.")
    try:
        state = repository.read()
        artists = state.get("artists", {})
        artist_state = artists.get(artist, {}) if isinstance(artists, dict) else {}
        filepath = (
            artist_state.get("current_file") if isinstance(artist_state, dict) else None
        )
        if not isinstance(filepath, str) or not filepath:
            return None
        repository.transact_release_checkout(
            uuid4().hex,
            artist,
            filepath,
            artist,
            "failed_open",
        )
    except Exception as error:
        return error
    return None


def _CheckoutAndOpenBlenderFile(
    ref,
    artist,
    filepath,
    worker_path=None,
    metadata=None,
):
    open_file = getattr(ref, "_checkout_and_launch", None)
    if not callable(open_file):
        raise RuntimeError("The Git-backed file-open handler is unavailable.")
    if artist != getattr(ref, "selected_who", None):
        raise RuntimeError("The selected artist does not match the checkout owner.")
    return open_file(str(filepath), metadata or {})


def _SchedulePendingBlenderFileCheckoutResult(
    ref,
    pending,
    checked_out,
    error,
):
    if getattr(ref, "_close_application_started", False):
        if checked_out:
            rollback_error = _RollbackPendingBlenderFileCheckout(ref, pending)
            if rollback_error is not None:
                print(
                    f"Failed to roll back pending Blender checkout: {rollback_error}",
                    file=sys.stderr,
                )
        return
    try:
        ref.main_window.after(
            0,
            lambda: _FinishPendingBlenderFileCheckout(
                ref,
                pending,
                checked_out,
                error,
            ),
        )
    except Exception as callback_error:
        print(
            f"Could not schedule pending Blender checkout callback: {callback_error}",
            file=sys.stderr,
        )
        _FinishPendingBlenderFileCheckout(
            ref,
            pending,
            checked_out,
            callback_error,
        )


def _RollbackPendingBlenderFileCheckout(ref, pending):
    repository = getattr(ref, "repository", None)
    artist = pending.get("artist")
    filepath = pending.get("filepath")
    if (
        repository is None
        or not isinstance(artist, str)
        or not isinstance(filepath, str)
    ):
        return None
    try:
        artists = repository.read().get("artists", {})
        artist_state = artists.get(artist, {}) if isinstance(artists, dict) else {}
        if (
            not isinstance(artist_state, dict)
            or artist_state.get("current_file") != filepath
        ):
            return None
        repository.transact_release_checkout(
            uuid4().hex,
            artist,
            filepath,
            artist,
            "failed_open",
        )
    except Exception as error:
        return error
    return None


def _FinishPendingBlenderFileCheckout(ref, pending, checked_out, error):
    reported_errors = []
    repository = getattr(ref, "repository", None)
    artist = pending.get("artist")
    filepath = pending.get("filepath")
    metadata = pending.get("metadata", {})
    if checked_out:
        if repository is None:
            reported_errors.append("The Git metadata repository is not connected.")
        else:
            try:
                repository.transact_checkout(
                    uuid4().hex,
                    artist,
                    str(filepath),
                    initial_metadata=(metadata if isinstance(metadata, dict) else {}),
                )
            except Exception as checkout_error:
                reported_errors.append(
                    f"Could not record the Blender checkout: {checkout_error}"
                )
                checked_out = False
    if not checked_out:
        rollback_error = _RollbackPendingBlenderFileCheckout(ref, pending)
        if rollback_error is not None:
            reported_errors.append(
                f"Could not release the Blender checkout: {rollback_error}"
            )

    ref._pending_blender_creation = None
    button = getattr(ref, "command_execute_button", None)
    if button is not None:
        Populators.update_command_execute_state(ref)
    refresh = getattr(ref, "refresh_git_state", None)
    if callable(refresh):
        refresh(show_errors=False)
    else:
        from gui.methods.MainLists import FossaUpdateMainFileLists

        FossaUpdateMainFileLists(ref, schedule=False)
    if not checked_out and error is None:
        error = RuntimeError(
            "The new Blender file could not be checked out; it may already "
            "be in use or the Git repository may be unavailable."
        )
    if error is not None:
        reported_errors.append(str(error))
    if reported_errors:
        messagebox.showerror(
            "Could not check out Blender file",
            "\n\n".join(reported_errors),
            parent=ref.main_window,
        )


def _BlenderFileMetadata(blender_file, project):
    return {
        "project_id": project.id,
        "project_name": project.name,
        "project_directory": str(Path(project.directory_path).expanduser().resolve()),
        "scene": blender_file.scene or "",
        "shot": blender_file.shot or "",
        "character": blender_file.character or "",
        "prop": blender_file.prop or "",
        "setting": blender_file.setting or "",
        "version": blender_file.version,
        "action": blender_file.action,
        "status": blender_file.status.value,
        "checklist": dict(blender_file.checklist),
        "ssot_promotion_approvals": 0,
    }
