from copy import deepcopy
from pathlib import Path
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import uuid

from db.project_structure import ProjectStructure
from methods.ProjectStructureActions import ProjectStructureActions
from methods.ProjectStructureDialogs import ProjectStructureDialogs
from objects.Project import Status


class ProjectStructureEditor:
    def __init__(self, ref, project):
        self.ref = ref
        self.project = project
        self.dialog = None
        self.base_structure = None
        self.draft = None
        self.actions = ProjectStructureActions(self)

    def show(self):
        try:
            if not self._load_draft():
                return
        except (OSError, ValueError) as error:
            messagebox.showerror(
                "Could not load project draft",
                str(error),
                parent=self.ref.projects_tab,
            )
            return
        self._build_dialog()

    def _canonical_structure(self):
        return {
            "scenes": deepcopy(self.project.scenes),
            "characters": list(self.project.characters),
            "props": list(self.project.props),
            "status": self.project.status.value,
            "project_code": self.project.project_code,
            "script_path": self.project.script_path,
            "storyboard_path": self.project.storyboard_path,
        }

    @staticmethod
    def validate_shared_file_path(filepath, network_root, label):
        if not isinstance(filepath, str) or not filepath.strip():
            raise ValueError(f"Choose a shared-drive file for {label}.")
        if not isinstance(network_root, str) or not network_root.strip():
            raise ValueError("Configure Network Folder in Settings.")
        root = Path(network_root).expanduser().resolve()
        if not root.is_dir():
            raise ValueError(f"Configured Network Folder is unavailable: {root}")
        path = Path(filepath).expanduser().resolve()
        if not path.is_relative_to(root):
            raise ValueError(
                f"{label} must be located under the configured Network Folder."
            )
        if path.suffix.casefold() not in ProjectStructure.PROJECT_FILE_EXTENSIONS:
            extensions = ", ".join(sorted(ProjectStructure.PROJECT_FILE_EXTENSIONS))
            raise ValueError(f"{label} must use one of: {extensions}")
        if not path.is_file():
            raise ValueError(f"{label} file does not exist: {path}")
        return path

    def _load_draft(self):
        canonical = self._canonical_structure()
        cached = self.ref.get_project_structure_draft(self.project.id)
        if cached is not None:
            cached.update(
                ProjectStructure.Normalize(
                    cached,
                    default_status=self.project.status.value,
                    default_project_code=self.project.project_code,
                )
            )
            cached["base_structure"] = ProjectStructure.Normalize(
                cached.get("base_structure", canonical),
                default_status=self.project.status.value,
                default_project_code=self.project.project_code,
            )
        if cached is not None and cached.get("base_structure", canonical) != canonical:
            try:
                self.ref.clear_project_structure_draft(self.project.id)
            except (OSError, ValueError) as error:
                raise OSError(
                    "The saved project draft is stale and could not be removed. "
                    "Your project structure was not changed."
                ) from error
            cached = None
        self.base_structure = deepcopy(canonical)
        self.draft = {
            "scenes": deepcopy(
                cached.get("scenes", self.project.scenes)
                if cached is not None
                else self.project.scenes
            ),
            "characters": list(
                cached.get("characters", self.project.characters)
                if cached is not None
                else self.project.characters
            ),
            "props": list(
                cached.get("props", self.project.props)
                if cached is not None
                else self.project.props
            ),
            "status": (
                cached.get("status", self.project.status.value)
                if cached is not None
                else self.project.status.value
            ),
            "project_code": (
                cached.get("project_code", self.project.project_code)
                if cached is not None
                else self.project.project_code
            ),
            "script_path": (
                cached.get("script_path", self.project.script_path)
                if cached is not None
                else self.project.script_path
            ),
            "storyboard_path": (
                cached.get("storyboard_path", self.project.storyboard_path)
                if cached is not None
                else self.project.storyboard_path
            ),
        }
        return True

    def _build_dialog(self):
        ref = self.ref
        self.dialog = tk.Toplevel(ref.projects_tab)
        self.dialog.title(f"Project Structure - {self.project.name}")
        self.dialog.transient(ref.projects_tab)
        self.dialog.geometry("1250x650")
        self.dialog.minsize(1000, 500)
        self.dialog.grab_set()

        status_frame = ttk.Frame(self.dialog)
        status_frame.pack(fill="x", padx=12, pady=(10, 0))
        ttk.Label(status_frame, text="Project Status").pack(
            side="left",
            padx=(0, 8),
        )
        self.status_var = tk.StringVar(value=self.draft["status"])
        self.status_menu = ttk.Combobox(
            status_frame,
            textvariable=self.status_var,
            values=[status.value for status in Status],
            state="readonly",
            width=18,
        )
        self.status_menu.pack(side="left")
        self.status_menu.bind(
            "<<ComboboxSelected>>",
            self._update_status_draft,
        )
        ttk.Label(status_frame, text="Project Code").pack(
            side="left",
            padx=(16, 8),
        )
        self.project_code_var = tk.StringVar(value=self.draft["project_code"])
        project_code_entry = ttk.Entry(
            status_frame,
            textvariable=self.project_code_var,
            width=8,
        )
        project_code_entry.pack(side="left")
        project_code_entry.bind(
            "<FocusOut>",
            self._update_project_code_draft,
        )
        project_code_entry.bind(
            "<Return>",
            self._update_project_code_draft,
        )

        shared_files_frame = ttk.LabelFrame(
            self.dialog,
            text="Shared Project Files",
            padding=8,
        )
        shared_files_frame.pack(fill="x", padx=12, pady=(8, 0))
        shared_files_frame.columnconfigure(1, weight=1)
        self.script_path_var = tk.StringVar(value=self.draft["script_path"])
        self.storyboard_path_var = tk.StringVar(value=self.draft["storyboard_path"])
        for row, (label, field, variable) in enumerate(
            (
                ("Script", "script_path", self.script_path_var),
                ("Storyboard", "storyboard_path", self.storyboard_path_var),
            )
        ):
            ttk.Label(shared_files_frame, text=label).grid(
                row=row,
                column=0,
                sticky="w",
                padx=(2, 8),
                pady=3,
            )
            entry = ttk.Entry(shared_files_frame, textvariable=variable)
            entry.grid(row=row, column=1, sticky="ew", padx=2, pady=3)
            entry.bind("<FocusOut>", self._update_project_file_draft)
            entry.bind("<Return>", self._update_project_file_draft)
            ttk.Button(
                shared_files_frame,
                text="Browse",
                command=lambda _field=field, _label=label: (
                    self._choose_project_file(_field, _label)
                ),
            ).grid(row=row, column=2, padx=(8, 2), pady=3)

        columns = ttk.Frame(self.dialog)
        columns.pack(fill="both", expand=True, padx=8, pady=8)
        for column in range(5):
            columns.columnconfigure(column, weight=1, uniform="structure")
        columns.rowconfigure(0, weight=1)

        frames = {
            "characters": ttk.LabelFrame(columns, text="Characters"),
            "props": ttk.LabelFrame(columns, text="Props"),
            "scenes": ttk.LabelFrame(columns, text="Levels"),
            "shots": ttk.LabelFrame(columns, text="Shots"),
            "settings": ttk.LabelFrame(columns, text="Settings"),
        }
        for column, key in enumerate(
            ("characters", "props", "scenes", "shots", "settings")
        ):
            frames[key].grid(row=0, column=column, sticky="nsew", padx=4)
        self.character_listbox = tk.Listbox(
            frames["characters"],
            exportselection=False,
        )
        self.prop_listbox = tk.Listbox(frames["props"], exportselection=False)
        self.scene_listbox = tk.Listbox(frames["scenes"], exportselection=False)
        self.shot_listbox = tk.Listbox(frames["shots"], exportselection=False)
        self.setting_listbox = tk.Listbox(
            frames["settings"],
            exportselection=False,
        )
        for listbox in (
            self.character_listbox,
            self.prop_listbox,
            self.scene_listbox,
            self.shot_listbox,
            self.setting_listbox,
        ):
            listbox.pack(fill="both", expand=True, padx=5, pady=5)

        self._add_controls(
            frames["characters"],
            self.actions.add_character,
            lambda: self.actions.add_bulk_names("Characters", "characters"),
            self.actions.rename_character,
            self.actions.remove_character,
        )
        self._add_controls(
            frames["props"],
            self.actions.add_prop,
            lambda: self.actions.add_bulk_names("Props", "props"),
            self.actions.rename_prop,
            self.actions.remove_prop,
        )
        self._add_controls(
            frames["scenes"],
            self.actions.add_scene,
            self.actions.add_bulk_scenes,
            self.actions.rename_scene,
            self.actions.remove_scene,
        )
        self._add_controls(
            frames["shots"],
            self.actions.add_shot,
            self.actions.add_bulk_shots,
            self.actions.rename_shot,
            self.actions.remove_shot,
        )
        self._add_controls(
            frames["settings"],
            self.actions.add_setting,
            None,
            self.actions.rename_setting,
            self.actions.remove_setting,
        )
        self.grayboxing_ready_button = ttk.Button(
            frames["scenes"],
            text="Ready for Grayboxing Phase",
            command=self._request_grayboxing_ready,
            state="disabled",
        )
        self.grayboxing_ready_button.pack(fill="x", padx=5, pady=(0, 5))
        self.scene_listbox.bind(
            "<<ListboxSelect>>",
            self._on_level_selected,
        )
        self._refresh_lists(
            scene_name=self.draft["scenes"][0]["name"] if self.draft["scenes"] else None
        )

        footer = ttk.Frame(self.dialog)
        footer.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Button(
            footer,
            text="Discard Draft",
            command=self._discard_draft,
        ).pack(side="left")
        ttk.Button(
            footer,
            text="Request Approval",
            command=self._submit_for_approval,
            style="Approve.TButton",
        ).pack(side="right")
        ttk.Button(
            footer,
            text="Close",
            command=self.dialog.destroy,
        ).pack(side="right", padx=(0, 5))

    def _discard_draft(self):
        try:
            self.ref.clear_project_structure_draft(self.project.id)
        except (OSError, ValueError) as error:
            messagebox.showerror(
                "Could not discard project draft",
                str(error),
                parent=self.dialog,
            )
            return
        self.dialog.destroy()
        from methods.CreatorsProjectDetails import CreatorsProjectDetails

        CreatorsProjectDetails.show_project_details(self.ref)

    @staticmethod
    def _add_controls(
        parent, add_command, bulk_command, rename_command, remove_command
    ):
        controls = ttk.Frame(parent)
        controls.pack(fill="x", padx=5, pady=(0, 5))
        for label, command in (
            ("Add", add_command),
            ("Bulk Add", bulk_command),
            ("Rename", rename_command),
            ("Remove", remove_command),
        ):
            if command is None:
                continue
            ttk.Button(
                controls,
                text=label,
                command=command,
            ).pack(side="top", fill="x", pady=2)

    def persist_draft(
        self,
        updated,
        selected_scene=None,
        selected_shot=None,
        selected_character=None,
        selected_prop=None,
        setting_name=None,
        refresh_lists=True,
    ):
        try:
            self.ref.save_project_structure_draft(
                self.project.id,
                {
                    "scenes": updated["scenes"],
                    "characters": updated["characters"],
                    "props": updated["props"],
                    "status": updated["status"],
                    "project_code": updated["project_code"],
                    "script_path": updated["script_path"],
                    "storyboard_path": updated["storyboard_path"],
                    "base_structure": self.base_structure,
                    "state": "draft",
                    "request_id": None,
                },
            )
        except (OSError, TypeError, ValueError) as error:
            messagebox.showerror(
                "Could not save project draft",
                str(error),
                parent=self.dialog,
            )
            return False

        self.draft = updated
        if refresh_lists:
            self._refresh_lists(
                selected_scene,
                selected_shot,
                selected_character,
                selected_prop,
                setting_name,
            )
        self.ref.project_structure_status_label.configure(
            text="Unsubmitted draft saved locally"
        )
        self.ref.project_structure_discard_button.configure(state="normal")
        return True

    def _choose_project_file(self, field, label):
        network_root = self.ref.network_base_path_variable.get().strip()
        try:
            root = Path(network_root).expanduser().resolve()
            if not root.is_dir():
                raise ValueError(f"Configured Network Folder is unavailable: {root}")
        except (OSError, RuntimeError, ValueError) as error:
            messagebox.showerror(
                "Could not choose shared project file",
                str(error),
                parent=self.dialog,
            )
            return
        filepath = filedialog.askopenfilename(
            parent=self.dialog,
            title=f"Select {label}",
            initialdir=str(root),
            filetypes=(
                ("Project files", "*.pdf *.ai *.fadein"),
                ("All files", "*"),
            ),
        )
        if not filepath:
            return
        try:
            filepath = str(
                self.validate_shared_file_path(
                    filepath,
                    network_root,
                    label,
                )
            )
        except (OSError, RuntimeError, ValueError) as error:
            messagebox.showerror(
                "Invalid shared project file",
                str(error),
                parent=self.dialog,
            )
            return
        variable = (
            self.script_path_var if field == "script_path" else self.storyboard_path_var
        )
        variable.set(filepath)
        self._update_project_file_draft()

    def _update_project_file_draft(self, _event=None):
        updated = deepcopy(self.draft)
        updated["script_path"] = self.script_path_var.get().strip()
        updated["storyboard_path"] = self.storyboard_path_var.get().strip()
        self.persist_draft(updated, refresh_lists=False)

    def selected_value(self, listbox):
        selection = listbox.curselection()
        return listbox.get(selection[0]) if selection else None

    @staticmethod
    def display_scene(level):
        return (
            f'{level["name"]} - {level["subtitle"]}'
            if level.get("subtitle")
            else level["name"]
        )

    def selected_scene(self):
        selected = self.selected_value(self.scene_listbox)
        return next(
            (
                level
                for level in self.draft["scenes"]
                if self.display_scene(level) == selected
            ),
            None,
        )

    def _refresh_shots(self, scene_name=None, shot_name=None):
        self.shot_listbox.delete(0, tk.END)
        level = next(
            (item for item in self.draft["scenes"] if item["name"] == scene_name),
            None,
        )
        if level is None:
            return
        ordered_shots = ProjectStructure.SortShots(level["shots"])
        for shot in ordered_shots:
            self.shot_listbox.insert(tk.END, shot)
        if shot_name in ordered_shots:
            index = ordered_shots.index(shot_name)
            self.shot_listbox.selection_set(index)
            self.shot_listbox.activate(index)

    def _refresh_settings(self, scene_name=None, setting_name=None):
        self.setting_listbox.delete(0, tk.END)
        level = next(
            (item for item in self.draft["scenes"] if item["name"] == scene_name),
            None,
        )
        if level is None:
            return
        for setting in level["settings"]:
            self.setting_listbox.insert(tk.END, setting)
        if setting_name in level["settings"]:
            index = level["settings"].index(setting_name)
            self.setting_listbox.selection_set(index)
            self.setting_listbox.activate(index)

    def _on_level_selected(self, _event=None):
        level = self.selected_scene()
        scene_name = level["name"] if level is not None else None
        self._refresh_shots(scene_name)
        self._refresh_settings(scene_name)
        self._refresh_grayboxing_button()

    def _refresh_grayboxing_button(self):
        level = self.selected_scene()
        approved = level is not None and any(
            approved_level["name"] == level["name"]
            and approved_level.get("grayboxing_ready", False)
            for approved_level in self.project.scenes
        )
        if level is None:
            self.grayboxing_ready_button.configure(
                text="Ready for Grayboxing Phase",
                state="disabled",
            )
        elif approved:
            self.grayboxing_ready_button.configure(
                text="Grayboxing Ready",
                state="disabled",
            )
        else:
            self.grayboxing_ready_button.configure(
                text="Ready for Grayboxing Phase",
                state="normal",
            )

    def _request_grayboxing_ready(self):
        level = self.selected_scene()
        if level is None:
            return
        updated = deepcopy(self.draft)
        for scene in updated["scenes"]:
            if scene["name"] == level["name"]:
                scene["grayboxing_ready"] = True
        if not self.persist_draft(
            updated,
            level["name"],
            self.selected_value(self.shot_listbox),
            self.selected_value(self.character_listbox),
            self.selected_value(self.prop_listbox),
            self.selected_value(self.setting_listbox),
        ):
            return
        self._submit_for_approval()

    def _refresh_lists(
        self,
        scene_name=None,
        shot_name=None,
        character_name=None,
        prop_name=None,
        setting_name=None,
    ):
        self.scene_listbox.delete(0, tk.END)
        self.draft["scenes"].sort(
            key=lambda level: int(level["name"]),
        )
        for level in self.draft["scenes"]:
            self.scene_listbox.insert(tk.END, self.display_scene(level))
        if scene_name in [level["name"] for level in self.draft["scenes"]]:
            index = next(
                index
                for index, level in enumerate(self.draft["scenes"])
                if level["name"] == scene_name
            )
            self.scene_listbox.selection_set(index)
            self.scene_listbox.activate(index)
            self._refresh_shots(scene_name, shot_name)
            self._refresh_settings(scene_name, setting_name)
        else:
            self._refresh_shots()
            self._refresh_settings()

        self.character_listbox.delete(0, tk.END)
        for character in self.draft["characters"]:
            self.character_listbox.insert(tk.END, character)
        if character_name in self.draft["characters"]:
            index = self.draft["characters"].index(character_name)
            self.character_listbox.selection_set(index)
            self.character_listbox.activate(index)

        self.prop_listbox.delete(0, tk.END)
        for prop in self.draft["props"]:
            self.prop_listbox.insert(tk.END, prop)
        if prop_name in self.draft["props"]:
            index = self.draft["props"].index(prop_name)
            self.prop_listbox.selection_set(index)
            self.prop_listbox.activate(index)
        self._refresh_grayboxing_button()

    def prompt_name(self, title, prompt, initial_value=""):
        return ProjectStructureDialogs.prompt_text(
            self.dialog,
            self.ref,
            title,
            prompt,
            initial_value,
        )

    def prompt_scene(self, title, level=None):
        return ProjectStructureDialogs.prompt_scene(
            self.dialog,
            self.ref,
            title,
            level,
        )

    def prompt_bulk(self, title, prompt):
        return ProjectStructureDialogs.prompt_bulk(
            self.dialog,
            self.ref,
            title,
            prompt,
        )

    def _update_status_draft(self, _event):
        new_status = self.status_var.get()
        if new_status == self.draft["status"]:
            return
        updated = deepcopy(self.draft)
        updated["status"] = new_status
        level = self.selected_scene()
        self.persist_draft(
            updated,
            level["name"] if level is not None else None,
            self.selected_value(self.shot_listbox),
            self.selected_value(self.character_listbox),
            self.selected_value(self.prop_listbox),
            self.selected_value(self.setting_listbox),
        )

    def _update_project_code_draft(self, _event=None):
        project_code = self.project_code_var.get()
        if project_code == self.draft["project_code"]:
            return
        updated = deepcopy(self.draft)
        updated["project_code"] = project_code
        selected_scene = self.selected_scene()
        self.persist_draft(
            updated,
            selected_scene["name"] if selected_scene is not None else None,
            self.selected_value(self.shot_listbox),
            self.selected_value(self.character_listbox),
            self.selected_value(self.prop_listbox),
            self.selected_value(self.setting_listbox),
        )

    @staticmethod
    def request_approval(ref, project, proposed, base_structure, parent):
        repository = getattr(ref, "git_repository", None)
        if repository is None:
            messagebox.showerror(
                "Git repository unavailable",
                "Connect to the Git metadata repository before requesting approval.",
                parent=parent,
            )
            return False

        request_id = str(uuid.uuid4())
        pending_draft = {
            **deepcopy(proposed),
            "base_structure": deepcopy(base_structure),
            "state": "pending",
            "request_id": request_id,
        }
        try:
            ref.save_project_structure_draft(project.id, pending_draft)
            repository.transact_submit_project_change(
                request_id,
                project.id,
                request_id,
                ref.selected_who,
                base_structure,
                proposed,
            )
        except (OSError, RuntimeError, TypeError, ValueError) as error:
            try:
                ref.save_project_structure_draft(
                    project.id,
                    {
                        **deepcopy(proposed),
                        "base_structure": deepcopy(base_structure),
                        "state": "draft",
                        "request_id": None,
                    },
                )
            except (OSError, TypeError, ValueError) as cache_error:
                print(
                    f"Failed to restore local project draft: {cache_error}",
                    file=sys.stderr,
                )
            messagebox.showerror(
                "Could not request approval",
                str(error),
                parent=parent,
            )
            return False

        ref.project_structure_status_label.configure(
            text="Your project changes are awaiting approval (0/2 approvals)"
        )
        ref.project_structure_button.configure(state="disabled")
        ref.refresh_git_state()
        return True

    def _submit_for_approval(self):
        updated = deepcopy(self.draft)
        for field, label, variable in (
            ("script_path", "Script", self.script_path_var),
            ("storyboard_path", "Storyboard", self.storyboard_path_var),
        ):
            value = variable.get().strip()
            if value and value != getattr(self.project, field):
                try:
                    value = str(
                        self.validate_shared_file_path(
                            value,
                            self.ref.network_base_path_variable.get(),
                            label,
                        )
                    )
                except (OSError, RuntimeError, ValueError) as error:
                    messagebox.showerror(
                        f"Invalid {label.lower()} file",
                        str(error),
                        parent=self.dialog,
                    )
                    return
            updated[field] = value
        if updated != self.draft and not self.persist_draft(
            updated,
            refresh_lists=False,
        ):
            return

        project_code = self.project_code_var.get()
        if project_code != self.draft["project_code"]:
            updated = deepcopy(self.draft)
            updated["project_code"] = project_code
            selected_scene = self.selected_scene()
            if not self.persist_draft(
                updated,
                selected_scene["name"] if selected_scene is not None else None,
                self.selected_value(self.shot_listbox),
                self.selected_value(self.character_listbox),
                self.selected_value(self.prop_listbox),
                self.selected_value(self.setting_listbox),
            ):
                return

        canonical = self._canonical_structure()
        if self.base_structure != canonical:
            messagebox.showerror(
                "Draft is out of date",
                "The project changed after this draft was started. Discard the draft and reopen the editor.",
                parent=self.dialog,
            )
            return
        if self.draft == canonical:
            messagebox.showinfo(
                "No changes",
                "There are no project structure changes to submit.",
                parent=self.dialog,
            )
            return
        if self.request_approval(
            self.ref,
            self.project,
            self.draft,
            self.base_structure,
            self.dialog,
        ):
            self.dialog.destroy()
