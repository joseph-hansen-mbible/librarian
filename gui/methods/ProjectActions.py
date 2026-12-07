from tkinter import messagebox
from uuid import uuid4

from db.git_metadata_prototype import GitMetadataError


def FossaUpdateProjects(ref, schedule):
    refresh = getattr(ref, "refresh_git_state", None)
    if callable(refresh):
        refresh(show_errors=False)
    if schedule and not getattr(ref, "_close_application_started", False):
        ref.projects_timer = ref.main_window.after(
            5_000, lambda: FossaUpdateProjects(ref, schedule=True)
        )


def FossaCheckProjectApprovals(ref, schedule):
    check_approvals = getattr(ref, "_check_project_approvals", None)
    if callable(check_approvals):
        check_approvals()
    else:
        refresh = getattr(ref, "refresh_git_state", None)
        if callable(refresh):
            refresh(show_errors=False, check_approvals=True)

    if schedule and not getattr(ref, "_close_application_started", False):
        ref.approval_poll_timer = ref.main_window.after(
            20_000, lambda: FossaCheckProjectApprovals(ref, schedule=True)
        )


def FossaResolveProjectApproval(ref, change, approved):
    repository = getattr(ref, "repository", None)
    reviewer = getattr(ref, "selected_who", None)
    project_id = change.get("project_id") if isinstance(change, dict) else None
    if repository is None or not reviewer or not project_id:
        messagebox.showerror(
            "Could not resolve project change",
            "Connect to Git and select an artist identity first.",
            parent=ref.main_window,
        )
        return False
    try:
        if approved:
            repository.transact_approval(
                uuid4().hex,
                project_id,
                reviewer,
            )
        else:
            repository.transact_rejection(
                uuid4().hex,
                project_id,
                reviewer,
            )
    except (GitMetadataError, OSError, ValueError) as error:
        messagebox.showerror(
            "Could not resolve project change",
            str(error),
            parent=ref.main_window,
        )
        return False

    refresh = getattr(ref, "refresh_git_state", None)
    if callable(refresh):
        refresh(show_errors=False, check_approvals=False)
    return True
