"""File checkout and SSOT approval actions for the Git-backed GUI."""

from pathlib import Path
import sqlite3
import tkinter as tk
from tkinter import messagebox, ttk
import time
from uuid import uuid4

from db.git_metadata_prototype import GitMetadataError
from gui.objects.BlenderFile import infer_file_metadata


class GitFileMethods:
    def _update_file_buttons(self):
        selection = self.locks_treeview.selection()
        selected = bool(selection)
        filepath = (
            self.all_files_paths.get(selection[0])
            if selected
            else None
        )
        current_artist_state = self._state.get("artists", {}).get(
            self.selected_who,
            {},
        )
        already_open = (
            isinstance(current_artist_state, dict)
            and current_artist_state.get("current_file") == filepath
        )
        opening = any(
            request.get("filepath") == filepath
            for request in getattr(self, "_open_file_commands", {}).values()
        )
        blender_path = self.blender_file_path_variable.get().strip()
        self.open_file_button.configure(
            state=(
                "normal"
                if filepath
                and self.repository
                and blender_path
                and not already_open
                and not opening
                else "disabled"
            )
        )
        self.view_ssot_checklist_button.configure(
            state="normal" if selected else "disabled"
        )
        metadata = (
            self.all_files_metadata.get(selection[0], {})
            if selected
            else {}
        )
        if not isinstance(metadata, dict):
            metadata = {}
        unlock_button_text = "Request SSOT Approval"
        unlock_button_state = "disabled"
        promotion = metadata.get("ssot_promotion_pending")
        if isinstance(promotion, dict):
            if promotion.get("approved_by") == self.selected_who:
                unlock_button_text = "Create SSOT Copy"
                unlock_button_state = "normal" if blender_path else "disabled"
            else:
                unlock_button_text = "SSOT Copy Pending"
        elif metadata.get("unlock_requested"):
            unlock_button_text = "Review SSOT Request"
            approvals = metadata.get("unlock_approval_names", [])
            rejections = metadata.get("unlock_rejection_names", [])
            if (
                self.selected_who
                and self.selected_who != metadata.get("unlock_requested_by")
                and isinstance(approvals, list)
                and isinstance(rejections, list)
                and self.selected_who not in approvals
                and self.selected_who not in rejections
            ):
                unlock_button_state = "normal"
        else:
            checklist = metadata.get("checklist", {})
            checklist_complete = (
                isinstance(checklist, dict)
                and bool(checklist)
                and all(value is True for value in checklist.values())
            )
            if (
                filepath
                and self.repository
                and self.selected_who
                and metadata.get("checked_out_by")
                in (None, "", self.selected_who)
                and checklist_complete
                and str(metadata.get("status", "wip")).casefold() != "ssot"
            ):
                unlock_button_state = "normal"
        self.request_unlock_ssot_button.configure(
            text=unlock_button_text,
            state=unlock_button_state,
        )

    def _checkout_and_launch(self, filepath, metadata=None):
        if self.repository is None or not self.selected_who:
            messagebox.showerror(
                "Git is not connected",
                "Connect to the Git metadata repository in Settings first.",
                parent=self.main_window,
            )
            return
        if any(
            request.get("filepath") == filepath
            for request in self._open_file_commands.values()
        ):
            messagebox.showinfo(
                "Blender file is already opening",
                "Wait for the current open request to finish.",
                parent=self.main_window,
            )
            return
        artists = self._state.get("artists", {})
        current_artist_state = (
            artists.get(self.selected_who, {})
            if isinstance(artists, dict)
            else {}
        )
        if (
            isinstance(current_artist_state, dict)
            and current_artist_state.get("current_file") == filepath
        ):
            messagebox.showinfo(
                "File already checked out",
                "This file is already checked out by your artist identity.",
                parent=self.main_window,
            )
            return
        request_id = uuid4().hex
        reserved = False
        bridge = None
        command_id = None
        try:
            self.repository.transact_checkout(
                request_id,
                self.selected_who,
                filepath,
                initial_metadata=infer_file_metadata(filepath),
            )
            reserved = True
            bridge = self._ensure_local_bridge()
            command_id = bridge.enqueue_blender_command(
                "open_file",
                {"filepath": filepath},
            )
            self._open_file_commands[command_id] = {
                "artist": self.selected_who,
                "filepath": filepath,
            }
            self._update_file_buttons()
            self._launch_blender_command(command_id)
        except (
            GitMetadataError,
            OSError,
            RuntimeError,
            sqlite3.Error,
            ValueError,
        ) as error:
            message = str(error)
            if command_id is not None and bridge is not None:
                try:
                    bridge.fail_queued_blender_command(command_id, error)
                except (OSError, RuntimeError, sqlite3.Error, ValueError) as bridge_error:
                    message += (
                        "\nThe Blender command could not be canceled: "
                        f"{bridge_error}"
                    )
                self._open_file_commands.pop(command_id, None)
            if reserved:
                try:
                    self.repository.transact_release_checkout(
                        uuid4().hex,
                        self.selected_who,
                        filepath,
                        self.selected_who,
                        "failed_open",
                    )
                except (GitMetadataError, OSError, ValueError) as rollback_error:
                    message += (
                        "\nThe checkout reservation could not be released: "
                        f"{rollback_error}"
                    )
                self.refresh_git_state(show_errors=False)
            messagebox.showerror(
                "Could not open Blender file",
                message,
                parent=self.main_window,
            )
            return
        self.git_status_message_var.set(f"Reserved checkout for {Path(filepath).name}.")
        self.refresh_git_state(show_errors=False)
        self._poll_blender_command(command_id, time.monotonic())

    def _open_selected_all_file(self):
        selection = self.locks_treeview.selection()
        if selection:
            self._checkout_and_launch(
                self.all_files_paths.get(selection[0], ""),
                self.all_files_metadata.get(selection[0], {}),
            )

    def _open_selected_recent_file(self):
        selection = self.recent_files_treeview.selection()
        if selection:
            self._checkout_and_launch(
                self.recent_file_paths.get(selection[0], ""),
                self.recent_file_metadata.get(selection[0], {}),
            )

    def _recent_file_selected(self, _event=None):
        self.open_recent_file_button.configure(
            state=(
                "normal"
                if self.recent_files_treeview.selection() and self.repository
                else "disabled"
            )
        )
        selection = self.recent_files_treeview.selection()
        if selection:
            metadata = self.recent_file_metadata.get(selection[0], {})
            notes = metadata.get("notes", "") if isinstance(metadata, dict) else ""
            self.recent_files_notes_text.configure(state="normal")
            self.recent_files_notes_text.delete("1.0", tk.END)
            self.recent_files_notes_text.insert("1.0", str(notes))
            self.recent_files_notes_text.configure(state="disabled")

    def _show_selected_file_metadata(self):
        selection = self.locks_treeview.selection()
        if not selection:
            return
        filepath = self.all_files_paths.get(selection[0], "")
        metadata = self.all_files_metadata.get(selection[0], {})
        if not isinstance(metadata, dict):
            metadata = {}
        popup = tk.Toplevel(self.main_window)
        popup.title(f"File metadata - {Path(filepath).name}")
        popup.geometry("560x620")
        popup.transient(self.main_window)
        body = ttk.Frame(popup, padding=10)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=filepath, wraplength=520).pack(anchor="w", pady=(0, 8))
        for label, key in (
            ("Project", "project_name"),
            ("Action", "action"),
            ("Scene", "scene"),
            ("Shot", "shot"),
            ("Character", "character"),
            ("Prop", "prop"),
            ("Setting", "setting"),
            ("Version", "version"),
            ("Status", "status"),
        ):
            value = metadata.get(key)
            if value is not None and str(value).strip():
                ttk.Label(body, text=f"{label}: {value}").pack(anchor="w")
        approvals = metadata.get("unlock_approval_names", [])
        if not isinstance(approvals, list):
            approvals = []
        approvals = [name for name in approvals if isinstance(name, str)]
        if (
            metadata.get("unlock_requested")
            or metadata.get("unlock_ssot_ready")
            or str(metadata.get("status", "")).casefold() == "ssot"
        ):
            ttk.Label(
                body,
                text=f"SSOT approvals: {len(approvals)}/2",
            ).pack(anchor="w")
        checklist = metadata.get("checklist", {})
        if isinstance(checklist, dict):
            for label, checked in checklist.items():
                ttk.Label(
                    body,
                    text=f"{'✓' if checked is True else '□'} {label}",
                ).pack(anchor="w")
        notes = tk.Text(body, height=6, wrap="word")
        notes.pack(fill="both", expand=True, pady=(8, 0))
        notes.insert("1.0", str(metadata.get("notes", "")))
        notes.configure(state="disabled")

    def _request_unlock(self):
        selection = self.locks_treeview.selection()
        if not selection:
            return
        filepath = self.all_files_paths.get(selection[0])
        metadata = self.all_files_metadata.get(selection[0], {})
        if not filepath or self.repository is None or not self.selected_who:
            messagebox.showerror(
                "SSOT transition unavailable",
                "Select a file and connect to Git with an artist identity.",
                parent=self.main_window,
            )
            return
        promotion = metadata.get("ssot_promotion_pending")
        if isinstance(promotion, dict):
            if promotion.get("approved_by") == self.selected_who:
                self._start_ssot_copy(promotion)
            return
        if metadata.get("unlock_requested"):
            self._show_ssot_unlock_review(filepath, metadata)
            return
        try:
            self.repository.transact_request_ssot_unlock(
                uuid4().hex,
                self.selected_who,
                filepath,
            )
        except (GitMetadataError, OSError, ValueError) as error:
            messagebox.showerror(
                "Could not request SSOT approval",
                str(error),
                parent=self.main_window,
            )
            return
        self.refresh_git_state(show_errors=False)
        messagebox.showinfo(
            "SSOT approval requested",
            "Two distinct approvals are required. The WIP file remains unchanged.",
            parent=self.main_window,
        )

    def _show_ssot_unlock_review(self, filepath, metadata):
        approvals = metadata.get("unlock_approval_names", [])
        rejections = metadata.get("unlock_rejection_names", [])
        if not isinstance(approvals, list):
            approvals = []
        if not isinstance(rejections, list):
            rejections = []
        approvals = [name for name in approvals if isinstance(name, str)]
        rejections = [name for name in rejections if isinstance(name, str)]
        popup = tk.Toplevel(self.main_window)
        popup.title("SSOT Unlock Approval")
        popup.transient(self.main_window)
        popup.geometry("560x260")
        body = ttk.Frame(popup, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=filepath, wraplength=520).pack(anchor="w")
        ttk.Label(
            body,
            text=(
                f"Requested by {metadata.get('unlock_requested_by', 'unknown')} "
                f"at {metadata.get('unlock_requested_at', 'unknown')}"
            ),
        ).pack(anchor="w", pady=(8, 0))
        ttk.Label(
            body,
            text=f"Approvals: {len(approvals)}/2 ({', '.join(approvals) or 'none'})",
        ).pack(anchor="w", pady=(8, 0))
        ttk.Label(
            body,
            text=f"Rejections: {', '.join(rejections) or 'none'}",
        ).pack(anchor="w", pady=(4, 0))

        def decide(approved):
            try:
                if approved:
                    result = self.repository.transact_approve_ssot_unlock(
                        uuid4().hex,
                        filepath,
                        self.selected_who,
                    )
                else:
                    self.repository.transact_reject_ssot_unlock(
                        uuid4().hex,
                        filepath,
                        self.selected_who,
                    )
                    result = None
            except (GitMetadataError, OSError, ValueError) as error:
                messagebox.showerror(
                    "Could not record SSOT decision",
                    str(error),
                    parent=popup,
                )
                return
            popup.destroy()
            self.refresh_git_state(show_errors=False)
            if result and result.get("promotion"):
                self._start_ssot_copy(result["promotion"])
            elif approved:
                messagebox.showinfo(
                    "SSOT approval recorded",
                    f"Approval recorded ({result['approval_count']}/2).",
                    parent=self.main_window,
                )
            else:
                messagebox.showinfo(
                    "SSOT request rejected",
                    "The WIP file was not changed.",
                    parent=self.main_window,
                )

        buttons = ttk.Frame(body)
        buttons.pack(fill="x", side="bottom", pady=(12, 0))
        ttk.Button(
            buttons,
            text="Reject",
            command=lambda: decide(False),
            style="Reject.TButton",
        ).pack(side="right", padx=(5, 0))
        ttk.Button(
            buttons,
            text="Approve",
            command=lambda: decide(True),
            style="Approve.TButton",
        ).pack(side="right")

    def _start_ssot_copy(self, promotion):
        if self.repository is None:
            return
        promotion_id = promotion.get("promotion_id")
        source = promotion.get("source_filepath")
        target = promotion.get("target_filepath")
        if not all(
            isinstance(value, str) and value
            for value in (promotion_id, source, target)
        ):
            messagebox.showerror(
                "Invalid SSOT promotion",
                "The pending SSOT promotion metadata is incomplete.",
                parent=self.main_window,
            )
            return
        if not self.blender_file_path_variable.get().strip():
            messagebox.showerror(
                "Blender is not configured",
                "Set the Blender executable in Settings before creating the SSOT copy.",
                parent=self.main_window,
            )
            return
        if any(
            item.get("promotion_id") == promotion_id
            for item in self._ssot_copy_commands.values()
        ):
            return
        bridge = None
        command_id = None
        try:
            bridge = self._ensure_local_bridge()
            command_id = bridge.enqueue_blender_command(
                "create_ssot_copy",
                {
                    "source_filepath": source,
                    "target_filepath": target,
                    "promotion_id": promotion_id,
                },
            )
            self._ssot_copy_commands[command_id] = dict(promotion)
            self._launch_blender_command(command_id)
        except (OSError, RuntimeError, sqlite3.Error, ValueError) as error:
            if command_id is not None and bridge is not None:
                try:
                    bridge.fail_queued_blender_command(command_id, error)
                except (OSError, RuntimeError, sqlite3.Error, ValueError) as bridge_error:
                    error = RuntimeError(f"{error}; could not cancel command: {bridge_error}")
            if command_id is not None:
                self._ssot_copy_commands.pop(command_id, None)
            messagebox.showerror(
                "Could not launch Blender for SSOT copy",
                str(error),
                parent=self.main_window,
            )
            return
        self._update_command_status(
            f"Blender is creating the SSOT copy {Path(target).name}."
        )
        self._poll_blender_command(command_id, time.monotonic())
