"""File checkout and SSOT approval actions for the Git-backed GUI."""

from pathlib import Path
from queue import Empty, Queue
import re
import shutil
import sqlite3
import stat
from threading import Thread
import tkinter as tk
from tkinter import messagebox, ttk
import time
from uuid import uuid4

from db.git_metadata_prototype import (
    GitMetadataConflict,
    GitMetadataError,
    GitMetadataRepository,
)
from gui.objects.BlenderFile import infer_file_metadata, reconcile_file_checklist


class GitFileMethods:
    INCREMENTAL_FILENAME = re.compile(
        r"^(?P<prefix>.+_)(?P<version>\d+)(?P<suffix>\.blend)$",
        re.IGNORECASE,
    )

    @staticmethod
    def _pending_ssot_promotion_for_artist(metadata, selected_who):
        if not isinstance(metadata, dict) or not selected_who:
            return None
        promotion = metadata.get("ssot_promotion_pending")
        if not isinstance(promotion, dict):
            return None
        approvals = metadata.get("ssot_promotion_approval_names", [])
        if not isinstance(approvals, list):
            approvals = []
        approval_count = metadata.get("ssot_promotion_approvals", len(approvals))
        if not isinstance(approval_count, int) or isinstance(approval_count, bool):
            approval_count = sum(
                1 for name in approvals if isinstance(name, str)
            )
        if approval_count >= 2:
            return promotion
        requester = metadata.get("ssot_promotion_requested_by")
        if selected_who == requester or promotion.get("approved_by") == selected_who:
            return promotion
        return None

    @staticmethod
    def _can_start_pending_ssot_copy(metadata, selected_who):
        return (
            GitFileMethods._pending_ssot_promotion_for_artist(metadata, selected_who)
            is not None
        )

    def _resume_pending_ssot_copies(self):
        if self.repository is None or not self.selected_who or not isinstance(self._state, dict):
            return
        files = self._state.get("files", {})
        if not isinstance(files, dict):
            return
        pending = []
        for filepath, metadata in sorted(
            files.items(),
            key=lambda item: str(item[0]).casefold(),
        ):
            if not isinstance(filepath, str) or not isinstance(metadata, dict):
                continue
            promotion = metadata.get("ssot_promotion_pending")
            if not isinstance(promotion, dict):
                continue
            if not self._can_start_pending_ssot_copy(metadata, self.selected_who):
                continue
            if any(
                item.get("promotion_id") == promotion.get("promotion_id")
                for item in self._ssot_copy_commands.values()
            ):
                continue
            pending.append((filepath, promotion))
        if not pending:
            return
        popup = tk.Toplevel(self.main_window)
        popup.title("Resume Pending SSOT Copies")
        popup.geometry("760x380")
        popup.minsize(580, 280)
        popup.transient(self.main_window)
        body = ttk.Frame(popup, padding=10)
        body.pack(fill="both", expand=True)
        ttk.Label(
            body,
            text=(
                "Resume a pending SSOT promotion only when the approval state is ready. "
                "This does not change metadata or approval results; it only starts the pending copy."
            ),
            wraplength=720,
            justify="left",
        ).pack(fill="x", pady=(0, 8))
        tree = ttk.Treeview(
            body,
            columns=("wip", "ssot", "state"),
            show="headings",
            selectmode="browse",
        )
        tree.heading("wip", text="WIP File")
        tree.heading("ssot", text="SSOT Target")
        tree.heading("state", text="State")
        tree.column("wip", width=260, stretch=True)
        tree.column("ssot", width=260, stretch=True)
        tree.column("state", width=150, stretch=False)
        scrollbar = ttk.Scrollbar(
            body,
            orient="vertical",
            command=tree.yview,
        )
        tree.configure(yscrollcommand=scrollbar.set)
        tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        pending_by_item = {}
        for filepath, promotion in pending:
            target_filepath = promotion.get("target_filepath")
            if not isinstance(target_filepath, str):
                target_filepath = "Unknown SSOT target"
            item_id = str(len(pending_by_item))
            tree.insert(
                "",
                "end",
                iid=item_id,
                values=(filepath, target_filepath, "Ready to resume"),
            )
            pending_by_item[item_id] = {
                "filepath": filepath,
                "promotion": promotion,
            }
        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(8, 0))
        resume_button = ttk.Button(buttons, text="Resume Selected", state="disabled")
        resume_button.pack(side="left")
        ttk.Button(buttons, text="Close", command=popup.destroy).pack(side="right")

        def update_selection(_event=None):
            selected = tree.selection()
            can_resume = bool(
                selected and pending_by_item.get(selected[0], {}).get("promotion")
            )
            resume_button.configure(state="normal" if can_resume else "disabled")

        tree.bind("<<TreeviewSelect>>", update_selection)

        def resume_selected():
            selected = tree.selection()
            if not selected:
                return
            item = pending_by_item.get(selected[0])
            if not isinstance(item, dict):
                return
            promotion = item["promotion"]
            if not isinstance(promotion, dict):
                return
            popup.destroy()
            self._start_ssot_copy(promotion)

        resume_button.configure(command=resume_selected)
        tree.selection_set(tree.get_children()[0])
        update_selection()

    def _maybe_auto_start_pending_ssot_copy(self, filepath, metadata=None):
        if self.repository is None or not self.selected_who or not filepath:
            return False
        if metadata is None:
            files = self._state.get("files", {}) if isinstance(self._state, dict) else {}
            metadata = files.get(filepath, {}) if isinstance(files, dict) else {}
        if not isinstance(metadata, dict):
            return False
        promotion = metadata.get("ssot_promotion_pending")
        if not isinstance(promotion, dict):
            return False
        if not self._can_start_pending_ssot_copy(metadata, self.selected_who):
            return False
        if any(
            item.get("promotion_id") == promotion.get("promotion_id")
            for item in self._ssot_copy_commands.values()
        ):
            return False
        self._start_ssot_copy(promotion)
        return True
    INCREMENTAL_METADATA_FIELDS = (
        "project_id",
        "project_name",
        "project_code",
        "action",
        "scene",
        "shot",
        "character",
        "prop",
        "setting",
        "status",
        "checklist",
        "notes",
    )

    @staticmethod
    def discover_deleted_file_paths(state, network_root):
        if not isinstance(network_root, str) or not network_root.strip():
            raise ValueError("Configure the network drive before scanning")
        root = Path(network_root).expanduser().resolve()
        if not root.is_dir():
            raise FileNotFoundError(f"Network drive is unavailable: {root}")

        files = state.get("files", {})
        artists = state.get("artists", {})
        if not isinstance(files, dict) or not isinstance(artists, dict):
            raise ValueError("File and artist metadata must be JSON objects")
        current_paths = {
            artist_state.get("current_file")
            for artist_state in artists.values()
            if isinstance(artist_state, dict)
            and isinstance(artist_state.get("current_file"), str)
        }
        known_paths = set(files)
        for artist_state in artists.values():
            if not isinstance(artist_state, dict):
                continue
            recent = artist_state.get("recent_files", [])
            if isinstance(recent, list):
                known_paths.update(
                    filepath
                    for filepath in recent
                    if isinstance(filepath, str) and filepath
                )
            current = artist_state.get("current_file")
            if isinstance(current, str) and current:
                known_paths.add(current)

        deleted = []
        for filepath in known_paths:
            if (
                not isinstance(filepath, str)
                or not filepath
                or filepath in current_paths
            ):
                continue
            path = Path(filepath).expanduser().resolve()
            if not path.is_relative_to(root):
                continue
            try:
                path.stat()
            except FileNotFoundError:
                deleted.append(filepath)
        return sorted(deleted, key=str.casefold)

    @staticmethod
    def discover_missing_incrementals(state, network_root):
        if not isinstance(network_root, str) or not network_root.strip():
            raise ValueError("Configure the network drive before scanning")
        root = Path(network_root).expanduser().resolve()
        if not root.is_dir():
            raise FileNotFoundError(f"Network drive is unavailable: {root}")

        known_metadata = {}
        files = state.get("files", {})
        if isinstance(files, dict):
            known_metadata.update(
                (path, metadata if isinstance(metadata, dict) else {})
                for path, metadata in files.items()
                if isinstance(path, str) and path
            )
        artists = state.get("artists", {})
        if isinstance(artists, dict):
            for artist_state in artists.values():
                if not isinstance(artist_state, dict):
                    continue
                current = artist_state.get("current_file")
                if isinstance(current, str) and current:
                    known_metadata.setdefault(current, {})
                recent = artist_state.get("recent_files", [])
                if isinstance(recent, list):
                    for path in recent:
                        if isinstance(path, str) and path:
                            known_metadata.setdefault(path, {})

        groups = {}
        normalized_known_paths = set()
        for filepath, metadata in known_metadata.items():
            path = Path(filepath).expanduser()
            match = GitFileMethods.INCREMENTAL_FILENAME.match(path.name)
            if match is None:
                continue
            parent = path.parent
            resolved_parent = parent.resolve()
            if not resolved_parent.is_relative_to(root):
                continue
            normalized_known_paths.add(str(path.resolve()))
            group_key = (
                str(resolved_parent),
                match.group("prefix"),
                match.group("suffix").casefold(),
            )
            groups.setdefault(
                group_key,
                {
                    "parent": parent,
                    "prefix": match.group("prefix"),
                    "suffix": match.group("suffix"),
                    "known": [],
                },
            )["known"].append(
                (
                    int(match.group("version")),
                    path,
                    metadata,
                )
            )

        missing = []
        for group in groups.values():
            parent = group["parent"]
            if not parent.is_dir():
                continue
            known = sorted(group["known"], key=lambda item: item[0])
            _seed_version, _seed_path, seed_metadata = known[-1]
            actual_versions = []
            for path in parent.iterdir():
                match = GitFileMethods.INCREMENTAL_FILENAME.match(path.name)
                if (
                    match is None
                    or match.group("prefix") != group["prefix"]
                    or match.group("suffix").casefold() != group["suffix"].casefold()
                    or not path.is_file()
                ):
                    continue
                actual_versions.append((int(match.group("version")), path))
            actual_versions.sort(key=lambda item: (item[0], item[1].name.casefold()))

            previous_path = None
            previous_version = None
            for version, path in actual_versions:
                path_string = str(path)
                if str(path.resolve()) not in normalized_known_paths:
                    metadata = infer_file_metadata(
                        path_string,
                        state.get("checklists"),
                        projects=state.get("projects"),
                        file_metadata=seed_metadata,
                    )
                    for field in GitFileMethods.INCREMENTAL_METADATA_FIELDS:
                        if field in seed_metadata:
                            metadata[field] = seed_metadata[field]
                    checklist = reconcile_file_checklist(
                        path_string, metadata, state.get("checklists"), state.get("projects")
                    )
                    if checklist is not None:
                        metadata["checklist"] = checklist
                    if previous_path is not None and previous_version < version:
                        metadata["increment"] = {
                            "from": previous_path,
                            "to": path_string,
                        }
                    missing.append(
                        {
                            "filepath": path_string,
                            "metadata": metadata,
                        }
                    )
                previous_path = path_string
                previous_version = version

        return sorted(
            missing,
            key=lambda entry: entry["filepath"].casefold(),
        )

    def _all_file_selected(self, _event=None):
        selection = self.locks_treeview.selection()
        metadata = self.all_files_metadata.get(selection[0], {}) if selection else {}
        notes = metadata.get("notes", "") if isinstance(metadata, dict) else ""
        self.all_files_notes_text.configure(state="normal")
        self.all_files_notes_text.delete("1.0", tk.END)
        self.all_files_notes_text.insert("1.0", str(notes))
        self.all_files_notes_text.configure(state="disabled")
        self._update_file_buttons()

    def _update_file_buttons(self):
        selection = self.locks_treeview.selection()
        selected = bool(selection)
        filepath = self.all_files_paths.get(selection[0]) if selected else None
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
        metadata = self.all_files_metadata.get(selection[0], {}) if selected else {}
        if not isinstance(metadata, dict):
            metadata = {}
        is_ssot = str(metadata.get("status", "")).casefold() == "ssot"
        self.open_file_button.configure(
            state=(
                "normal"
                if filepath
                and self.repository
                and blender_path
                and not already_open
                and not opening
                and not is_ssot
                else "disabled"
            )
        )
        if is_ssot:
            self.open_file_button.pack_forget()
        elif not self.open_file_button.winfo_manager():
            self.open_file_button.pack(side="bottom", pady=5, fill="x")
        self.view_ssot_checklist_button.configure(
            state="normal" if selected else "disabled"
        )
        unlock_button = getattr(self, "ssot_unlock_button", None)
        if unlock_button is not None:
            can_unlock = bool(is_ssot and self.repository and self.selected_who)
            unlock_button.configure(
                state="normal" if can_unlock else "disabled",
            )
            if is_ssot:
                unlock_button.pack(side="bottom", pady=5, fill="x")
            else:
                unlock_button.pack_forget()
        promotion_button_text = "Request SSOT Approval"
        promotion_button_state = "disabled"
        promotion = metadata.get("ssot_promotion_pending")
        requester = metadata.get("ssot_promotion_requested_by")
        has_withdrawable_request = bool(
            metadata.get("ssot_promotion_requested")
            or isinstance(promotion, dict)
            or metadata.get("ssot_promotion_ready")
        )
        can_withdraw = bool(
            self.selected_who == requester
            and filepath
            and has_withdrawable_request
            and not self._ssot_promotion_copy_exists(filepath, metadata)
        )
        if isinstance(promotion, dict):
            if can_withdraw:
                promotion_button_text = "Withdraw SSOT Request"
                promotion_button_state = "normal"
            elif self._can_start_pending_ssot_copy(metadata, self.selected_who):
                promotion_button_text = "Create SSOT Copy"
                promotion_button_state = "normal" if blender_path else "disabled"
            else:
                promotion_button_text = "SSOT Copy Pending"
        elif metadata.get("ssot_promotion_requested"):
            approvals = metadata.get("ssot_promotion_approval_names", [])
            rejections = metadata.get("ssot_promotion_rejection_names", [])
            if can_withdraw:
                promotion_button_text = "Withdraw SSOT Request"
                promotion_button_state = "normal"
            else:
                promotion_button_text = "Review SSOT Request"
            if (
                self.selected_who
                and self.selected_who != requester
                and (
                    isinstance(approvals, list)
                    and isinstance(rejections, list)
                    and self.selected_who not in approvals
                    and self.selected_who not in rejections
                )
            ):
                promotion_button_state = "normal"
        elif metadata.get("ssot_promotion_ready"):
            if can_withdraw:
                promotion_button_text = "Withdraw SSOT Request"
                promotion_button_state = "normal"
            elif self._ssot_promotion_copy_exists(filepath, metadata):
                promotion_button_text = "SSOT Copy Exists"
            else:
                promotion_button_text = "SSOT Copy Pending"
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
                and not metadata.get("project_resolution_error")
                and metadata.get("checked_out_by") in (None, "", self.selected_who)
                and checklist_complete
                and str(metadata.get("status", "wip")).casefold() != "ssot"
                and not metadata.get("ssot_promotion_ready")
            ):
                promotion_button_state = "normal"
        self.ssot_promotion_button.configure(
            text=promotion_button_text,
            state=promotion_button_state,
        )
        if is_ssot:
            self.ssot_promotion_button.pack_forget()
        elif not self.ssot_promotion_button.winfo_manager():
            self.ssot_promotion_button.pack(side="bottom", pady=5, fill="x")

    def _ssot_promotion_copy_exists(self, filepath, metadata):
        promotion = metadata.get("ssot_promotion_pending")
        target_filepath = (
            promotion.get("target_filepath") if isinstance(promotion, dict) else None
        )
        if not isinstance(target_filepath, str):
            try:
                target_filepath = GitMetadataRepository._ssot_target_filepath(filepath)
            except ValueError:
                return False
        files = self._state.get("files", {})
        metadata_entry = files.get(target_filepath) if isinstance(files, dict) else None
        return (
            isinstance(metadata_entry, dict)
            and str(metadata_entry.get("status", "")).casefold() == "ssot"
        ) or Path(target_filepath).is_file()

    def _checkout_and_launch(self, filepath, metadata=None, *, project_id=None):
        if self.repository is None or not self.selected_who:
            messagebox.showerror(
                "Git is not connected",
                "Connect to the Git metadata repository in Settings first.",
                parent=self.main_window,
            )
            return
        if any(
            request.get("artist") == self.selected_who
            for request in self._open_file_commands.values()
        ):
            messagebox.showinfo(
                "Blender file is opening",
                "Wait for your current open request to finish before opening another file.",
                parent=self.main_window,
            )
            return
        artists = self._state.get("artists", {})
        current_artist_state = (
            artists.get(self.selected_who, {}) if isinstance(artists, dict) else {}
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
            initial_metadata = infer_file_metadata(filepath)
            if project_id is not None and isinstance(metadata, dict):
                initial_metadata.update(metadata)
            if project_id is not None:
                initial_metadata["project_id"] = project_id
            self.repository.transact_checkout(
                request_id,
                self.selected_who,
                filepath,
                initial_metadata=initial_metadata,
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
                except (
                    OSError,
                    RuntimeError,
                    sqlite3.Error,
                    ValueError,
                ) as bridge_error:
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

    def _fix_missing_incrementals(self):
        if self.repository is None:
            messagebox.showerror(
                "Git is not connected",
                "Connect to the Git metadata repository before scanning.",
                parent=self.main_window,
            )
            return
        network_root = self.network_base_path_variable.get().strip()
        try:
            state = self.repository.read()
            missing = self.discover_missing_incrementals(state, network_root)
        except (GitMetadataError, OSError, RuntimeError, ValueError) as error:
            messagebox.showerror(
                "Could not scan for missing incrementals",
                str(error),
                parent=self.main_window,
            )
            return
        if not missing:
            messagebox.showinfo(
                "No missing incrementals",
                "Every discovered version is already present in Fossa.",
                parent=self.main_window,
            )
            return
        if not messagebox.askyesno(
            "Fix Missing Incrementals",
            (
                f"Found {len(missing)} Blender version(s) on the network drive "
                "that are missing from Fossa. Add their file metadata? This "
                "does not change anyone's current checkout."
            ),
            parent=self.main_window,
        ):
            return
        try:
            registered = self.repository.transact_register_missing_incrementals(
                uuid4().hex,
                missing,
            )
        except (
            GitMetadataError,
            OSError,
            RuntimeError,
            sqlite3.Error,
            ValueError,
        ) as error:
            messagebox.showerror(
                "Could not register missing incrementals",
                str(error),
                parent=self.main_window,
            )
            return
        self.refresh_git_state(show_errors=False)
        messagebox.showinfo(
            "Incremental scan complete",
            f"Added {registered} missing Blender version(s) to Fossa.",
            parent=self.main_window,
        )

    def _cleanup_deleted_files(self):
        if self.repository is None:
            messagebox.showerror(
                "Git is not connected",
                "Connect to the Git metadata repository before scanning.",
                parent=self.main_window,
            )
            return
        network_root = self.network_base_path_variable.get().strip()
        try:
            state = self.repository.read()
            deleted = self.discover_deleted_file_paths(state, network_root)
        except (GitMetadataError, OSError, RuntimeError, ValueError) as error:
            messagebox.showerror(
                "Could not scan for deleted files",
                str(error),
                parent=self.main_window,
            )
            return
        if not deleted:
            messagebox.showinfo(
                "No deleted files found",
                "All tracked Blender files under the configured network drive exist.",
                parent=self.main_window,
            )
            return
        if not messagebox.askyesno(
            "Cleanup Deleted Files",
            (
                f"Remove metadata and recent-file history for {len(deleted)} "
                "missing file(s)? This will not delete any files. Active "
                "checkouts are left unchanged."
            ),
            parent=self.main_window,
        ):
            return
        try:
            removed = self.repository.transact_cleanup_deleted_files(
                uuid4().hex,
                deleted,
            )
        except (GitMetadataError, OSError, RuntimeError, ValueError) as error:
            messagebox.showerror(
                "Could not cleanup deleted files",
                str(error),
                parent=self.main_window,
            )
            return
        self.refresh_git_state(show_errors=False)
        messagebox.showinfo(
            "Deleted-file cleanup complete",
            f"Removed metadata and recent history for {removed} deleted file(s).",
            parent=self.main_window,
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
        viewport = ttk.Frame(popup)
        viewport.pack(fill="both", expand=True)
        canvas = tk.Canvas(viewport, highlightthickness=0)
        scrollbar = ttk.Scrollbar(viewport, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        body = ttk.Frame(canvas, padding=10)
        body_window = canvas.create_window((0, 0), window=body, anchor="nw")
        body.bind(
            "<Configure>",
            lambda _event: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(body_window, width=event.width),
        )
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
        approvals = metadata.get("ssot_promotion_approval_names", [])
        if not isinstance(approvals, list):
            approvals = []
        approvals = [name for name in approvals if isinstance(name, str)]
        if (
            metadata.get("ssot_promotion_requested")
            or metadata.get("ssot_promotion_ready")
            or str(metadata.get("status", "")).casefold() == "ssot"
        ):
            ttk.Label(
                body,
                text=f"SSOT approvals: {len(approvals)}/2",
            ).pack(anchor="w")
        checklist = metadata.get("checklist", {})
        if metadata.get("project_resolution_error"):
            ttk.Label(
                body,
                text=metadata["project_resolution_error"],
                wraplength=480,
            ).pack(anchor="w")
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

    def _request_ssot_promotion(self):
        selection = self.locks_treeview.selection()
        if not selection:
            return
        filepath = self.all_files_paths.get(selection[0])
        metadata = self.all_files_metadata.get(selection[0], {})
        if not filepath or self.repository is None or not self.selected_who:
            messagebox.showerror(
                "SSOT promotion unavailable",
                "Select a file and connect to Git with an artist identity.",
                parent=self.main_window,
            )
            return
        promotion = metadata.get("ssot_promotion_pending")
        if isinstance(promotion, dict):
            if self._can_start_pending_ssot_copy(metadata, self.selected_who):
                self._start_ssot_copy(promotion)
                return

        if (
            metadata.get("ssot_promotion_requested")
            or isinstance(metadata.get("ssot_promotion_pending"), dict)
            or metadata.get("ssot_promotion_ready")
        ) and metadata.get("ssot_promotion_requested_by") == self.selected_who:
            if self._ssot_promotion_copy_exists(filepath, metadata):
                messagebox.showerror(
                    "SSOT request cannot be withdrawn",
                    "The SSOT copy already exists.",
                    parent=self.main_window,
                )
                return
            if not messagebox.askyesno(
                "Withdraw SSOT Request",
                "Withdraw your SSOT request and clear its approvals?",
                parent=self.main_window,
            ):
                return
            try:
                self.repository.transact_withdraw_ssot_promotion(
                    uuid4().hex,
                    self.selected_who,
                    filepath,
                )
            except (GitMetadataError, OSError, ValueError) as error:
                messagebox.showerror(
                    "Could not withdraw SSOT request",
                    str(error),
                    parent=self.main_window,
                )
                return
            self.refresh_git_state(show_errors=False)
            messagebox.showinfo(
                "SSOT request withdrawn",
                "Your SSOT request was withdrawn and its approvals were cleared.",
                parent=self.main_window,
            )
            return
        if metadata.get("ssot_promotion_requested"):
            self._show_ssot_promotion_review(filepath, metadata)
            return

        artists = self._state.get("artists", {})
        artist_state = (
            artists.get(self.selected_who, {}) if isinstance(artists, dict) else {}
        )
        if (
            isinstance(artist_state, dict)
            and artist_state.get("current_file") == filepath
        ):
            self._show_ssot_checkout_warning(filepath)
            return

        self._submit_ssot_promotion_request(filepath)

    def _finish_ssot_unlock(self, filepath, source_filepath, unlock_id):
        if (
            not isinstance(unlock_id, str)
            or len(unlock_id) != 32
            or any(character not in "0123456789abcdef" for character in unlock_id)
        ):
            raise ValueError("Invalid SSOT unlock ID")
        path = Path(filepath)
        staging = path.with_name(f".{path.name}.fossa-unlock-{unlock_id}")
        backup = staging / path.name
        partial = staging / "copying"
        lock = staging / "lock"
        staging.mkdir(exist_ok=True)
        try:
            with lock.open("x"):
                pass
        except FileExistsError as error:
            raise GitMetadataConflict(
                f"Another unlock is in progress. If it was interrupted, confirm "
                f"no one is working on it before removing {lock}."
            ) from error
        try:
            state = self.repository.read()
            files = state.get("files", {})
            metadata = files.get(filepath) if isinstance(files, dict) else None
            if (
                not isinstance(metadata, dict)
                or str(metadata.get("status", "")).casefold() != "ssot"
                or metadata.get("ssot_unlock_ready") is not True
                or metadata.get("ssot_unlock_id") != unlock_id
            ):
                raise GitMetadataConflict("The SSOT unlock has changed")
            try:
                file_stat = path.lstat()
            except FileNotFoundError:
                file_stat = None
            if file_stat is not None:
                if not (
                    stat.S_ISREG(file_stat.st_mode)
                    or stat.S_ISLNK(file_stat.st_mode)
                ):
                    raise ValueError(f"The SSOT path is not a file: {filepath}")
                shutil.copy2(path, partial)
                partial.replace(backup)
                path.unlink()
            else:
                try:
                    backup_stat = backup.stat()
                except FileNotFoundError as error:
                    raise FileNotFoundError(
                        f"The SSOT file and its unlock backup are unavailable: {filepath}"
                    ) from error
                if not stat.S_ISREG(backup_stat.st_mode):
                    raise ValueError(f"The SSOT unlock backup is not a file: {backup}")
            try:
                self.repository.transact_complete_ssot_unlock(
                    f"ssot-unlock-{unlock_id}",
                    filepath,
                    source_filepath,
                    True,
                    unlock_id,
                )
            except (GitMetadataError, OSError, ValueError) as error:
                raise GitMetadataError(
                    f"{error}\nThe SSOT backup is retained at {backup}. "
                    "Retry the ready unlock from Pending Approvals. If it no "
                    "longer appears, check whether the unlock completed before "
                    "removing the backup."
                ) from error
            try:
                backup.unlink()
            except OSError as error:
                raise OSError(
                    f"The unlock was completed, but its backup could not be "
                    f"deleted at {backup}: {error}"
                ) from error
        finally:
            lock.unlink()
            if not backup.exists() and not partial.exists():
                staging.rmdir()

    def _approve_ssot_unlock(self, filepath, parent):
        try:
            result = self.repository.transact_approve_ssot_unlock(
                uuid4().hex,
                filepath,
                self.selected_who,
            )
        except (GitMetadataError, OSError, ValueError) as error:
            messagebox.showerror(
                "Could not approve SSOT unlock",
                str(error),
                parent=parent,
            )
            self.refresh_git_state(show_errors=False, check_approvals=False)
            return False
        if result["ready"]:
            outcomes = Queue()

            def finish():
                try:
                    self._finish_ssot_unlock(
                        filepath, result["source_filepath"], result["unlock_id"]
                    )
                except (GitMetadataError, OSError, ValueError) as error:
                    outcomes.put(error)
                else:
                    outcomes.put(None)

            worker = Thread(target=finish, daemon=True)
            worker.start()

            def poll():
                try:
                    error = outcomes.get_nowait()
                except Empty:
                    if worker.is_alive():
                        self.main_window.after(100, poll)
                        return
                    error = RuntimeError(
                        "The unlock worker stopped unexpectedly; see the application log."
                    )
                self.refresh_git_state(show_errors=False, check_approvals=False)
                if error is not None:
                    messagebox.showerror(
                        "Could not complete SSOT unlock",
                        str(error),
                        parent=self.main_window,
                    )
                else:
                    messagebox.showinfo(
                        "SSOT unlocked",
                        "The SSOT copy was deleted and its WIP approvals were removed.",
                        parent=self.main_window,
                    )

            self.main_window.after(100, poll)
            self.refresh_git_state(show_errors=False, check_approvals=False)
            self.git_status_message_var.set(
                f"Creating a recovery copy for {Path(filepath).name}."
            )
            self._update_status_bar()
        else:
            self.refresh_git_state(show_errors=False, check_approvals=False)
            messagebox.showinfo(
                "SSOT unlock approval recorded",
                f"Approval recorded ({result['approval_count']}/2).",
                parent=parent,
            )
        return True

    def _request_ssot_unlock(self):
        selection = self.locks_treeview.selection()
        if not selection:
            return
        filepath = self.all_files_paths.get(selection[0])
        metadata = self.all_files_metadata.get(selection[0], {})
        if (
            not filepath
            or not isinstance(metadata, dict)
            or str(metadata.get("status", "")).casefold() != "ssot"
            or self.repository is None
            or not self.selected_who
        ):
            messagebox.showerror(
                "SSOT unlock unavailable",
                "Select an SSOT file and connect to Git with an artist identity.",
                parent=self.main_window,
            )
            return

        approvals = metadata.get("ssot_unlock_approval_names", [])
        if not isinstance(approvals, list):
            approvals = []
        approvals = [name for name in approvals if isinstance(name, str)]
        popup = tk.Toplevel(self.main_window)
        popup.title("SSOT Unlock")
        popup.transient(self.main_window)
        popup.resizable(False, False)
        body = ttk.Frame(popup, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=filepath, wraplength=420).pack(anchor="w")
        ttk.Label(
            body,
            text=f"Approvals: {len(approvals)}/2 ({', '.join(approvals) or 'none'})",
        ).pack(anchor="w", pady=(8, 0))
        ttk.Label(
            body,
            text=(
                "Two distinct approvals will delete this SSOT copy. "
                "A temporary recovery copy requires free space on the drive."
            ),
            wraplength=420,
        ).pack(anchor="w", pady=(8, 12))

        def approve_unlock():
            if self._approve_ssot_unlock(filepath, popup):
                popup.destroy()

        buttons = ttk.Frame(body)
        buttons.pack(fill="x")
        ttk.Button(
            buttons,
            text="Approve Unlock",
            command=approve_unlock,
            style="Approve.TButton",
        ).pack(side="right")
        ttk.Button(
            buttons,
            text="Cancel",
            command=popup.destroy,
        ).pack(side="right", padx=(0, 6))

    def _discard_pending_ssot_copies(self):
        if self.repository is None or not self.selected_who:
            messagebox.showerror(
                "Pending SSOT copies unavailable",
                "Connect to Git and select your artist identity first.",
                parent=self.main_window,
            )
            return
        try:
            state = self.repository.read()
        except (GitMetadataError, OSError, ValueError) as error:
            messagebox.showerror(
                "Could not load pending SSOT copies",
                str(error),
                parent=self.main_window,
            )
            return
        self._state = state
        files = state.get("files", {})
        if not isinstance(files, dict):
            files = {}

        popup = tk.Toplevel(self.main_window)
        popup.title("Discard Pending SSOT Copies")
        popup.geometry("760x380")
        popup.minsize(580, 280)
        popup.transient(self.main_window)
        body = ttk.Frame(popup, padding=10)
        body.pack(fill="both", expand=True)
        ttk.Label(
            body,
            text=(
                "Discarding removes a pending copy reservation and its active "
                "approvals. It does not delete files."
            ),
            wraplength=720,
            justify="left",
        ).pack(fill="x", pady=(0, 8))
        table_frame = ttk.Frame(body)
        table_frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(
            table_frame,
            columns=("wip", "ssot", "state"),
            show="headings",
            selectmode="browse",
        )
        tree.heading("wip", text="WIP File")
        tree.heading("ssot", text="SSOT Target")
        tree.heading("state", text="State")
        tree.column("wip", width=260, stretch=True)
        tree.column("ssot", width=260, stretch=True)
        tree.column("state", width=150, stretch=False)
        scrollbar = ttk.Scrollbar(
            table_frame,
            orient="vertical",
            command=tree.yview,
        )
        tree.configure(yscrollcommand=scrollbar.set)
        tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        pending_by_item = {}
        active_promotion_ids = {
            promotion.get("promotion_id")
            for promotion in getattr(self, "_ssot_copy_commands", {}).values()
            if isinstance(promotion, dict)
        }
        active_copy_targets = {
            promotion.get("target_filepath")
            for promotion in getattr(self, "_ssot_copy_commands", {}).values()
            if isinstance(promotion, dict)
        }
        for filepath, metadata in sorted(
            files.items(), key=lambda entry: str(entry[0]).casefold()
        ):
            if not isinstance(filepath, str) or not isinstance(metadata, dict):
                continue
            promotion = metadata.get("ssot_promotion_pending")
            promotion_ready = bool(metadata.get("ssot_promotion_ready"))
            if not isinstance(promotion, dict) and not promotion_ready:
                continue
            try:
                target_filepath = (
                    promotion.get("target_filepath")
                    if isinstance(promotion, dict)
                    else GitMetadataRepository._ssot_target_filepath(filepath)
                )
            except ValueError:
                target_filepath = None
            if not isinstance(target_filepath, str) or not target_filepath:
                target_filepath = "Unknown SSOT target"
            target_metadata = files.get(target_filepath)
            target_exists = (
                isinstance(target_metadata, dict)
                and str(target_metadata.get("status", "")).casefold() == "ssot"
            ) or Path(target_filepath).is_file()
            promotion_id = (
                promotion.get("promotion_id") if isinstance(promotion, dict) else None
            )
            in_progress = (
                promotion_id in active_promotion_ids
                or target_filepath in active_copy_targets
            )
            row_state = (
                "SSOT copy exists"
                if target_exists
                else "Copy in progress" if in_progress else "Ready to discard"
            )
            item_id = str(len(pending_by_item))
            tree.insert(
                "",
                "end",
                iid=item_id,
                values=(filepath, target_filepath, row_state),
            )
            pending_by_item[item_id] = {
                "filepath": filepath,
                "target_filepath": target_filepath,
                "promotion_id": promotion_id,
                "can_discard": (
                    target_filepath != "Unknown SSOT target"
                    and not target_exists
                    and not in_progress
                ),
            }

        if not pending_by_item:
            ttk.Label(body, text="No pending SSOT copies.").pack(
                anchor="w",
                pady=(8, 0),
            )

        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(8, 0))
        discard_button = ttk.Button(buttons, text="Discard Selected", state="disabled")
        discard_button.pack(side="left")
        ttk.Button(buttons, text="Close", command=popup.destroy).pack(side="right")

        def update_selection(_event=None):
            selected = tree.selection()
            can_discard = bool(
                selected and pending_by_item.get(selected[0], {}).get("can_discard")
            )
            discard_button.configure(state="normal" if can_discard else "disabled")

        def discard_selected():
            selected = tree.selection()
            if not selected:
                return
            item = pending_by_item.get(selected[0])
            if not isinstance(item, dict) or not item.get("can_discard"):
                return
            if not messagebox.askyesno(
                "Discard Pending SSOT Copy",
                (
                    f"Discard the pending SSOT copy for "
                    f"{Path(item['filepath']).name} and clear its approvals? "
                    "No files will be deleted."
                ),
                parent=popup,
            ):
                return
            if Path(item["target_filepath"]).is_file():
                messagebox.showerror(
                    "SSOT copy appeared",
                    "The SSOT target now exists. Refresh and verify it before retrying.",
                    parent=popup,
                )
                return
            try:
                self.repository.transact_discard_pending_ssot_copy(
                    uuid4().hex,
                    self.selected_who,
                    item["filepath"],
                )
            except (GitMetadataError, OSError, ValueError) as error:
                messagebox.showerror(
                    "Could not discard pending SSOT copy",
                    str(error),
                    parent=popup,
                )
                return
            popup.destroy()
            self.refresh_git_state(show_errors=False)
            messagebox.showinfo(
                "Pending SSOT copy discarded",
                "The pending copy reservation and active approvals were cleared.",
                parent=self.main_window,
            )

        tree.bind("<<TreeviewSelect>>", update_selection)
        discard_button.configure(command=discard_selected)

    def _submit_ssot_promotion_request(self, filepath):
        try:
            self.repository.transact_request_ssot_promotion(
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

    def _show_ssot_checkout_warning(self, filepath):
        popup = tk.Toplevel(self.main_window)
        popup.title("Check In Before SSOT Request")
        popup.transient(self.main_window)
        popup.resizable(False, False)
        body = ttk.Frame(popup, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(
            body,
            text=(
                f"You have {Path(filepath).name} checked out. Save and close "
                "the file in Blender, wait for check-in, then request SSOT approval."
            ),
            wraplength=380,
            justify="left",
        ).pack(anchor="w", pady=(0, 14))
        buttons = ttk.Frame(body)
        buttons.pack(fill="x")
        ttk.Button(
            buttons,
            text="OK",
            command=popup.destroy,
        ).pack(side="right")
        popup.protocol("WM_DELETE_WINDOW", popup.destroy)

    def _show_ssot_promotion_review(self, filepath, metadata):
        approvals = metadata.get("ssot_promotion_approval_names", [])
        rejections = metadata.get("ssot_promotion_rejection_names", [])
        if not isinstance(approvals, list):
            approvals = []
        if not isinstance(rejections, list):
            rejections = []
        approvals = [name for name in approvals if isinstance(name, str)]
        rejections = [name for name in rejections if isinstance(name, str)]
        popup = tk.Toplevel(self.main_window)
        popup.title("SSOT Promotion Approval")
        popup.transient(self.main_window)
        popup.geometry("560x260")
        body = ttk.Frame(popup, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=filepath, wraplength=520).pack(anchor="w")
        ttk.Label(
            body,
            text=(
                f"Requested by {metadata.get('ssot_promotion_requested_by', 'unknown')} "
                f"at {metadata.get('ssot_promotion_requested_at', 'unknown')}"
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
                    result = self.repository.transact_approve_ssot_promotion(
                        uuid4().hex,
                        filepath,
                        self.selected_who,
                    )
                else:
                    self.repository.transact_reject_ssot_promotion(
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
            isinstance(value, str) and value for value in (promotion_id, source, target)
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
                except (
                    OSError,
                    RuntimeError,
                    sqlite3.Error,
                    ValueError,
                ) as bridge_error:
                    error = RuntimeError(
                        f"{error}; could not cancel command: {bridge_error}"
                    )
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
