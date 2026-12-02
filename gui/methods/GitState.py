"""Git metadata refresh and approval workflows."""

from tkinter import messagebox
from uuid import uuid4

from db.git_metadata_prototype import GitMetadataError
from gui.methods.CreatorsProjects import CreatorsProjects
from gui.methods.Populators import Populators


class GitStateMethods:
    def refresh_git_state(self, show_errors=True, check_approvals=True):
        if self.repository is None:
            return
        try:
            state = self.repository.read()
        except (GitMetadataError, OSError, ValueError) as error:
            self.git_status_var.set("Git connection failure")
            self.git_status_message_var.set(f"Refresh failed: {error}")
            if show_errors:
                self._update_status_bar()
            return
        projects = state.get("projects", {})
        if not isinstance(projects, dict):
            error = GitMetadataError("Projects metadata must be a JSON object")
            self.git_status_var.set("Invalid project metadata")
            self.git_status_message_var.set(str(error))
            if show_errors:
                messagebox.showerror(
                    "Invalid project metadata",
                    str(error),
                    parent=self.main_window,
                )
            return
        try:
            project_models = []
            for project_id, record in sorted(projects.items()):
                try:
                    project_models.append(
                        Populators.project_from_git_record(project_id, record)
                    )
                except (TypeError, ValueError) as error:
                    raise ValueError(
                        f"Invalid project {project_id!r}: {error}"
                    ) from error
        except ValueError as error:
            self.git_status_var.set("Invalid project metadata")
            self.git_status_message_var.set(str(error))
            if show_errors:
                messagebox.showerror(
                    "Invalid project metadata",
                    str(error),
                    parent=self.main_window,
                )
            return
        self._state = state
        Populators.populate_project_listbox(self, project_models)
        current, all_files, recent = Populators.git_file_rows(state)
        Populators.populate_current_files_table(self, current)
        Populators.populate_locks_treeview(self, all_files)
        Populators.populate_recent_files_treeview(self, recent)
        self.git_status_var.set("Git metadata connected")
        self.git_status_message_var.set(
            f"Connected to {self.git_url_var.get().strip()}."
        )
        self._update_status_bar()
        if check_approvals:
            self._check_project_approvals()
        self._update_file_buttons()

    def _check_project_approvals(self):
        if self.repository is None or self.selected_who is None:
            return
        projects = self._state.get("projects", {})
        if not isinstance(projects, dict):
            return
        for project_id, project in projects.items():
            pending = project.get("pending_change") if isinstance(project, dict) else None
            if not isinstance(pending, dict) or pending.get("status") != "pending":
                continue
            request_id = str(pending.get("request_id", ""))
            if (
                not request_id
                or request_id in self._shown_approval_requests
                or pending.get("requester") == self.selected_who
                or self.selected_who in pending.get("approvals", [])
                or self.selected_who in pending.get("rejections", [])
            ):
                continue
            self._shown_approval_requests.add(request_id)
            self._approval_dialog_open = True
            change = {
                "project_name": project.get("name", project_id),
                "requester": pending.get("requester", "Unknown"),
                "approvals": pending.get("approvals", []),
                "rejections": pending.get("rejections", []),
                "required_approvals": pending.get("required_approvals", 2),
                "current": pending.get("base_structure", {}),
                "proposed": pending.get("proposed_structure", {}),
            }

            def decide(approved, project_id=project_id, request_id=request_id):
                try:
                    operation_id = uuid4().hex
                    if approved:
                        self.repository.transact_approval(
                            operation_id,
                            project_id,
                            self.selected_who,
                        )
                    else:
                        self.repository.transact_rejection(
                            operation_id,
                            project_id,
                            self.selected_who,
                        )
                except (GitMetadataError, OSError, ValueError) as error:
                    messagebox.showerror(
                        "Could not record decision",
                        str(error),
                        parent=self.main_window,
                    )
                    self._shown_approval_requests.discard(request_id)
                    return False
                self._approval_dialog_open = False
                self._shown_approval_requests.discard(request_id)
                self.refresh_git_state(show_errors=False)
                return True

            def dismiss(request_id=request_id):
                self._approval_dialog_open = False
                self._shown_approval_requests.discard(request_id)

            CreatorsProjects.show_project_change_approval_dialog(
                self,
                change,
                decide,
                on_close=dismiss,
            )
            return
