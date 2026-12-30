"""Git metadata history, diagnostics, and recovery dialogs."""

import subprocess
import sys
import tkinter as tk
from datetime import datetime
from tkinter import font as tkfont
from tkinter import messagebox, ttk
from uuid import uuid4

from db.git_metadata_prototype import GitMetadataError
from fossa_blender.local_bridge import fossa_app_data_path
from gui.methods.CreatorsChecklists import CreatorsChecklists
from gui.methods.CreatorsProjectApprovals import CreatorsProjectApprovals
from gui.methods.GitConfig import GUI_ROOT, PROJECT_ROOT
from gui.objects.BlenderFile import (
    ProjectResolutionError,
    normalize_checklist_definitions,
    reconcile_file_checklist,
)


class GitDialogMethods:
    @staticmethod
    def file_checkout_owners(state, filepath):
        artists = state.get("artists", {})
        if not isinstance(artists, dict):
            return []
        return sorted(
            artist
            for artist, artist_state in artists.items()
            if isinstance(artist, str)
            and isinstance(artist_state, dict)
            and artist_state.get("current_file") == filepath
        )

    @staticmethod
    def file_checkout_status(owners, artist):
        if not owners:
            return "Checked in"
        displayed_owners = ["you" if owner == artist else owner for owner in owners]
        return f"Checked out by {', '.join(displayed_owners)}"

    @staticmethod
    def pending_approval_items(state, artist, outstanding=False):
        items = []
        projects = state.get("projects", {})
        if isinstance(projects, dict):
            for project_id, project in projects.items():
                if not isinstance(project, dict):
                    continue
                pending = project.get("pending_change")
                if not isinstance(pending, dict) or pending.get("status") != "pending":
                    continue
                approvals = pending.get("approvals", [])
                rejections = pending.get("rejections", [])
                approvals = (
                    [name for name in approvals if isinstance(name, str)]
                    if isinstance(approvals, list)
                    else []
                )
                rejections = (
                    [name for name in rejections if isinstance(name, str)]
                    if isinstance(rejections, list)
                    else []
                )
                requester = pending.get("requester", "Unknown")
                required = pending.get("required_approvals", 2)
                if not isinstance(required, int) or isinstance(required, bool):
                    required = 2
                if not pending.get("request_id"):
                    continue
                if outstanding:
                    if artist not in approvals or len(approvals) >= required:
                        continue
                elif requester == artist or artist in approvals or artist in rejections:
                    continue
                items.append(
                    {
                        "type": "project",
                        "request_id": str(pending["request_id"]),
                        "project_id": str(project_id),
                        "project_name": str(project.get("name", project_id)),
                        "requester": str(requester),
                        "approvals": approvals,
                        "rejections": rejections,
                        "required_approvals": required,
                        "current": pending.get("base_structure", {}),
                        "proposed": pending.get("proposed_structure", {}),
                    }
                )

        files = state.get("files", {})
        if isinstance(files, dict):
            for filepath, metadata in files.items():
                if not isinstance(filepath, str) or not isinstance(metadata, dict):
                    continue
                unlock_approvals = metadata.get("ssot_unlock_approval_names", [])
                if (
                    str(metadata.get("status", "")).casefold() == "ssot"
                    and isinstance(unlock_approvals, list)
                ):
                    unlock_approvals = [
                        name for name in unlock_approvals if isinstance(name, str)
                    ]
                    ready = len(unlock_approvals) >= 2
                    eligible = (
                        artist in unlock_approvals and not ready
                        if outstanding
                        else bool(unlock_approvals)
                        and (ready or artist not in unlock_approvals)
                    )
                    if eligible:
                        items.append(
                            {
                                "type": "unlock",
                                "filepath": filepath,
                                "requester": unlock_approvals[0],
                                "approvals": unlock_approvals,
                                "rejections": [],
                                "required_approvals": 2,
                                "ready": ready,
                            }
                        )
                if not metadata.get("ssot_promotion_requested"):
                    continue
                requester = metadata.get("ssot_promotion_requested_by", "Unknown")
                approvals = metadata.get("ssot_promotion_approval_names", [])
                rejections = metadata.get("ssot_promotion_rejection_names", [])
                approvals = (
                    [name for name in approvals if isinstance(name, str)]
                    if isinstance(approvals, list)
                    else []
                )
                rejections = (
                    [name for name in rejections if isinstance(name, str)]
                    if isinstance(rejections, list)
                    else []
                )
                if outstanding:
                    if artist not in approvals or len(approvals) >= 2:
                        continue
                elif requester == artist or artist in approvals or artist in rejections:
                    continue
                checklist = metadata.get("checklist", {})
                if not isinstance(checklist, dict):
                    checklist = {}
                checklist_error = None
                if str(metadata.get("status", "")).casefold() != "ssot":
                    try:
                        reconciled = reconcile_file_checklist(
                            filepath, metadata, state.get("checklists"), projects
                        )
                    except ProjectResolutionError as error:
                        checklist_error = str(error)
                    else:
                        if reconciled is not None:
                            checklist = reconciled
                items.append(
                    {
                        "type": "ssot",
                        "filepath": filepath,
                        "requester": str(requester),
                        "action": str(metadata.get("action", "")),
                        "checklist_complete": (
                            sum(value is True for value in checklist.values())
                            if checklist_error is None else None
                        ),
                        "checklist_total": (
                            len(checklist) if checklist_error is None else None
                        ),
                        "checklist_error": checklist_error,
                        "checkout_owners": GitDialogMethods.file_checkout_owners(
                            state,
                            filepath,
                        ),
                        "approvals": approvals,
                        "rejections": rejections,
                        "required_approvals": 2,
                    }
                )
        pending = state.get("pending_checklist_change")
        if isinstance(pending, dict) and pending.get("status") == "pending":
            approvals = pending.get("approvals", [])
            rejections = pending.get("rejections", [])
            approvals = (
                [name for name in approvals if isinstance(name, str)]
                if isinstance(approvals, list)
                else []
            )
            rejections = (
                [name for name in rejections if isinstance(name, str)]
                if isinstance(rejections, list)
                else []
            )
            required = pending.get("required_approvals", 2)
            if not isinstance(required, int) or isinstance(required, bool):
                required = 2
            requester = pending.get("requester", "Unknown")
            eligible = (
                artist in approvals and len(approvals) < required
                if outstanding
                else len(approvals) < required
                and requester != artist
                and artist not in approvals
                and artist not in rejections
            )
            if pending.get("request_id") and eligible:
                items.append(
                    {
                        "type": "checklist",
                        "request_id": str(pending["request_id"]),
                        "requester": str(requester),
                        "approvals": approvals,
                        "rejections": rejections,
                        "required_approvals": required,
                        "current": pending.get("base_checklists", {}),
                        "proposed": pending.get("proposed_checklists", {}),
                    }
                )
        return sorted(
            items,
            key=lambda item: (
                item["type"],
                item.get("project_name", item.get("filepath", "")).casefold(),
            ),
        )

    def _show_pending_approvals(self):
        if self.repository is None or not self.selected_who:
            messagebox.showerror(
                "Pending approvals unavailable",
                "Connect to Git and select your artist identity first.",
                parent=self.main_window,
            )
            return
        existing_popup = getattr(self, "_pending_approvals_window", None)
        if existing_popup is not None and existing_popup.winfo_exists():
            existing_popup.lift()
            self._mark_pending_approval_opened(existing_popup)
            return existing_popup
        try:
            self._state = self.repository.read()
        except (GitMetadataError, OSError, ValueError) as error:
            messagebox.showerror(
                "Could not load pending approvals",
                str(error),
                parent=self.main_window,
            )
            return

        popup = tk.Toplevel(self.main_window)
        self._pending_approvals_window = popup
        popup.title("Pending Approvals")
        popup.geometry("780x620")
        popup.minsize(580, 400)
        popup.transient(self.main_window)
        popup.protocol(
            "WM_DELETE_WINDOW",
            lambda: self._close_pending_approvals(popup),
        )

        body = ttk.Frame(popup, padding=10)
        body.pack(fill="both", expand=True)
        ttk.Label(
            body,
            text="Review each project, checklist, or SSOT request that needs your decision.",
            wraplength=740,
            justify="left",
        ).pack(fill="x", pady=(0, 8))

        scroll_frame = ttk.Frame(body)
        scroll_frame.pack(fill="both", expand=True)
        canvas = tk.Canvas(scroll_frame, highlightthickness=0)
        scrollbar = ttk.Scrollbar(
            scroll_frame,
            orient="vertical",
            command=canvas.yview,
        )
        self._pending_approvals_scrollbar = scrollbar
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        cards = ttk.Frame(canvas)
        cards_window = canvas.create_window((0, 0), window=cards, anchor="nw")
        cards.bind(
            "<Configure>",
            lambda _event: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(cards_window, width=event.width),
        )
        status = ttk.Label(body, text="", wraplength=740, justify="left")
        status.pack(fill="x", pady=(8, 0))

        def populate():
            for widget in cards.winfo_children():
                widget.destroy()
            items = self.pending_approval_items(self._state, self.selected_who)
            if not items:
                ttk.Label(cards, text="No pending approvals for you.").pack(
                    anchor="w",
                    padx=8,
                    pady=8,
                )
                return
            for item in items:
                self._create_pending_approval_card(
                    cards,
                    item,
                    popup,
                    status,
                    populate,
                )

        def refresh():
            try:
                self._state = self.repository.read()
            except (GitMetadataError, OSError, ValueError) as error:
                messagebox.showerror(
                    "Could not refresh pending approvals",
                    str(error),
                    parent=popup,
                )
                return
            self.refresh_git_state(show_errors=False, check_approvals=False)
            status.configure(text="")
            populate()

        footer = ttk.Frame(body)
        footer.pack(fill="x", pady=(8, 0))
        ttk.Button(footer, text="Refresh", command=refresh).pack(side="left")
        ttk.Button(
            footer,
            text="Close",
            command=lambda: self._close_pending_approvals(popup),
        ).pack(side="right")

        populate()
        self._mark_pending_approval_opened(popup)
        CreatorsProjectApprovals.fit_dialog_to_content(popup, 780, 620)
        return popup

    def _show_outstanding_approvals(self):
        if self.repository is None or not self.selected_who:
            messagebox.showerror(
                "Outstanding approvals unavailable",
                "Connect to Git and select your artist identity first.",
                parent=self.main_window,
            )
            return
        existing_popup = getattr(self, "_outstanding_approvals_window", None)
        if existing_popup is not None and existing_popup.winfo_exists():
            existing_popup.lift()
            return existing_popup
        try:
            self._state = self.repository.read()
        except (GitMetadataError, OSError, ValueError) as error:
            messagebox.showerror(
                "Could not load outstanding approvals",
                str(error),
                parent=self.main_window,
            )
            return

        popup = tk.Toplevel(self.main_window)
        self._outstanding_approvals_window = popup
        popup.title("Outstanding Approvals")
        popup.geometry("780x620")
        popup.minsize(580, 400)
        popup.transient(self.main_window)
        body = ttk.Frame(popup, padding=10)
        body.pack(fill="both", expand=True)
        ttk.Label(
            body,
            text="Your approvals that are still waiting for another approval.",
            wraplength=740,
            justify="left",
        ).pack(fill="x", pady=(0, 8))
        scroll_frame = ttk.Frame(body)
        scroll_frame.pack(fill="both", expand=True)
        canvas = tk.Canvas(scroll_frame, highlightthickness=0)
        scrollbar = ttk.Scrollbar(scroll_frame, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        cards = ttk.Frame(canvas)
        cards_window = canvas.create_window((0, 0), window=cards, anchor="nw")
        cards.bind(
            "<Configure>",
            lambda _event: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(cards_window, width=event.width),
        )
        items = self.pending_approval_items(
            self._state, self.selected_who, outstanding=True
        )
        if not items:
            ttk.Label(cards, text="No outstanding approvals.").pack(
                anchor="w", padx=8, pady=8
            )
        for item in items:
            self._create_pending_approval_card(
                cards, item, popup, None, None, read_only=True
            )
        CreatorsProjectApprovals.fit_dialog_to_content(popup, 780, 620)
        return popup

    def _mark_pending_approval_opened(self, parent):
        try:
            self.mark_pending_approval_opened()
        except (OSError, ValueError) as error:
            messagebox.showerror(
                "Could not save pending approvals reminder status",
                str(error),
                parent=parent,
            )

    def _close_pending_approvals(self, popup):
        if getattr(self, "_pending_approvals_window", None) is popup:
            self._pending_approvals_window = None
            self._pending_approvals_scrollbar = None
        popup.destroy()

    def _create_pending_approval_card(
        self,
        parent,
        item,
        popup,
        status,
        refresh_cards,
        read_only=False,
    ):
        is_project = item["type"] == "project"
        if is_project:
            title = f"Project change: {item['project_name']}"
        elif item["type"] == "checklist":
            title = "Checklist change"
        elif item["type"] == "unlock":
            title = f"SSOT unlock: {item['filepath']}"
        else:
            title = f"SSOT request: {item['filepath']}"
        card = ttk.LabelFrame(parent, text=title, padding=10)
        card.pack(fill="x", expand=True, padx=4, pady=5)
        ttk.Label(
            card,
            text=f"Requested by: {item['requester']}",
        ).pack(anchor="w")
        if item["type"] == "ssot":
            if item["action"]:
                ttk.Label(card, text=f"Action: {item['action']}").pack(anchor="w")
            checkout_status = self.file_checkout_status(
                item.get("checkout_owners", []),
                self.selected_who,
            )
            ttk.Label(
                card,
                text=f"File: {checkout_status}",
            ).pack(anchor="w")
            ttk.Label(
                card,
                text=(
                    f"Checklist unavailable: {item['checklist_error']}"
                    if item.get("checklist_error")
                    else (
                        "Checklist: "
                        f"{item['checklist_complete']}/{item['checklist_total']} complete"
                    )
                ),
                wraplength=700,
            ).pack(anchor="w")
        approvals = item["approvals"]
        rejections = item["rejections"]
        ttk.Label(
            card,
            text=(
                f"Approvals: {len(approvals)}/{item['required_approvals']} "
                f"({', '.join(approvals) or 'none'}); "
                f"rejections: {', '.join(rejections) or 'none'}"
            ),
            wraplength=700,
            justify="left",
        ).pack(anchor="w", pady=(3, 5))
        if is_project:
            change_summary = CreatorsProjectApprovals.describe_project_structure_change(
                {
                    "current": item["current"],
                    "proposed": item["proposed"],
                }
            )
            ttk.Label(
                card,
                text=change_summary,
                wraplength=700,
                justify="left",
            ).pack(anchor="w", fill="x", pady=(0, 5))
        elif item["type"] == "checklist":
            change_summary = CreatorsChecklists._describe_changes(
                normalize_checklist_definitions(item["current"]),
                normalize_checklist_definitions(item["proposed"]),
            )
            ttk.Label(
                card,
                text=change_summary,
                wraplength=700,
                justify="left",
            ).pack(anchor="w", fill="x", pady=(0, 5))

        if read_only:
            return

        buttons = ttk.Frame(card)
        buttons.pack(fill="x", pady=(4, 0))
        if item["type"] == "unlock":
            ttk.Label(
                card,
                text="Unlocking requires free space for a temporary recovery copy.",
                wraplength=700,
            ).pack(anchor="w")
            ttk.Button(
                buttons,
                text="Finish Unlock" if item["ready"] else "Approve Unlock",
                style="Approve.TButton",
                command=lambda: self._decide_pending_approval(
                    item, True, popup, status, refresh_cards
                ),
            ).pack(side="right")
            return
        if item["type"] == "ssot":
            files = self._state.get("files", {})
            file_metadata = (
                files.get(item["filepath"], {}) if isinstance(files, dict) else {}
            )
            ttk.Button(
                buttons,
                text="Open File",
                state=("disabled" if item.get("checkout_owners") else "normal"),
                command=lambda: self._checkout_and_launch(
                    item["filepath"],
                    file_metadata,
                ),
            ).pack(side="left")
        ttk.Button(
            buttons,
            text="Reject",
            style="Reject.TButton",
            command=lambda: self._decide_pending_approval(
                item,
                False,
                popup,
                status,
                refresh_cards,
            ),
        ).pack(side="right", padx=(5, 0))
        ttk.Button(
            buttons,
            text="Approve",
            style="Approve.TButton",
            command=lambda: self._decide_pending_approval(
                item,
                True,
                popup,
                status,
                refresh_cards,
            ),
        ).pack(side="right")

    def _decide_pending_approval(
        self,
        item,
        approved,
        popup,
        status,
        refresh_cards,
    ):
        if item["type"] == "unlock":
            if self._approve_ssot_unlock(item["filepath"], popup):
                status.configure(text="SSOT unlock decision recorded.")
            refresh_cards()
            return
        try:
            if item["type"] == "project":
                if approved:
                    self.repository.transact_approval(
                        uuid4().hex,
                        item["project_id"],
                        self.selected_who,
                    )
                else:
                    self.repository.transact_rejection(
                        uuid4().hex,
                        item["project_id"],
                        self.selected_who,
                    )
                result = None
            elif item["type"] == "checklist":
                if approved:
                    self.repository.transact_approve_checklist_change(
                        uuid4().hex, item["request_id"], self.selected_who
                    )
                else:
                    self.repository.transact_reject_checklist_change(
                        uuid4().hex, item["request_id"], self.selected_who
                    )
                result = None
            elif approved:
                result = self.repository.transact_approve_ssot_promotion(
                    uuid4().hex,
                    item["filepath"],
                    self.selected_who,
                )
            else:
                self.repository.transact_reject_ssot_promotion(
                    uuid4().hex,
                    item["filepath"],
                    self.selected_who,
                )
                result = None
        except (GitMetadataError, OSError, ValueError) as error:
            messagebox.showerror(
                "Could not record approval decision",
                str(error),
                parent=popup,
            )
            return

        self.refresh_git_state(show_errors=False, check_approvals=False)
        status.configure(
            text=(
                "Decision recorded. The list now shows other approvals "
                "available to you."
            )
        )
        refresh_cards()
        if result and result.get("promotion"):
            self._start_ssot_copy(result["promotion"])

    def _show_text_popup(self, title, contents):
        popup = tk.Toplevel(self.main_window)
        popup.title(title)
        popup.geometry("760x520")
        popup.transient(self.main_window)
        body = ttk.Frame(popup, padding=10)
        body.pack(fill="both", expand=True)
        text = tk.Text(body, wrap="word", font=self.status_font)
        scrollbar = ttk.Scrollbar(body, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scrollbar.set)
        text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        text.insert("1.0", contents)
        text.configure(state="disabled")
        return popup

    def _show_checkouts(self):
        if self.repository is None or not self.selected_who:
            messagebox.showerror(
                "Git is not connected",
                "Connect to Git and select your artist identity first.",
                parent=self.main_window,
            )
            return
        artists = self._state.get("artists", {})
        rows = (
            [
                (str(artist), data.get("current_file"))
                for artist, data in artists.items()
                if isinstance(data, dict)
                and isinstance(data.get("current_file"), str)
                and data.get("current_file")
            ]
            if isinstance(artists, dict)
            else []
        )
        if not rows:
            return self._show_text_popup(
                "Fix Crashed Checkouts",
                "No active checkouts.",
            )

        popup = tk.Toplevel(self.main_window)
        popup.title("Fix Crashed Checkouts")
        popup.geometry("760x420")
        popup.transient(self.main_window)
        body = ttk.Frame(popup, padding=10)
        body.pack(fill="both", expand=True)
        ttk.Label(
            body,
            text=(
                "Select a checkout only after confirming its Blender process "
                "crashed or is no longer editing the file."
            ),
            wraplength=720,
            justify="left",
        ).pack(fill="x", pady=(0, 8))
        tree = ttk.Treeview(
            body,
            columns=("Artist", "File"),
            show="headings",
            selectmode="browse",
        )
        tree.heading("Artist", text="Artist")
        tree.heading("File", text="File")
        tree.column("Artist", width=150, stretch=False)
        tree.column("File", width=560, stretch=True)
        tree.pack(fill="both", expand=True)
        for artist, filepath in rows:
            tree.insert("", "end", values=(artist, filepath))

        def release_selected():
            selection = tree.selection()
            if not selection:
                messagebox.showinfo(
                    "No checkout selected",
                    "Select the crashed checkout to release.",
                    parent=popup,
                )
                return
            artist, filepath = tree.item(selection[0], "values")
            if not messagebox.askyesno(
                "Release crashed checkout?",
                (
                    f"Release {artist!r}'s checkout for:\n{filepath}\n\n"
                    "This does not save or recover unsaved Blender work. "
                    "Continue only if Blender has crashed or is no longer "
                    "editing this file."
                ),
                parent=popup,
            ):
                return
            try:
                self.repository.transact_release_crashed_checkout(
                    uuid4().hex,
                    artist,
                    filepath,
                    self.selected_who,
                )
            except (GitMetadataError, OSError, ValueError) as error:
                messagebox.showerror(
                    "Could not release crashed checkout",
                    str(error),
                    parent=popup,
                )
                return
            tree.delete(selection[0])
            self.refresh_git_state(show_errors=False)
            if not tree.get_children():
                popup.destroy()

        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(8, 0))
        ttk.Button(
            buttons,
            text="Release Selected Checkout",
            command=release_selected,
        ).pack(side="left")
        ttk.Button(
            buttons,
            text="Close",
            command=popup.destroy,
        ).pack(side="right")
        return popup

    @staticmethod
    def approval_log_entries(state):
        entries = []
        if not isinstance(state, dict):
            return entries

        projects = state.get("projects", {})
        if isinstance(projects, dict):
            for project_id, project in projects.items():
                if not isinstance(project, dict):
                    continue
                changes = project.get("change_history", [])
                if not isinstance(changes, list):
                    changes = []
                pending = project.get("pending_change")
                if isinstance(pending, dict) and pending.get("status") == "pending":
                    changes = [*changes, pending]
                for change in changes:
                    if not isinstance(change, dict):
                        continue
                    entries.append(
                        {
                            "kind": "Project change",
                            "title": str(project.get("name", project_id)),
                            "status": str(change.get("status", "unknown")),
                            "requester": str(change.get("requester", "Unknown")),
                            "requested_at": change.get("requested_at", ""),
                            "decided_at": change.get("decided_at", ""),
                            "approvals": GitDialogMethods._approval_names(
                                change.get("approvals")
                            ),
                            "rejections": GitDialogMethods._approval_names(
                                change.get("rejections")
                            ),
                            "details": [
                                f"Request ID: {change.get('request_id', 'Unknown')}",
                            ],
                        }
                    )

        checklist_history = state.get("checklist_change_history", [])
        if not isinstance(checklist_history, list):
            checklist_history = []
        checklist_pending = state.get("pending_checklist_change")
        if isinstance(checklist_pending, dict) and checklist_pending.get("status") == "pending":
            checklist_history = [*checklist_history, checklist_pending]
        for change in checklist_history:
            if not isinstance(change, dict):
                continue
            entries.append(
                {
                    "kind": "Checklist change",
                    "title": "Shared checklists",
                    "status": str(change.get("status", "unknown")),
                    "requester": str(change.get("requester", "Unknown")),
                    "requested_at": change.get("requested_at", ""),
                    "decided_at": change.get("decided_at", ""),
                    "approvals": GitDialogMethods._approval_names(
                        change.get("approvals")
                    ),
                    "rejections": GitDialogMethods._approval_names(
                        change.get("rejections")
                    ),
                    "details": [
                        f"Request ID: {change.get('request_id', 'Unknown')}",
                    ],
                }
            )

        files = state.get("files", {})
        if isinstance(files, dict):
            promotion_positions = {}
            for filepath, metadata in files.items():
                if not isinstance(metadata, dict):
                    continue
                promotion_history = metadata.get("ssot_promotion_history", [])
                if not isinstance(promotion_history, list):
                    promotion_history = []
                for request in promotion_history:
                    if not isinstance(request, dict):
                        continue
                    decided_at = (
                        request.get("completed_at")
                        or request.get("approved_at")
                        or request.get("rejected_at")
                        or request.get("invalidated_at")
                        or ""
                    )
                    target = request.get("target_filepath")
                    details = []
                    if target:
                        details.append(f"Target: {target}")
                    entry = {
                        "kind": "SSOT promotion",
                        "title": str(filepath),
                        "status": str(request.get("status", "unknown")),
                        "requester": str(request.get("requester", "Unknown")),
                        "requested_at": request.get("requested_at", ""),
                        "decided_at": decided_at,
                        "approvals": GitDialogMethods._approval_names(
                            request.get("approvals")
                        ),
                        "rejections": GitDialogMethods._approval_names(
                            request.get("rejections")
                        ),
                        "details": details,
                    }
                    # The SSOT copy inherits its source's history; list each
                    # request once, under the source file.
                    request_id = str(request.get("request_id") or "")
                    position = promotion_positions.get(request_id)
                    if position is None:
                        if request_id:
                            promotion_positions[request_id] = len(entries)
                        entries.append(entry)
                    elif filepath != target:
                        entries[position] = entry

                for log_key, kind, decision in (
                    ("unlock_approval_log", "SSOT unlock", "approved"),
                    ("unlock_rejection_log", "SSOT unlock", "rejected"),
                    ("ssot_unlock_approval_log", "SSOT unlock", "approved"),
                    ("ssot_unlock_rejection_log", "SSOT unlock", "rejected"),
                    ("ssot_promotion_approval_log", "SSOT promotion", "approved"),
                    ("ssot_promotion_rejection_log", "SSOT promotion", "rejected"),
                ):
                    if (
                        kind == "SSOT promotion"
                        and promotion_history
                    ):
                        continue
                    log = metadata.get(log_key, [])
                    if not isinstance(log, list):
                        continue
                    for event in log:
                        if not isinstance(event, dict):
                            continue
                        timestamp = event.get("timestamp", "")
                        entries.append(
                            {
                                "kind": kind,
                                "title": str(filepath),
                                "status": decision,
                                "requester": None,
                                "requested_at": "",
                                "decided_at": timestamp,
                                "approvals": (
                                    [str(event["reviewer"])]
                                    if decision == "approved"
                                    and isinstance(event.get("reviewer"), str)
                                    else []
                                ),
                                "rejections": (
                                    [str(event["reviewer"])]
                                    if decision == "rejected"
                                    and isinstance(event.get("reviewer"), str)
                                    else []
                                ),
                                "details": [],
                            }
                        )

        entries.sort(
            key=GitDialogMethods._approval_log_sort_key,
            reverse=True,
        )
        return entries

    @staticmethod
    def _approval_names(value):
        if not isinstance(value, list):
            return []
        return [name for name in value if isinstance(name, str)]

    @staticmethod
    def _approval_log_sort_key(entry):
        timestamp = entry.get("decided_at") or entry.get("requested_at") or ""
        if isinstance(timestamp, str):
            try:
                parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                return parsed.timestamp()
            except (TypeError, ValueError, OverflowError):
                return 0
        return 0

    @staticmethod
    def _format_approval_timestamp(timestamp):
        try:
            parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            return parsed.astimezone().strftime("%b %d, %Y at %I:%M %p")
        except (AttributeError, ValueError, OverflowError):
            return str(timestamp)

    @staticmethod
    def _insert_approval_log_card(text, entry):
        lines = []
        if entry["requester"] is not None:
            lines.append(f"Requested by: {entry['requester']}")
        if entry["requested_at"]:
            requested = GitDialogMethods._format_approval_timestamp(
                entry["requested_at"]
            )
            lines.append(f"Requested: {requested}")
        if entry["decided_at"]:
            decided = GitDialogMethods._format_approval_timestamp(entry["decided_at"])
            lines.append(f"Decided: {decided}")
        elif entry["status"] == "pending":
            lines.append("Decided: pending")
        lines.append(f"Approvals: {', '.join(entry['approvals']) or 'none'}")
        lines.append(f"Rejections: {', '.join(entry['rejections']) or 'none'}")
        lines.extend(entry["details"])

        text.insert(
            "end",
            f"{entry['kind']} - {entry['status']}\n",
            ("card", "card_top"),
        )
        text.insert("end", f"{entry['title']}\n", ("card", "card_title"))
        text.insert("end", "\n".join(lines[:-1]) + "\n", ("card",))
        text.insert("end", f"{lines[-1]}\n", ("card", "card_bottom"))
        text.insert("end", "\n", ("gap",))

    def _show_approval_log(self):
        from gui.methods.Appearance import PALETTES

        entries = GitDialogMethods.approval_log_entries(self._state)
        colors = PALETTES[getattr(self, "_appearance_theme", "dark")]

        popup = tk.Toplevel(self.main_window)
        popup.title("Approval Log")
        popup.geometry("760x620")
        popup.minsize(560, 400)
        popup.transient(self.main_window)
        body = ttk.Frame(popup, padding=10)
        body.pack(fill="both", expand=True)

        ttk.Label(
            body,
            text="All approval activity, newest first.",
            wraplength=720,
            justify="left",
        ).pack(fill="x", pady=(0, 8))

        footer = ttk.Frame(body)
        footer.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Button(footer, text="Close", command=popup.destroy).pack(side="right")

        # Cards are tagged text blocks: a widget per field froze the UI.
        scroll_frame = ttk.Frame(body)
        scroll_frame.pack(fill="both", expand=True)
        text = tk.Text(
            scroll_frame,
            wrap="word",
            font=self.status_font,
            background=colors["log"],
            foreground=colors["foreground"],
            borderwidth=0,
            highlightthickness=0,
            padx=8,
            pady=8,
        )
        text._fossa_approval_log = True
        scrollbar = ttk.Scrollbar(scroll_frame, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True)

        popup.title_font = tkfont.nametofont("TkDefaultFont").copy()
        popup.title_font.configure(weight="bold")
        text.tag_configure(
            "card",
            background=colors["card"],
            lmargin1=12,
            lmargin2=12,
            lmargincolor=colors["card"],
            rmargin=12,
            rmargincolor=colors["card"],
            spacing1=2,
            spacing3=2,
        )
        text.tag_configure("card_title", font=popup.title_font)
        text.tag_configure("card_top", spacing1=10, foreground=colors["accent"])
        text.tag_configure("card_bottom", spacing3=10)
        text.tag_configure("gap", spacing1=2)
        # Later tags win, so the card edges must outrank the shared card style.
        text.tag_raise("card_top")
        text.tag_raise("card_bottom")

        if not entries:
            text.insert("end", "No approval activity logged.")
        for entry in entries:
            GitDialogMethods._insert_approval_log_card(text, entry)
        text.configure(state="disabled")
        return popup

    def _show_storage_diagnostic(self):
        bridge_path = (
            self._bridge.database_path
            if self._bridge is not None
            else fossa_app_data_path() / "metadata-bridge.sqlite3"
        )
        if self.repository is None:
            report = "Git metadata repository: not connected"
        else:
            report = (
                f"Working tree: {self.repository.working_tree}\n"
                f"Branch: {self.repository.branch}\n"
                f"Metadata file: {self.repository.metadata_path}\n"
                f"Bridge queue: {bridge_path}\n"
                f"Git status:\n{self.repository._run_git('status', '--short').stdout}"
            )
        return self._show_text_popup("Git Metadata Storage Diagnostic", report)

    def _process_pending_metadata(self):
        if self._bridge_processor is None:
            messagebox.showinfo(
                "Fossa is not connected",
                "Connect to Git in Settings to process Blender metadata requests.",
                parent=self.main_window,
            )
            return
        self._bridge_processor.poll()
        messagebox.showinfo(
            "Metadata queue",
            "Fossa checked the local Blender metadata queue.",
            parent=self.main_window,
        )

    def _confirm_restart(self):
        if messagebox.askyesno(
            "Restart Fossa",
            "Restart Fossa with the current command-line options?",
            parent=self.main_window,
        ):
            command = [
                sys.executable,
                str(GUI_ROOT / "fossa.py"),
                *sys.argv[1:],
            ]
            try:
                subprocess.Popen(command, cwd=PROJECT_ROOT)
            except OSError as error:
                messagebox.showerror(
                    "Could not restart Fossa",
                    str(error),
                    parent=self.main_window,
                )
                return
            self._close()
