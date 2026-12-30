"""Git metadata refresh and approval workflows."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tkinter as tk
from tkinter import messagebox, ttk
from uuid import uuid4

from db.git_metadata_prototype import GitMetadataError
from gui.methods.CreatorsChecklists import CreatorsChecklists
from gui.methods.CreatorsProjects import CreatorsProjects
from gui.methods.Populators import Populators


class GitStateMethods:
    CHECKOUT_REMINDER_AGE = timedelta(hours=12)

    @staticmethod
    def fossa_update_required(state, current_version, current_artist=None):
        if (
            not isinstance(current_version, int)
            or isinstance(current_version, bool)
            or current_version <= 0
        ):
            raise ValueError("Fossa version must be a positive integer")
        artists = state.get("artists", {})
        if not isinstance(artists, dict):
            raise GitMetadataError("Artists metadata must be a JSON object")
        ahead = 0
        for artist, artist_state in artists.items():
            if not isinstance(artist_state, dict):
                raise GitMetadataError(
                    f"Artist state for {artist!r} must be a JSON object"
                )
            if "fossa_version" not in artist_state:
                continue
            version = artist_state["fossa_version"]
            if not isinstance(version, int) or isinstance(version, bool):
                raise GitMetadataError(
                    f"Fossa version for {artist!r} must be an integer"
                )
            if artist != current_artist and version > current_version:
                ahead += 1
        return ahead >= 2

    def _publish_fossa_version(self, state):
        artist = self.selected_who
        if not artist:
            return
        artists = state.setdefault("artists", {})
        if not isinstance(artists, dict):
            raise GitMetadataError("Artists metadata must be a JSON object")
        artist_state = artists.get(artist, {})
        if not isinstance(artist_state, dict):
            raise GitMetadataError(f"Artist state for {artist!r} must be a JSON object")
        version = self.FOSSA_VERSION
        if artist_state.get("fossa_version") == version:
            return
        self.repository.transact_publish_fossa_version(
            uuid4().hex,
            artist,
            version,
        )
        artists.setdefault(artist, {})["fossa_version"] = version

    @staticmethod
    def stale_checkout_items(state, artist, now=None):
        if not artist:
            return []
        now = now or datetime.now(timezone.utc)
        artists = state.get("artists", {})
        artist_state = artists.get(artist) if isinstance(artists, dict) else None
        if not isinstance(artist_state, dict):
            return []
        filepath = artist_state.get("current_file")
        timestamps = artist_state.get("recent_file_opened_at", {})
        opened_at = timestamps.get(filepath) if isinstance(timestamps, dict) else None
        if (
            not isinstance(filepath, str)
            or not filepath
            or not isinstance(opened_at, str)
        ):
            return []
        try:
            opened_at = datetime.fromisoformat(opened_at)
        except ValueError:
            return []
        if opened_at.tzinfo is None:
            opened_at = opened_at.replace(tzinfo=timezone.utc)
        if (
            now - opened_at.astimezone(timezone.utc)
            <= GitStateMethods.CHECKOUT_REMINDER_AGE
        ):
            return []
        return [(artist, filepath, opened_at.isoformat())]

    def refresh_git_state(self, show_errors=True, check_approvals=True, read=None):
        if self.repository is None:
            return
        try:
            state = (read or self.repository.read)()
        except (GitMetadataError, OSError, ValueError) as error:
            self.git_status_var.set("Git connection failure")
            self.git_status_message_var.set(f"Refresh failed: {error}")
            if show_errors:
                self._update_status_bar()
            return
        try:
            if self.fossa_update_required(
                state,
                self.FOSSA_VERSION,
                self.selected_who,
            ):
                self.git_status_var.set("Fossa update required")
                self.git_status_message_var.set(
                    "You must update to the latest version!"
                )
                self._update_status_bar()
                messagebox.showerror(
                    "Fossa update required",
                    "You must update to the latest version!",
                    parent=self.main_window,
                )
                self._close()
                return
            self._publish_fossa_version(state)
        except (GitMetadataError, OSError, ValueError) as error:
            self.git_status_var.set("Fossa version could not be published")
            self.git_status_message_var.set(str(error))
            if show_errors:
                messagebox.showerror(
                    "Could not publish Fossa version",
                    str(error),
                    parent=self.main_window,
                )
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
        self._clear_resolved_project_drafts(projects)
        self._state = state
        CreatorsChecklists.refresh_editor(self)
        Populators.populate_project_listbox(self, project_models)
        current, all_files, recent = Populators.git_file_rows(
            self.selected_notes_emoji,
            state,
            self.show_checklist_percentages_var.get(),
            state.get("checklists"),
        )

        recent = self.sort_and_filter_recent_files(recent)

        Populators.populate_current_files_table(self, current)
        Populators.populate_locks_treeview(self, all_files)
        Populators.populate_recent_files_treeview(self, recent)
        self._all_file_selected()
        self.git_status_var.set("Git metadata connected")
        unresolved = sum(
            bool(row.get("metadata", {}).get("project_resolution_error"))
            for row in all_files
        )
        message = f"Connected to {self.git_url_var.get().strip()}."
        if unresolved:
            message += (
                f" {unresolved} file(s) have an unidentified or ambiguous project; "
                "select a file to see details."
            )
        self.git_status_message_var.set(message)
        self._update_status_bar()
        self._check_stale_checkout()
        if check_approvals:
            self._check_project_approvals()
            self._check_checklist_approvals()
        self._update_file_buttons()
        self._check_scheduled_pending_approvals()

    def _clear_resolved_project_drafts(self, projects):
        for project_id, project in projects.items():
            if not isinstance(project, dict):
                continue
            try:
                draft = self.get_project_structure_draft(project_id)
                if not isinstance(draft, dict) or draft.get("state") != "pending":
                    continue
                request_id = draft.get("request_id")
                pending = project.get("pending_change")
                pending_request_id = (
                    pending.get("request_id")
                    if isinstance(pending, dict) and pending.get("status") == "pending"
                    else None
                )
                if request_id and request_id == pending_request_id:
                    continue
                self.clear_project_structure_draft(project_id)
            except (OSError, ValueError) as error:
                print(
                    f"Could not clear resolved project draft {project_id!r}: {error}",
                    file=sys.stderr,
                )

    def sort_and_filter_recent_files(self, recent_files):
        # Sort recent files by opened_at timestamp (most recent first) and filter to the 8 most recent files
        sorted_recent_files = sorted(
            recent_files, key=lambda row: row["values"][2], reverse=True
        )
        return sorted_recent_files[:8]

    def _toggle_checklist_percentage_display(self):
        enabled = bool(self.show_checklist_percentages_var.get())
        try:
            self.save_checklist_percentage_preference(enabled)
        except (OSError, ValueError) as error:
            self.show_checklist_percentages_var.set(not enabled)
            messagebox.showerror(
                "Could not save Appearance preference",
                str(error),
                parent=self.main_window,
            )
            return
        self.refresh_git_state(show_errors=False, check_approvals=False)

    def _check_scheduled_pending_approvals(self):
        if not self.selected_who or not self.pending_approval_is_due():
            return
        self._show_pending_approvals()

    def _check_stale_checkout(self):
        if getattr(self, "_stale_checkout_dialog_open", False):
            return
        items = self.stale_checkout_items(self._state, self.selected_who)
        if not items:
            return
        shown = getattr(self, "_shown_stale_checkout_prompts", None)
        if shown is None:
            shown = self._shown_stale_checkout_prompts = set()
        artist, filepath, opened_at = items[0]
        key = (artist, filepath, opened_at)
        if key in shown:
            return
        shown.add(key)

        popup = tk.Toplevel(self.main_window)
        popup.title("Checkout reminder")
        popup.transient(self.main_window)
        popup.resizable(False, False)
        self._stale_checkout_dialog_open = True
        body = ttk.Frame(popup, padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(
            body,
            text=(
                f"{Path(filepath).name} has been checked out for more "
                "than 12 hours. Are you still working on this file?"
            ),
            wraplength=380,
            justify="left",
        ).pack(anchor="w", pady=(0, 14))
        buttons = ttk.Frame(body)
        buttons.pack(fill="x")

        def keep_open():
            self._stale_checkout_dialog_open = False
            popup.destroy()

        ttk.Button(
            buttons,
            text="OK",
            command=keep_open,
        ).pack(side="left", expand=True, fill="x")
        popup.protocol("WM_DELETE_WINDOW", keep_open)

    def _check_project_approvals(self):
        if self.repository is None or self.selected_who is None:
            return
        projects = self._state.get("projects", {})
        if not isinstance(projects, dict):
            return
        for project_id, project in projects.items():
            pending = (
                project.get("pending_change") if isinstance(project, dict) else None
            )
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

    def _check_checklist_approvals(self):
        if (
            self.repository is None
            or self.selected_who is None
            or getattr(self, "_approval_dialog_open", False)
        ):
            return
        pending = self._state.get("pending_checklist_change")
        if not isinstance(pending, dict) or pending.get("status") != "pending":
            return
        request_id = str(pending.get("request_id", ""))
        if (
            not request_id
            or request_id in self._shown_approval_requests
            or pending.get("requester") == self.selected_who
            or self.selected_who in pending.get("approvals", [])
            or self.selected_who in pending.get("rejections", [])
        ):
            return
        self._shown_approval_requests.add(request_id)
        self._approval_dialog_open = True

        def decide(approved):
            try:
                operation_id = uuid4().hex
                if approved:
                    self.repository.transact_approve_checklist_change(
                        operation_id,
                        request_id,
                        self.selected_who,
                    )
                else:
                    self.repository.transact_reject_checklist_change(
                        operation_id,
                        request_id,
                        self.selected_who,
                    )
            except (GitMetadataError, OSError, ValueError) as error:
                messagebox.showerror(
                    "Could not record checklist decision",
                    str(error),
                    parent=self.main_window,
                )
                self._shown_approval_requests.discard(request_id)
                return False
            self._approval_dialog_open = False
            self._shown_approval_requests.discard(request_id)
            self.refresh_git_state(show_errors=False)
            return True

        def dismiss():
            self._approval_dialog_open = False
            self._shown_approval_requests.discard(request_id)

        CreatorsChecklists.show_approval_dialog(
            self,
            pending,
            decide,
            on_close=dismiss,
        )
