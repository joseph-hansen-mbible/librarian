import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tkinter as tk
from tkinter import Menu, messagebox, ttk
import time
from uuid import uuid4

GUI_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = GUI_ROOT.parent
if str(GUI_ROOT) not in sys.path:
    sys.path.insert(0, str(GUI_ROOT))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from db.git_metadata_prototype import GitMetadataError, GitMetadataRepository
from fossa_blender.local_bridge import (
    LocalMetadataBridge,
    fossa_app_data_path,
)
from gui.methods.Creators import CreatorsMaintab as Creators
from gui.methods.CreatorsProjects import CreatorsProjects
from gui.methods.CreatorsSettings import CreatorsSettings
from gui.methods.Populators import Populators
from gui.objects.BlenderFile import BlenderFile
from gui.objects.Project import Project, Status
from gui.objects.References import References
from gui.resource_paths import gui_resource
from gui.whoami.Who import Who
from gui.metadata_bridge import GitMetadataBridgeProcessor

# TODO: Port or remove legacy GUI method callbacks before reconnecting them to this Git-backed entry point.

class FossaTestHarnessApp(tk.Tk, References):
    """The original Fossa tabbed interface, backed by Git metadata."""

    def __init__(
        self,
        repository=None,
        *,
        remote_url=None,
        working_tree_root=None,
        settings_path=None,
        bridge_database_path=None,
        test_harness=False,
    ):
        tk.Tk.__init__(self)
        References.__init__(self)
        self.main_window = self
        self.repository = repository
        self.git_repository = repository
        self.test_harness = test_harness
        self._working_tree_root = (
            Path(working_tree_root)
            if working_tree_root is not None
            else fossa_app_data_path() / "metadata-repositories"
        )
        self._settings_file = (
            Path(settings_path)
            if settings_path is not None
            else fossa_app_data_path() / "connection.json"
        )
        self._bridge_database_path = bridge_database_path
        self._bridge = None
        self._bridge_processor = None
        self._bridge_timer = None
        self._approval_dialog_open = False
        self._shown_approval_requests = set()
        self._state = {}
        self.who = Who()
        self.load_selected_who()
        settings = self._read_connection_settings()
        if repository is not None:
            if remote_url is None:
                remote_url = repository._run_git(
                    "remote",
                    "get-url",
                    "origin",
                ).stdout.strip()
            settings["remote_url"] = str(remote_url)
            settings["artist_name"] = repository.author_name
            settings["artist_email"] = repository.author_email

        self.title("Fossa - MOTB Art Team")
        self.geometry("1450x650")
        self.minsize(1200, 550)
        self.blender_file_path_variable = tk.StringVar()
        self.network_base_path_variable = tk.StringVar(
            value="/Volumes/KidsExperience"
        )
        self.git_url_var = tk.StringVar(value=str(remote_url or settings.get("remote_url", "")))
        self.git_branch_var = tk.StringVar(value=str(settings.get("branch", "main")))
        self.git_artist_name_var = tk.StringVar(
            value=str(settings.get("artist_name", ""))
        )
        self.git_artist_email_var = tk.StringVar(
            value=str(settings.get("artist_email", ""))
        )
        self.git_status_var = tk.StringVar(
            value="Connected" if repository is not None else "Not connected"
        )
        self.git_status_message_var = tk.StringVar(
            value="Metadata repository is connected."
            if repository is not None
            else "Configure the Git metadata repository in Settings."
        )
        self.command_status_var = tk.StringVar(value="")
        self.update_status_bar = self._update_status_bar

        self._build_original_interface()
        if repository is not None:
            self._start_bridge_processor()
            self.refresh_git_state()
        else:
            self._update_status_bar()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self._schedule_refresh()

    def _read_connection_settings(self):
        try:
            with self._settings_file.open("r", encoding="utf-8") as file:
                settings = json.load(file)
        except FileNotFoundError:
            return {}
        except (OSError, json.JSONDecodeError) as error:
            self._settings_load_error = str(error)
            return {}
        return settings if isinstance(settings, dict) else {}

    def _save_connection_settings(self):
        path = self._settings_file
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = path.with_suffix(".tmp")
        with temporary_path.open("w", encoding="utf-8") as file:
            json.dump(
                {
                    "remote_url": self.git_url_var.get().strip(),
                    "branch": self.git_branch_var.get().strip(),
                    "artist_name": self.git_artist_name_var.get().strip(),
                    "artist_email": self.git_artist_email_var.get().strip(),
                },
                file,
                sort_keys=True,
                indent=2,
            )
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary_path, path)

    def _build_original_interface(self):
        style = ttk.Style(self)
        theme_script = gui_resource("themes", "tkbreezedark", "breeze-dark.tcl")
        self.tk.call("source", str(theme_script))
        style.theme_use("breeze-dark")
        style.map(
            "TNotebook.Tab",
            background=[("selected", "#25292d"), ("active", "#3b4045")],
            foreground=[("selected", "#eff0f1")],
        )
        style.configure(
            "Approve.TButton",
            background=Populators.APPROVE_BACKGROUND,
            foreground="#ffffff",
        )
        style.configure(
            "Reject.TButton",
            background=Populators.REJECT_BACKGROUND,
            foreground="#ffffff",
        )
        self.setup_fonts()
        self.main_toolbar_frame = Creators.create_main_toolbar(self)
        self.statusbar = Creators.create_main_statusbar(self)
        self._create_menu()

        self.settings_window = CreatorsSettings.create_settings_window(self)
        CreatorsSettings.create_settings_button(self, self.main_toolbar_frame)
        self.tabs_container = Creators.create_tab_container(self)
        self.main_tab = Creators.create_tab_main(self.tabs_container)
        self.main_tab.ref = self
        self.main_window.ref = self
        self.projects_tab = CreatorsProjects.create_projects_tab(
            self,
            self.tabs_container,
        )
        self.projects_tab.ref = self
        self.all_files_tab = Creators.create_tab_all_files(self.tabs_container)
        self.all_files_tab.ref = self

        self.file_lists_frame = Creators.create_file_lists_frame(self.main_tab)
        self.recent_files_frame = Creators.create_recent_files_frame(
            self.file_lists_frame
        )
        self.main_content_left_frame = Creators.create_main_content_left_frame(
            self.file_lists_frame
        )
        self.command_bar_frame = Creators.create_command_entry_frame(
            self.main_content_left_frame
        )
        Creators.fill_command_entry_frame(self)
        self.command_execute_button.configure(command=self._execute_command)
        self.current_files_frame = Creators.create_current_files_frame(
            self.main_content_left_frame
        )
        Creators.create_current_files_header(self)
        Creators.create_current_files_table(self)
        Creators.create_recent_files_header(self)
        self.recent_files_tree_frame = Creators.create_recent_files_tree_frame(self)
        Creators.create_recent_files_treeview(self)
        Creators.create_recent_files_note_frame(self)
        Creators.create_recent_files_open_button(self)
        self.open_recent_file_button.configure(
            command=self._open_selected_recent_file,
            state="disabled",
        )
        self.recent_files_treeview.bind(
            "<<TreeviewSelect>>",
            self._recent_file_selected,
        )

        self.locks_frame = Creators.create_locks_frame(self.all_files_tab)
        self.locks_details_frame = Creators.create_locks_details_frame(
            self.all_files_tab
        )
        Creators.create_locks_treeview(self)
        Creators.create_locks_details_buttons(self)
        self.locks_treeview.bind(
            "<<TreeviewSelect>>",
            lambda _event: self._update_file_buttons(),
        )
        self.open_file_button.configure(
            command=self._open_selected_all_file,
            state="disabled",
        )
        self.view_ssot_checklist_button.configure(
            command=self._show_selected_file_metadata,
            state="disabled",
        )
        self.request_unlock_ssot_button.configure(
            command=self._request_unlock,
            state="disabled",
        )
        CreatorsSettings.create_settings_other_frame(self)
        self._create_git_settings()
        self._create_statusbar()

        Populators.populate_project_listbox(self, [])
        Populators.initialize_command_bar(self)
        Populators.populate_recent_files_treeview(self)
        Populators.populate_current_files_table(self)
        Populators.populate_locks_treeview(self)
        self.load_persistence()
        if self.selected_who is None:
            CreatorsSettings.create_settings_who_frame(self)
            Populators.populate_who_listbox(self, self.who)
            self.who_listbox.unbind("<<ListboxSelect>>")
            self.who_listbox.bind(
                "<<ListboxSelect>>",
                lambda _event: self._select_who(),
            )
            self.withdraw()
            CreatorsSettings.show_settings_window(self)
        self._update_status_bar()

    def _create_menu(self):
        menu_bar = Menu(self, tearoff=False)
        appearance_menu = Menu(menu_bar, tearoff=False)
        appearance_menu.add_command(
            label="Increase Font Size",
            command=self.increase_font_size,
        )
        appearance_menu.add_command(
            label="Decrease Font Size",
            command=self.decrease_font_size,
        )
        menu_bar.add_cascade(label="Appearance", menu=appearance_menu)
        settings_menu = Menu(menu_bar, tearoff=False)
        settings_menu.add_command(label="Settings", command=self._show_settings)
        menu_bar.add_cascade(label="Settings", menu=settings_menu)
        tools_menu = Menu(menu_bar, tearoff=False)
        tools_menu.add_command(label="Refresh", command=self.refresh_git_state)
        tools_menu.add_command(
            label="Fix Stranded Checkouts",
            command=self._show_checkouts,
        )
        tools_menu.add_command(
            label="Show Approval Log",
            command=self._show_approval_log,
        )
        tools_menu.add_command(
            label="Open Records",
            command=lambda: self._show_git_log("Fossa Records"),
        )
        tools_menu.add_command(
            label="Diagnose Git Metadata Storage",
            command=self._show_storage_diagnostic,
        )
        tools_menu.add_command(
            label="Process Pending Metadata",
            command=self._process_pending_metadata,
        )
        tools_menu.add_command(
            label="Restart Fossa",
            command=self._confirm_restart,
        )
        tools_menu.add_command(
            label="Project approvals",
            command=self._check_project_approvals,
        )
        menu_bar.add_cascade(label="Tools", menu=tools_menu)
        self.configure(menu=menu_bar)

    def _create_git_settings(self):
        frame = ttk.LabelFrame(
            self.settings_tab,
            text="GitHub metadata connection",
            padding=8,
        )
        self.git_settings_frame = frame
        frame.pack(fill="x", expand=False, padx=10, pady=(0, 8))
        frame.columnconfigure(1, weight=1)
        fields = (
            ("HTTPS repository URL", self.git_url_var),
            ("Branch", self.git_branch_var),
            ("Artist / commit name", self.git_artist_name_var),
            ("Commit email", self.git_artist_email_var),
        )
        for row, (label, variable) in enumerate(fields):
            ttk.Label(frame, text=label).grid(
                row=row,
                column=0,
                sticky="w",
                padx=(2, 8),
                pady=3,
            )
            ttk.Entry(frame, textvariable=variable).grid(
                row=row,
                column=1,
                sticky="ew",
                padx=2,
                pady=3,
            )
        ttk.Button(frame, text="Connect / Refresh", command=self._connect).grid(
            row=0,
            column=2,
            rowspan=2,
            padx=(8, 2),
            sticky="ns",
        )
        ttk.Label(
            frame,
            text="Sign-in is handled by Git Credential Manager; Fossa stores no token.",
        ).grid(row=2, column=2, rowspan=2, padx=(8, 2), sticky="w")
        ttk.Label(frame, textvariable=self.git_status_message_var).grid(
            row=4,
            column=0,
            columnspan=3,
            sticky="w",
            padx=2,
            pady=(6, 2),
        )

    def _create_statusbar(self):
        self.database_connected = self.repository is not None
        self.blender_ready = False
        Populators.update_status_bar(self)
        self.status_bar_database_connection.configure(
            textvariable=self.git_status_var
        )
        self.status_bar_blender_connection.configure(
            text="Blender path is configured in Settings",
        )

    def _select_who(self):
        selection = self.who_listbox.curselection()
        if not selection:
            return
        selected = self.who_listbox.get(selection[0])
        try:
            self.save_selected_who(selected)
        except OSError as error:
            messagebox.showerror(
                "Could not save selection",
                str(error),
                parent=self.settings_window,
            )
            return
        self.selected_who = selected
        self.who_frame.destroy()
        self.deiconify()
        self.settings_window.withdraw()
        self._update_status_bar()
        self.refresh_git_state()

    def _show_settings(self):
        self.settings_window.deiconify()
        self.settings_window.lift()
        self.settings_window.focus_set()

    def _connect(self):
        remote_url = self.git_url_var.get().strip()
        branch = self.git_branch_var.get().strip()
        artist_name = self.git_artist_name_var.get().strip()
        artist_email = self.git_artist_email_var.get().strip()
        if not all((remote_url, branch, artist_name, artist_email)):
            self.git_status_var.set("Connection failure")
            self.git_status_message_var.set(
                "Enter the repository URL, branch, artist name, and email."
            )
            return
        key = hashlib.sha256(
            f"{remote_url}\n{branch}".encode("utf-8")
        ).hexdigest()[:24]
        try:
            repository = GitMetadataRepository.connect(
                remote_url,
                self._working_tree_root / key,
                artist_name,
                artist_email,
                branch=branch,
            )
            self._save_connection_settings()
        except (GitMetadataError, OSError, ValueError) as error:
            self.git_status_var.set("Connection failure")
            self.git_status_message_var.set(f"Connection failed: {error}")
            self._update_status_bar()
            return
        self.repository = repository
        self.git_repository = repository
        if self.selected_who is None:
            self.selected_who = artist_name
        self.git_status_var.set("Git metadata connected")
        self.git_status_message_var.set(
            f"Connected to {remote_url} ({branch}). Credentials remain in Git Credential Manager."
        )
        self._start_bridge_processor()
        self.refresh_git_state()

    def _start_bridge_processor(self):
        if self._bridge_processor is not None:
            self._bridge_processor.close()
        if self._bridge is None:
            self._bridge = LocalMetadataBridge(self._bridge_database_path)
        self._bridge_processor = GitMetadataBridgeProcessor(
            self._bridge,
            self.repository,
        )
        if self._bridge_timer is None:
            self._poll_bridge()

    def _poll_bridge(self):
        if self._bridge_processor is None:
            self._bridge_timer = None
            return
        self._bridge_processor.poll()
        self._bridge_timer = self.after(250, self._poll_bridge)

    def _schedule_refresh(self):
        if self.repository is not None:
            self.refresh_git_state(show_errors=False)
        self._refresh_timer = self.after(5000, self._schedule_refresh)

    def _close(self):
        timer = getattr(self, "_refresh_timer", None)
        for timer in (timer, self._bridge_timer):
            if timer is not None:
                try:
                    self.after_cancel(timer)
                except tk.TclError:
                    pass
        if self._bridge_processor is not None:
            self._bridge_processor.close()
        self.destroy()

    def _update_status_bar(self):
        self.database_connected = self.repository is not None
        blender_path = self.blender_file_path_variable.get().strip()
        self.blender_ready = bool(blender_path and Path(blender_path).exists())
        Populators.update_status_bar(self)
        self.status_bar_database_connection.configure(
            textvariable=self.git_status_var,
            text=("Git metadata connected" if self.repository else "Git not connected"),
        )
        self.status_bar_blender_connection.configure(
            text=(
                "Blender ready"
                if self.blender_ready
                else "Set the Blender executable in Settings"
            )
        )

    @staticmethod
    def _project_from_record(project_id, record):
        structure = record.get("structure", {})
        if not isinstance(structure, dict):
            structure = {}
        pending = record.get("pending_change")
        if not isinstance(pending, dict) or pending.get("status") != "pending":
            pending = None
        else:
            pending = {
                **pending,
                "id": pending.get("request_id"),
                "current": pending.get("base_structure", structure),
                "proposed": pending.get(
                    "proposed_structure",
                    pending.get("proposed", structure),
                ),
            }
        try:
            status = Status(structure.get("status", "Not Started"))
        except ValueError:
            status = Status.NOT_STARTED
        project = Project(
            str(record.get("name", project_id)),
            status,
            str(record.get("directory_path", "")),
            scenes=structure.get("scenes", []),
            characters=structure.get("characters", []),
            props=structure.get("props", []),
            pending_change=pending,
            project_code=str(structure.get("project_code", "")),
        )
        project._id = str(project_id)
        return project

    def _rows_for_state(self, state, projects):
        artists = state.get("artists", {})
        files = state.get("files", {})
        if not isinstance(artists, dict):
            artists = {}
        if not isinstance(files, dict):
            files = {}
        current_rows = []
        recent_entries = {}
        checked_out = {}
        for artist, artist_state in artists.items():
            if not isinstance(artist_state, dict):
                continue
            current = artist_state.get("current_file")
            if isinstance(current, str) and current:
                checked_out[current] = artist
                current_rows.append((Path(current).name, str(artist)))
            for filepath in artist_state.get("recent_files", []):
                if isinstance(filepath, str) and filepath:
                    recent_entries.setdefault((filepath, str(artist)), {})
        all_paths = set(files)
        all_paths.update(filepath for filepath, _artist in recent_entries)
        all_paths.update(checked_out)
        project_records = state.get("projects", {})
        all_rows = []
        recent_rows = []
        for filepath in sorted(all_paths, key=str.casefold):
            metadata = files.get(filepath, {})
            if not isinstance(metadata, dict):
                metadata = {}
            project_name = metadata.get("project_name", "")
            if not project_name and isinstance(project_records, dict):
                for record in project_records.values():
                    if (
                        isinstance(record, dict)
                        and filepath.startswith(str(record.get("directory_path", "")))
                    ):
                        project_name = record.get("name", "")
                        break
            increment = metadata.get("increment", {})
            version = ""
            match = re.search(r"_(\d+)(?=\.blend$)", filepath, re.IGNORECASE)
            if match:
                version = match.group(1)
            details = " / ".join(
                str(metadata.get(key))
                for key in ("scene", "shot", "character", "prop", "setting")
                if metadata.get(key)
            )
            checklist = metadata.get("checklist", {})
            checklist_count = (
                sum(value is True for value in checklist.values())
                if isinstance(checklist, dict)
                else 0
            )
            file_status = str(metadata.get("status", "WIP"))
            owner = checked_out.get(filepath, "")
            row_metadata = {
                **metadata,
                "project_name": str(project_name or ""),
                "status": file_status,
                "version": version,
                "checked_out_by": owner,
                "unlock_requested": bool(metadata.get("unlock_requested", False)),
            }
            all_rows.append(
                {
                    "filepath": filepath,
                    "metadata": row_metadata,
                    "values": (
                        str(project_name or ""),
                        details,
                        version,
                        "Blender",
                        file_status,
                        str(checklist_count),
                        "1" if row_metadata["unlock_requested"] else "",
                    ),
                }
            )
            for (recent_path, artist), recent_metadata in recent_entries.items():
                if recent_path != filepath:
                    continue
                recent_rows.append(
                    {
                        "filepath": filepath,
                        "checked_out_by": owner,
                        "metadata": row_metadata,
                        "values": (
                            Path(filepath).name,
                            artist,
                            "",
                            file_status,
                        ),
                    }
                )
        return current_rows, all_rows, recent_rows

    def refresh_git_state(self, show_errors=True):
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
        self._state = state
        projects = state.get("projects", {})
        project_models = [
            self._project_from_record(project_id, record)
            for project_id, record in sorted(projects.items())
            if isinstance(record, dict)
        ] if isinstance(projects, dict) else []
        Populators.populate_project_listbox(self, project_models)
        current, all_files, recent = self._rows_for_state(state, project_models)
        Populators.populate_current_files_table(self, current)
        Populators.populate_locks_treeview(self, all_files)
        Populators.populate_recent_files_treeview(self, recent)
        self.git_status_var.set("Git metadata connected")
        self.git_status_message_var.set(
            f"Connected to {self.git_url_var.get().strip()}."
        )
        self._update_status_bar()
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
                self.refresh_git_state(show_errors=False)
                return True

            CreatorsProjects.show_project_change_approval_dialog(
                self,
                change,
                decide,
            )
            return

    def _update_file_buttons(self):
        selection = self.locks_treeview.selection()
        selected = bool(selection)
        filepath = (
            self.all_files_paths.get(selection[0])
            if selected
            else None
        )
        blender_path = self.blender_file_path_variable.get().strip()
        self.open_file_button.configure(
            state=(
                "normal"
                # TODO: Ask Blender to verify share paths; Fossa should not stat network assets.
                if filepath and Path(filepath).is_file() and self.repository and blender_path
                else "disabled"
            )
        )
        self.view_ssot_checklist_button.configure(
            state="normal" if selected else "disabled"
        )

    def _checkout_and_launch(self, filepath, metadata=None):
        if self.repository is None or not self.selected_who:
            messagebox.showerror(
                "Git is not connected",
                "Connect to the Git metadata repository in Settings first.",
                parent=self.main_window,
            )
            return
        # TODO: Move this existence check into Blender and report load failures through open_failure.
        if not Path(filepath).is_file():
            messagebox.showerror(
                "File unavailable",
                f"Blender file is unavailable: {filepath}",
                parent=self.main_window,
            )
            return
        request_id = uuid4().hex
        reserved = False
        try:
            self.repository.transact_checkout(
                request_id,
                self.selected_who,
                filepath,
            )
            reserved = True
            executable = self.blender_file_path_variable.get().strip()
            if sys.platform == "darwin" and executable.endswith(".app"):
                subprocess.Popen(["open", "-a", executable, filepath])
            else:
                subprocess.Popen([executable, filepath])
        except (GitMetadataError, OSError, ValueError) as error:
            message = str(error)
            if reserved:
                try:
                    self.repository.transact_checkin(
                        uuid4().hex,
                        self.selected_who,
                        filepath,
                    )
                except (GitMetadataError, OSError, ValueError) as rollback_error:
                    message += (
                        "\nThe checkout reservation could not be released: "
                        f"{rollback_error}"
                    )
            messagebox.showerror(
                "Could not open Blender file",
                message,
                parent=self.main_window,
            )
            return
        self.git_status_message_var.set(f"Reserved checkout for {Path(filepath).name}.")
        self.refresh_git_state(show_errors=False)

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
        popup = tk.Toplevel(self.main_window)
        popup.title(f"File metadata - {Path(filepath).name}")
        popup.geometry("560x440")
        popup.transient(self.main_window)
        body = ttk.Frame(popup, padding=10)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=filepath, wraplength=520).pack(anchor="w", pady=(0, 8))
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
        # TODO: Add SSOT unlock proposals and approval transitions to Git metadata.
        messagebox.showinfo(
            "Unlock approval",
            "SSOT unlock approvals are not yet available in the Git metadata schema.",
            parent=self.main_window,
        )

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
        # TODO: Add a safe stale-checkout release flow that confirms Blender is no longer editing the file.
        if self.repository is None:
            messagebox.showerror(
                "Git is not connected",
                "Connect to the metadata repository in Settings first.",
                parent=self.main_window,
            )
            return
        artists = self._state.get("artists", {})
        rows = [
            f"{artist}: {data.get('current_file')}"
            for artist, data in artists.items()
            if isinstance(data, dict) and data.get("current_file")
        ] if isinstance(artists, dict) else []
        return self._show_text_popup(
            "Current Checkouts",
            "\n".join(rows) if rows else "No active checkouts.",
        )

    def _show_approval_log(self):
        lines = []
        projects = self._state.get("projects", {})
        if isinstance(projects, dict):
            for project_id, project in projects.items():
                if not isinstance(project, dict):
                    continue
                lines.append(str(project.get("name", project_id)))
                for change in project.get("change_history", []):
                    if isinstance(change, dict):
                        lines.append(
                            f"  {change.get('status', 'unknown')}: "
                            f"{change.get('requester', 'unknown')} "
                            f"(approvals: {', '.join(change.get('approvals', []))})"
                        )
        return self._show_text_popup(
            "Approval Log",
            "\n".join(lines) if lines else "No approval activity logged.",
        )

    def _show_git_log(self, title):
        if self.repository is None:
            return self._show_text_popup(
                title,
                "Connect to Git in Settings to view records.",
            )
        try:
            records = self.repository._run_git(
                "log",
                "-25",
                "--date=iso",
                "--format=%h %ad %an%n    %s%n    %(trailers)",
            ).stdout
        except GitMetadataError as error:
            records = f"Could not read Git records: {error}"
        return self._show_text_popup(title, records or "No Git records yet.")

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
        # TODO: Relaunch the current Fossa command instead of only closing the window.
        if messagebox.askyesno(
            "Restart Fossa",
            "Close Fossa now? Reopen it from your usual launcher.",
            parent=self.main_window,
        ):
            self._close()

    def _execute_command(self):
        action = self.command_action_var.get()
        project_name = self.command_project_var.get()
        try:
            if action == "Action" or project_name == "Project":
                raise ValueError("Choose an action and project before continuing.")
            project = next(
                (
                    project
                    for project in self.projects
                    if project.name == project_name
                ),
                None,
            )
            if project is None:
                raise ValueError("The selected project is no longer available.")
            if action not in Populators.ACTIONS:
                raise ValueError(f"Unknown Blender action {action!r}.")

            needs_scene = (
                action
                in Populators.SCENE_ONLY_ACTIONS
                | Populators.SHOT_ACTIONS
                | Populators.PROP_ACTIONS
            )
            selected_level = (
                Populators.selected_command_level(self)
                if needs_scene
                else None
            )
            scene = selected_level["name"] if selected_level is not None else None
            shot = self.command_shot_var.get()
            character = self.command_character_var.get()
            prop = self.command_prop_var.get()
            setting = self.command_setting_var.get()

            if action in Populators.CHARACTER_ACTIONS and character == "Character":
                raise ValueError("Choose a character before continuing.")
            if action in Populators.PROP_ACTIONS and prop == "Prop":
                raise ValueError("Choose a prop before continuing.")
            if needs_scene and scene is None:
                raise ValueError("Choose a scene before continuing.")
            if action in Populators.SCENE_ONLY_ACTIONS | Populators.PROP_ACTIONS:
                if setting == "Setting":
                    raise ValueError("Choose a setting before continuing.")
            if action in Populators.SHOT_ACTIONS and shot == "Shot":
                raise ValueError("Choose a shot before continuing.")
            if not self.blender_ready:
                raise ValueError("Choose a valid Blender executable in Settings.")

            blender_file = BlenderFile(
                project,
                action,
                scene=scene,
                shot=shot if action in Populators.SHOT_ACTIONS else None,
                character=(
                    character if action in Populators.CHARACTER_ACTIONS else None
                ),
                setting=(
                    setting
                    if action
                    in Populators.SCENE_ONLY_ACTIONS | Populators.PROP_ACTIONS
                    else None
                ),
                prop=prop if action in Populators.PROP_ACTIONS else None,
            )
            filepath = blender_file.get_path(
                project.directory_path,
                project.project_code,
            )
            if not filepath.is_absolute():
                raise ValueError(
                    "The project directory must be an absolute path."
                )
            bridge = self._ensure_local_bridge()
            command_id = bridge.enqueue_blender_command(
                "create_file",
                {
                    "filepath": str(filepath),
                    "checklist": blender_file.checklist,
                },
            )
            executable = self.blender_file_path_variable.get().strip()
            if sys.platform == "darwin" and executable.endswith(".app"):
                command = [
                    "open",
                    "-a",
                    executable,
                    "--args",
                    "--",
                    "--fossa-command-id",
                    command_id,
                ]
            else:
                command = [
                    executable,
                    "--",
                    "--fossa-command-id",
                    command_id,
                ]
            try:
                subprocess.Popen(command)
            except OSError as error:
                bridge.fail_queued_blender_command(command_id, error)
                raise
        except (OSError, ValueError, TypeError) as error:
            messagebox.showerror(
                "Could not create Blender file",
                str(error),
                parent=self.main_window,
            )
            self._update_command_status(str(error))
            return

        self._update_command_status(
            f"Waiting for Blender to create {Path(filepath).name}."
        )
        self._poll_blender_command(command_id, time.monotonic())

    def _update_command_status(self, message):
        self.command_status_var.set(message)

    def _ensure_local_bridge(self):
        if self._bridge is None:
            self._bridge = LocalMetadataBridge(self._bridge_database_path)
        return self._bridge

    def _poll_blender_command(self, command_id, started_at):
        try:
            command = self._ensure_local_bridge().get_blender_command(command_id)
        except (OSError, sqlite3.Error, ValueError) as error:
            message = f"Could not read Blender command status: {error}"
            self._update_command_status(message)
            messagebox.showerror(
                "Could not read Blender command status",
                message,
                parent=self.main_window,
            )
            return

        if command is None:
            message = "Blender command disappeared from the local queue."
            self._update_command_status(message)
            messagebox.showerror(
                "Blender command unavailable",
                message,
                parent=self.main_window,
            )
            return
        if command["status"] == "completed":
            filepath = command["response"]["result"]["filepath"]
            self._update_command_status(
                f"Blender created {Path(filepath).name}."
            )
            if self.repository is not None:
                self.refresh_git_state(show_errors=False)
            return
        if command["status"] == "failed":
            error = command["response"].get("error", "Blender could not create the file.")
            self._update_command_status(str(error))
            messagebox.showerror(
                "Could not create Blender file",
                str(error),
                parent=self.main_window,
            )
            return
        if time.monotonic() - started_at >= 90 and command["status"] == "queued":
            message = (
                "Blender did not respond to the create-file command. "
                "Confirm the Fossa Blender connector is enabled."
            )
            try:
                cancelled = self._ensure_local_bridge().fail_queued_blender_command(
                    command_id,
                    message,
                )
            except (OSError, sqlite3.Error, ValueError) as error:
                message += f"\nCould not cancel the queued command: {error}"
                cancelled = True
            if not cancelled:
                self.after(
                    500,
                    lambda: self._poll_blender_command(command_id, started_at),
                )
                return
            self._update_command_status(message)
            messagebox.showerror(
                "Blender did not respond",
                message,
                parent=self.main_window,
            )
            return
        if command["status"] == "processing":
            # TODO: Add a processing lease so a crashed Blender instance can be distinguished from a slow save.
            self._update_command_status("Blender is still saving the new file.")
            self.after(
                5000,
                lambda: self._poll_blender_command(command_id, started_at),
            )
            return
        self.after(
            500,
            lambda: self._poll_blender_command(command_id, started_at),
        )

    def _close(self):
        timer = getattr(self, "_refresh_timer", None)
        if timer is not None:
            try:
                self.after_cancel(timer)
            except tk.TclError:
                pass
        if self._bridge_processor is not None:
            self._bridge_processor.close()
        self.destroy()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fossa Git metadata GUI")
    parser.add_argument(
        "--test-harness",
        action="store_true",
        help="launch the original Fossa interface against a temporary local Git remote",
    )
    arguments = parser.parse_args(argv)
    if arguments.test_harness:
        from gui.test_harness import GitTestHarnessWorkspace

        workspace = GitTestHarnessWorkspace()
        try:
            application = FossaTestHarnessApp(
                workspace.repository,
                test_harness=True,
            )
            application.mainloop()
        finally:
            workspace.close()
        return
    application = FossaTestHarnessApp()
    application.mainloop()


def test_harness_main():
    return main(["--test-harness"])


if __name__ == "__main__":
    main()
