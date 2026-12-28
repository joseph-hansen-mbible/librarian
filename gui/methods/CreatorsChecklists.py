from copy import deepcopy
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from uuid import uuid4

from db.git_metadata_prototype import GitMetadataConflict, GitMetadataError
from gui.objects.BlenderFile import (
    BlenderFileActions,
    ProjectResolutionError,
    character_checklist_key,
    infer_file_metadata,
    normalize_checklist_definitions,
    project_id_for_filepath,
)

ALL_PROJECTS = "All Projects"


class CreatorsChecklists:
    @staticmethod
    def create_checklists_tab(ref, notebook):
        tab = ttk.Frame(notebook)
        notebook.add(tab, text="Checklists")
        content = ttk.Frame(tab, padding=8)
        content.pack(fill="both", expand=True)
        content.columnconfigure(0, weight=1)
        content.columnconfigure(2, weight=1)
        content.rowconfigure(0, weight=1)

        ssot_panel = ttk.LabelFrame(content, text="SSOT Checklists", padding=8)
        ssot_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        ssot_panel.columnconfigure(1, weight=1)
        ssot_panel.rowconfigure(0, weight=1)
        separator = ttk.Separator(content, orient=tk.VERTICAL)
        separator.grid(row=0, column=1, sticky="ns", padx=4)
        specific_panel = ttk.LabelFrame(
            content,
            text="Specific Character Checklists",
            padding=8,
        )
        specific_panel.grid(row=0, column=2, sticky="nsew", padx=(5, 0))
        specific_panel.columnconfigure(1, weight=1)
        specific_panel.rowconfigure(1, weight=1)
        project_filter_var = tk.StringVar(value=ALL_PROJECTS)
        project_filter = ttk.Combobox(
            specific_panel,
            textvariable=project_filter_var,
            state="readonly",
        )
        project_filter.grid(
            row=0,
            column=0,
            columnspan=2,
            sticky="ew",
            pady=(0, 6),
        )

        ssot_list = CreatorsChecklists._create_list_selector(
            ssot_panel,
            width=28,
            row=0,
            column=0,
        )
        ssot_details = CreatorsChecklists._create_details(
            ssot_panel,
            row=0,
            column=1,
        )
        specific_list = CreatorsChecklists._create_list_selector(
            specific_panel,
            width=24,
            row=1,
            column=0,
        )
        specific_buttons = ttk.Frame(specific_panel)
        specific_buttons.grid(row=2, column=0, sticky="ew", pady=(5, 0))
        specific_details = CreatorsChecklists._create_details(
            specific_panel,
            row=1,
            column=1,
        )

        status_var = tk.StringVar(value="")
        status_label = ttk.Label(content, textvariable=status_var, anchor="w")
        status_label.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(8, 2))
        footer = ttk.Frame(content)
        footer.grid(row=2, column=0, columnspan=3, sticky="ew")
        reload_button = ttk.Button(footer, text="Discard Draft and Reload")
        reload_button.pack(side="left")
        request_button = ttk.Button(footer, text="Request Two Approvals")
        request_button.pack(side="right")

        editor = {
            "ref": ref,
            "tab": tab,
            "ssot_list": ssot_list,
            "ssot_details": ssot_details,
            "specific_list": specific_list,
            "specific_details": specific_details,
            "project_filter": project_filter,
            "project_filter_var": project_filter_var,
            "project_choices": {},
            "status_var": status_var,
            "request_button": request_button,
            "reload_button": reload_button,
            "specific_buttons": specific_buttons,
        }
        CreatorsChecklists._install_editor(editor)
        ref.checklists_editor = editor
        ref.checklists_tab = tab
        CreatorsChecklists.refresh_editor(ref)
        return tab

    @staticmethod
    def _create_list_selector(parent, width, row, column):
        frame = ttk.Frame(parent, width=190)
        frame.grid(row=row, column=column, sticky="nsew", padx=(0, 8))
        frame.grid_propagate(False)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        selector = tk.Listbox(frame, width=width, exportselection=False)
        scrollbar = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=selector.yview)
        selector.configure(yscrollcommand=scrollbar.set)
        selector.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        return selector

    @staticmethod
    def _create_details(parent, row, column):
        details = ttk.Frame(parent)
        details.grid(row=row, column=column, sticky="nsew")
        details.columnconfigure(0, weight=1)
        details.rowconfigure(1, weight=1)
        title_var = tk.StringVar(value="Select a checklist")
        ttk.Label(details, textvariable=title_var).grid(
            row=0,
            column=0,
            sticky="w",
            pady=(0, 5),
        )
        list_frame = ttk.Frame(details)
        list_frame.grid(row=1, column=0, sticky="nsew")
        list_frame.rowconfigure(0, weight=1)
        list_frame.columnconfigure(0, weight=1)
        items = tk.Listbox(list_frame, exportselection=False)
        scrollbar = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=items.yview)
        items.configure(yscrollcommand=scrollbar.set)
        items.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        item_var = tk.StringVar()
        item_entry = ttk.Entry(details, textvariable=item_var)
        item_entry.grid(row=2, column=0, sticky="ew", pady=(5, 3))
        actions = ttk.Frame(details)
        actions.grid(row=3, column=0, sticky="ew")
        return {
            "frame": details,
            "title_var": title_var,
            "items": items,
            "item_var": item_var,
            "item_entry": item_entry,
            "actions": actions,
        }

    @staticmethod
    def _install_editor(editor):
        ref = editor["ref"]
        editor["base"] = CreatorsChecklists._current_definitions(ref)
        editor["draft"] = deepcopy(editor["base"])
        editor["pending_request_id"] = None
        editor["stale"] = False

        editor["ssot_list"].bind(
            "<<ListboxSelect>>",
            lambda _: CreatorsChecklists._render_details(editor, "ssot"),
        )
        editor["specific_list"].bind(
            "<<ListboxSelect>>",
            lambda _: CreatorsChecklists._specific_selection_changed(editor),
        )
        editor["project_filter"].bind(
            "<<ComboboxSelected>>",
            lambda _: CreatorsChecklists.refresh_editor(ref),
        )
        CreatorsChecklists._refresh_project_choices(editor)
        CreatorsChecklists._install_item_controls(editor, "ssot_details", "ssot")
        CreatorsChecklists._install_item_controls(
            editor,
            "specific_details",
            "specific_character",
        )

        buttons = editor["specific_buttons"]
        add_button = ttk.Button(
            buttons,
            text="Add",
            command=lambda: CreatorsChecklists._add_specific(editor),
        )
        add_button.pack(side="left", fill="x", expand=True, padx=(0, 2))
        remove_button = ttk.Button(
            buttons,
            text="Remove",
            command=lambda: CreatorsChecklists._remove_specific(editor),
        )
        remove_button.pack(side="left", fill="x", expand=True, padx=2)
        editor["specific_action_buttons"] = {
            "add": add_button,
            "remove": remove_button,
        }
        editor["request_button"].configure(
            command=lambda: CreatorsChecklists._request_approval(editor)
        )
        editor["reload_button"].configure(
            command=lambda: CreatorsChecklists._reload_draft(editor)
        )

    @staticmethod
    def _install_item_controls(editor, details_key, checklist_type):
        actions = editor[details_key]["actions"]
        ttk.Button(
            actions,
            text="Add Item",
            command=lambda: CreatorsChecklists._edit_item(
                editor,
                details_key,
                checklist_type,
                "add",
            ),
        ).pack(side="left", fill="x", expand=True, padx=(0, 2))
        ttk.Button(
            actions,
            text="Rename Item",
            command=lambda: CreatorsChecklists._edit_item(
                editor,
                details_key,
                checklist_type,
                "rename",
            ),
        ).pack(side="left", fill="x", expand=True, padx=2)
        ttk.Button(
            actions,
            text="Remove Item",
            command=lambda: CreatorsChecklists._edit_item(
                editor,
                details_key,
                checklist_type,
                "remove",
            ),
        ).pack(side="left", fill="x", expand=True, padx=(2, 0))

    @staticmethod
    def _current_definitions(ref):
        return normalize_checklist_definitions(
            getattr(ref, "_state", {}).get("checklists"),
        )

    @staticmethod
    def _active_or_postponed_project(ref):
        projects = getattr(ref, "_state", {}).get("projects", {})
        if not isinstance(projects, dict):
            return True
        for project in projects.values():
            structure = project.get("structure", {}) if isinstance(project, dict) else {}
            if (
                isinstance(structure, dict)
                and structure.get("status") in {"Active", "Postponed"}
            ):
                return True
        return False

    @staticmethod
    def _refresh_project_choices(editor):
        projects = getattr(editor["ref"], "_state", {}).get("projects", {})
        records = []
        if isinstance(projects, dict):
            for project_id, project in projects.items():
                if not isinstance(project_id, str) or not isinstance(project, dict):
                    continue
                name = project.get("name", project_id)
                structure = project.get("structure", {})
                code = (
                    structure.get("project_code", "")
                    if isinstance(structure, dict)
                    else ""
                )
                records.append((project_id, str(name), str(code)))
        counts = {}
        for _, name, _ in records:
            counts[name] = counts.get(name, 0) + 1

        choices = {ALL_PROJECTS: None}
        display_by_id = {}
        for project_id, name, code in sorted(
            records,
            key=lambda row: row[1].casefold(),
        ):
            suffix = code or project_id
            label = f"{name} ({suffix})" if counts[name] > 1 else name
            number = 1
            while label in choices:
                label = f"{name} ({suffix}, {project_id}, {number})"
                number += 1
            choices[label] = project_id
            display_by_id[project_id] = label
        editor["project_choices"] = choices
        editor["project_display_by_id"] = display_by_id
        editor["project_filter"].configure(values=tuple(choices))
        if editor["project_filter_var"].get() not in choices:
            editor["project_filter_var"].set(ALL_PROJECTS)

    @staticmethod
    def _selected_project_id(editor):
        return editor["project_choices"].get(editor["project_filter_var"].get())

    @staticmethod
    def _specific_names(
        ref,
        definitions,
        project_filter=None,
        project_display_by_id=None,
    ):
        names = {}
        projects = getattr(ref, "_state", {}).get("projects", {})
        if not isinstance(projects, dict):
            projects = {}

        def include(project_id, character):
            if project_filter is not None and project_id != project_filter:
                return
            key = character_checklist_key(character)
            if key:
                names[(project_id or "*", key)] = character

        for project_id, project in projects.items():
            if not isinstance(project, dict):
                continue
            structure = project.get("structure", {})
            characters = (
                structure.get("characters", [])
                if isinstance(structure, dict)
                else []
            )
            if isinstance(characters, list):
                for character in characters:
                    if isinstance(character, str):
                        include(project_id, character)

        files = getattr(ref, "_state", {}).get("files", {})
        if isinstance(files, dict):
            for filepath, metadata in files.items():
                if not isinstance(filepath, str):
                    continue
                try:
                    project_id = project_id_for_filepath(filepath, projects, metadata)
                except ProjectResolutionError:
                    project_id = None
                if project_filter is not None and project_id != project_filter:
                    continue
                character = (
                    metadata.get("character")
                    if isinstance(metadata, dict)
                    else None
                )
                if not character:
                    character = infer_file_metadata(filepath).get("character")
                if isinstance(character, str) and character:
                    include(project_id, character)

        specific = definitions["specific_character"]
        for project_id, profiles in specific.items():
            if project_filter is not None and project_id != project_filter:
                continue
            if not isinstance(profiles, dict):
                continue
            for key, profile in profiles.items():
                names[(project_id, key)] = profile["name"]

        rows = []
        for (project_id, key), name in names.items():
            if project_filter is None:
                project_name = (project_display_by_id or {}).get(
                    project_id,
                    "Unassigned" if project_id == "*" else project_id,
                )
                display_name = f"{name} — {project_name}"
            else:
                display_name = name
            rows.append(((project_id, key), display_name, name))
        return sorted(rows, key=lambda row: row[1].casefold())

    @staticmethod
    def _selected_value(selector):
        selection = selector.curselection()
        if not selection:
            return None
        return selector.get(selection[0])

    @staticmethod
    def _selected_ssot_action(editor):
        return CreatorsChecklists._selected_value(editor["ssot_list"])

    @staticmethod
    def _selected_specific_key(editor):
        index = editor["specific_list"].curselection()
        if not index:
            return None
        return editor["specific_identities"][index[0]]

    @staticmethod
    def _refresh_lists(editor):
        ssot_selector = editor["ssot_list"]
        selected_action = CreatorsChecklists._selected_ssot_action(editor)
        actions = list(editor["draft"]["ssot"])
        ssot_selector.delete(0, tk.END)
        for action in actions:
            ssot_selector.insert(tk.END, action)
        if selected_action in actions:
            index = actions.index(selected_action)
        elif actions:
            index = 0
        else:
            index = None
        if index is not None:
            ssot_selector.selection_set(index)
            ssot_selector.activate(index)

        specific_selector = editor["specific_list"]
        selected_key = CreatorsChecklists._selected_specific_key(editor)
        specific_rows = CreatorsChecklists._specific_names(
            editor["ref"],
            editor["draft"],
            CreatorsChecklists._selected_project_id(editor),
            editor["project_display_by_id"],
        )
        editor["specific_identities"] = [row[0] for row in specific_rows]
        editor["specific_names"] = {row[0]: row[2] for row in specific_rows}
        specific_selector.delete(0, tk.END)
        for row in specific_rows:
            specific_selector.insert(tk.END, row[1])
        if selected_key in editor["specific_identities"]:
            index = editor["specific_identities"].index(selected_key)
        elif specific_rows:
            index = 0
        else:
            index = None
        if index is not None:
            specific_selector.selection_set(index)
            specific_selector.activate(index)

    @staticmethod
    def _render_details(editor, checklist_type):
        if checklist_type == "ssot":
            action = CreatorsChecklists._selected_ssot_action(editor)
            details = editor["ssot_details"]
            checklist = editor["draft"]["ssot"].get(action, {}) if action else {}
            title = action or "Select a checklist"
        else:
            identity = CreatorsChecklists._selected_specific_key(editor)
            details = editor["specific_details"]
            profiles = (
                editor["draft"]["specific_character"].get(identity[0], {})
                if identity is not None
                else {}
            )
            profile = profiles.get(identity[1], {}) if identity else {}
            checklist = profile.get("checklist", {})
            title = (
                CreatorsChecklists._selected_value(editor["specific_list"])
                or "Select a checklist"
            )
        details["title_var"].set(title)
        details["items"].delete(0, tk.END)
        for item in checklist:
            details["items"].insert(tk.END, item)
        details["item_var"].set("")

    @staticmethod
    def _specific_selection_changed(editor):
        CreatorsChecklists._render_details(editor, "specific_character")
        CreatorsChecklists._update_specific_controls(editor)

    @staticmethod
    def _is_locked(editor):
        ref = editor["ref"]
        return (
            editor["pending_request_id"] is not None
            or getattr(ref, "repository", None) is None
            or not getattr(ref, "selected_who", None)
        )

    @staticmethod
    def _update_specific_controls(editor):
        is_locked = CreatorsChecklists._is_locked(editor)
        selected_project_id = CreatorsChecklists._selected_project_id(editor)
        identity = CreatorsChecklists._selected_specific_key(editor)
        can_edit = (
            not is_locked
            and identity is not None
            and identity[0] in editor["project_display_by_id"]
        )
        CreatorsChecklists._set_details_state(editor["specific_details"], can_edit)
        buttons = editor["specific_action_buttons"]
        buttons["add"].configure(
            state="normal" if not is_locked and selected_project_id is not None
            else "disabled"
        )
        buttons["remove"].configure(state="normal" if can_edit else "disabled")

    @staticmethod
    def refresh_editor(ref):
        editor = getattr(ref, "checklists_editor", None)
        if not isinstance(editor, dict):
            return
        current = CreatorsChecklists._current_definitions(ref)
        pending = getattr(ref, "_state", {}).get("pending_checklist_change")
        if not isinstance(pending, dict) or pending.get("status") != "pending":
            editor["pending_request_id"] = None
            if current != editor["base"]:
                if editor["draft"] in (editor["base"], current):
                    editor["base"] = current
                    editor["draft"] = deepcopy(current)
                    editor["stale"] = False
                else:
                    editor["stale"] = True
        else:
            editor["pending_request_id"] = pending.get("request_id")
        CreatorsChecklists._refresh_project_choices(editor)
        ssot_item_text = editor["ssot_details"]["item_var"].get()
        specific_item_text = editor["specific_details"]["item_var"].get()
        CreatorsChecklists._refresh_lists(editor)
        CreatorsChecklists._render_details(editor, "ssot")
        CreatorsChecklists._render_details(editor, "specific_character")
        editor["ssot_details"]["item_var"].set(ssot_item_text)
        editor["specific_details"]["item_var"].set(specific_item_text)

        is_locked = CreatorsChecklists._is_locked(editor)
        selected_project_id = CreatorsChecklists._selected_project_id(editor)
        ssot_locked = is_locked or CreatorsChecklists._active_or_postponed_project(ref)
        CreatorsChecklists._set_details_state(editor["ssot_details"], not ssot_locked)
        CreatorsChecklists._update_specific_controls(editor)
        editor["ssot_list"].configure(state="normal")
        editor["specific_list"].configure(state="normal")
        dirty = editor["draft"] != editor["base"]
        ssot_edits_blocked = (
            editor["draft"]["ssot"] != editor["base"]["ssot"]
            and CreatorsChecklists._active_or_postponed_project(ref)
        )
        editor["request_button"].configure(
            state=(
                "normal"
                if dirty and not is_locked and not editor["stale"] and not ssot_edits_blocked
                else "disabled"
            ),
        )
        pending_active = isinstance(pending, dict) and pending.get("status") == "pending"
        can_withdraw = (
            pending_active
            and bool(getattr(ref, "selected_who", None))
            and pending.get("requester") == ref.selected_who
            and getattr(ref, "repository", None) is not None
        )
        editor["reload_button"].configure(
            text="Withdraw Request and Discard Draft"
            if pending_active else "Discard Draft and Reload",
        )
        editor["reload_button"].configure(
            state="normal" if can_withdraw or (
                not pending_active and (dirty or editor["stale"])
            ) else "disabled",
        )
        if pending_active:
            approvals = pending.get("approvals", [])
            editor["status_var"].set(
                f"Checklist changes awaiting approval: "
                f"{len(approvals)}/2 approvals."
            )
        elif editor["stale"]:
            editor["status_var"].set(
                "Checklist definitions changed while you were editing. "
                "Reload before requesting approval."
            )
        elif ssot_edits_blocked:
            editor["status_var"].set(
                "SSOT edits cannot be submitted while a project is Active or Postponed."
            )
        elif ssot_locked and not is_locked:
            editor["status_var"].set(
                "SSOT checklists are read-only while a project is Active or Postponed."
            )
        elif not getattr(ref, "selected_who", None):
            editor["status_var"].set("Select an artist identity to edit checklists.")
        elif getattr(ref, "repository", None) is None:
            editor["status_var"].set(
                "Connect to the Git metadata repository to edit checklists."
            )
        elif (
            CreatorsChecklists._selected_specific_key(editor) is not None
            and CreatorsChecklists._selected_specific_key(editor)[0] == "*"
        ):
            editor["status_var"].set(
                "The selected character's project could not be identified."
            )
        elif selected_project_id is None:
            editor["status_var"].set(
                "Select a project to add a character checklist. "
                "Edits take effect after two distinct approvals."
            )
        else:
            editor["status_var"].set(
                "Edits take effect after two distinct approvals."
            )

    @staticmethod
    def _set_details_state(details, enabled):
        state = "normal" if enabled else "disabled"
        details["items"].configure(state="normal")
        details["item_entry"].configure(state=state)
        for widget in details["actions"].winfo_children():
            widget.configure(state=state)

    @staticmethod
    def _selected_checklist(editor, checklist_type):
        if checklist_type == "ssot":
            action = CreatorsChecklists._selected_ssot_action(editor)
            if action is None:
                return None, None
            return dict(editor["draft"]["ssot"][action]), action
        identity = CreatorsChecklists._selected_specific_key(editor)
        if identity is None:
            return None, None
        project_id, key = identity
        profiles = editor["draft"]["specific_character"].get(project_id, {})
        profile = profiles.get(key, {})
        return dict(profile.get("checklist", {})), identity

    @staticmethod
    def _edit_item(editor, details_key, checklist_type, operation):
        checklist, key = CreatorsChecklists._selected_checklist(
            editor,
            checklist_type,
        )
        if checklist is None:
            return
        details = editor[details_key]
        selected = details["items"].curselection()
        if operation in {"rename", "remove"} and not selected:
            messagebox.showinfo(
                "Select a checklist item",
                "Select an item before choosing this action.",
                parent=editor["tab"],
            )
            return
        item_var = details["item_var"]
        new_name = item_var.get().strip()
        if operation in {"add", "rename"} and not new_name:
            messagebox.showinfo(
                "Checklist item required",
                "Enter a non-empty checklist item.",
                parent=editor["tab"],
            )
            return
        if operation == "add":
            if any(item.casefold() == new_name.casefold() for item in checklist):
                messagebox.showerror(
                    "Duplicate checklist item",
                    "Checklist item names must be unique.",
                    parent=editor["tab"],
                )
                return
        elif operation == "rename":
            old_name = details["items"].get(selected[0])
            if new_name.casefold() != old_name.casefold() and any(
                item.casefold() == new_name.casefold() for item in checklist
            ):
                messagebox.showerror(
                    "Duplicate checklist item",
                    "Checklist item names must be unique.",
                    parent=editor["tab"],
                )
                return
            checklist.pop(old_name)
        else:
            old_name = details["items"].get(selected[0])
            checklist.pop(old_name)
            new_name = None

        if new_name is not None:
            checklist[new_name] = False
        if checklist_type == "specific_character":
            project_id, character_key = key
            generic_items = editor["draft"]["ssot"].get(
                BlenderFileActions.CHARACTER_RIG.value,
                {},
            )
            generic_names = {item.casefold() for item in generic_items}
            if any(item.casefold() in generic_names for item in checklist):
                messagebox.showerror(
                    "Duplicate generic checklist item",
                    "Character-specific items must not duplicate generic rig items.",
                    parent=editor["tab"],
                )
                return
            profiles = editor["draft"]["specific_character"].setdefault(project_id, {})
            profile = profiles.setdefault(
                character_key, {"name": editor["specific_names"][key], "checklist": {}}
            )
            profile["checklist"] = checklist
        else:
            editor["draft"]["ssot"][key] = checklist
        CreatorsChecklists._refresh_lists(editor)
        CreatorsChecklists._render_details(editor, checklist_type)
        CreatorsChecklists.refresh_editor(editor["ref"])

    @staticmethod
    def _add_specific(editor):
        project_id = CreatorsChecklists._selected_project_id(editor)
        if project_id is None:
            return
        name = simpledialog.askstring(
            "Add Character Checklist",
            "Character or rig name:",
            parent=editor["tab"],
        )
        if name is None:
            return
        name = name.strip()
        key = character_checklist_key(name)
        if not name or not key:
            messagebox.showerror(
                "Invalid checklist name",
                "Enter a name with at least one letter or number.",
                parent=editor["tab"],
            )
            return
        profiles = editor["draft"]["specific_character"].setdefault(project_id, {})
        if key in profiles:
            messagebox.showerror(
                "Checklist already exists",
                "A specific checklist already exists for that character.",
                parent=editor["tab"],
            )
            return
        profiles[key] = {
            "name": name,
            "checklist": {},
        }
        CreatorsChecklists.refresh_editor(editor["ref"])

    @staticmethod
    def _remove_specific(editor):
        identity = CreatorsChecklists._selected_specific_key(editor)
        if identity is None:
            return
        project_id, key = identity
        profiles = editor["draft"]["specific_character"].get(project_id, {})
        if key not in profiles:
            messagebox.showinfo(
                "No custom checklist",
                "This character currently has an automatically created empty checklist.",
                parent=editor["tab"],
            )
            return
        del profiles[key]
        CreatorsChecklists.refresh_editor(editor["ref"])

    @staticmethod
    def _request_approval(editor):
        ref = editor["ref"]
        try:
            ref.repository.transact_submit_checklist_change(
                uuid4().hex,
                uuid4().hex,
                ref.selected_who,
                editor["base"],
                normalize_checklist_definitions(editor["draft"]),
            )
        except (GitMetadataConflict, GitMetadataError, OSError, TypeError, ValueError) as error:
            messagebox.showerror(
                "Could not request checklist approvals",
                str(error),
                parent=editor["tab"],
            )
            return
        ref.refresh_git_state(show_errors=False)

    @staticmethod
    def _reload_draft(editor):
        ref = editor["ref"]
        pending = getattr(ref, "_state", {}).get("pending_checklist_change")
        if isinstance(pending, dict) and pending.get("status") == "pending":
            try:
                if getattr(ref, "repository", None) is None:
                    raise GitMetadataError("The Git metadata repository is not connected.")
                if not getattr(ref, "selected_who", None):
                    raise ValueError("Select the requester identity to withdraw this request.")
                ref.repository.transact_withdraw_checklist_change(
                    uuid4().hex,
                    pending.get("request_id", ""),
                    ref.selected_who,
                )
            except (GitMetadataConflict, GitMetadataError, OSError, TypeError, ValueError) as error:
                messagebox.showerror(
                    "Could not withdraw checklist changes",
                    str(error),
                    parent=editor["tab"],
                )
                return
        current = CreatorsChecklists._current_definitions(ref)
        editor["base"] = current
        editor["draft"] = deepcopy(current)
        editor["stale"] = False
        if isinstance(pending, dict) and pending.get("status") == "pending":
            ref.refresh_git_state()
        else:
            CreatorsChecklists.refresh_editor(ref)

    @staticmethod
    def show_approval_dialog(ref, pending, on_decision, on_close=None):
        dialog = tk.Toplevel(ref.main_window)
        dialog.title("Checklist Changes Need Approval")
        dialog.transient(ref.main_window)
        ttk.Label(
            dialog,
            text=(
                f"{pending.get('requester', 'Unknown')} requested checklist changes. "
                "Review the proposed definitions below:"
            ),
            wraplength=560,
            justify="left",
        ).pack(fill="x", padx=10, pady=10)
        approvals = pending.get("approvals", [])
        ttk.Label(
            dialog,
            text=f"Approvals: {len(approvals)}/2"
            + (f" ({', '.join(approvals)})" if approvals else ""),
        ).pack(fill="x", padx=10, pady=(0, 8))
        text_frame = ttk.Frame(dialog)
        text_frame.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        text = tk.Text(text_frame, wrap="none", height=18, width=90)
        vertical = ttk.Scrollbar(
            text_frame,
            orient=tk.VERTICAL,
            command=text.yview,
        )
        horizontal = ttk.Scrollbar(
            text_frame,
            orient=tk.HORIZONTAL,
            command=text.xview,
        )
        text.configure(
            yscrollcommand=vertical.set,
            xscrollcommand=horizontal.set,
        )
        text.insert(
            "1.0",
            CreatorsChecklists._describe_changes(
                normalize_checklist_definitions(
                    pending.get("base_checklists", {}),
                ),
                normalize_checklist_definitions(
                    pending.get("proposed_checklists", {}),
                ),
            ),
        )
        text.configure(state="disabled")
        text.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        text_frame.rowconfigure(0, weight=1)
        text_frame.columnconfigure(0, weight=1)
        footer = ttk.Frame(dialog)
        footer.pack(fill="x", padx=10, pady=(0, 10))

        def close_without_decision():
            ref._approval_dialog_open = False
            if on_close is not None:
                on_close()
            dialog.destroy()

        def decide(approved):
            if on_decision(approved):
                dialog.destroy()

        ttk.Button(
            footer,
            text="Reject",
            command=lambda: decide(False),
            style="Reject.TButton",
            padding=(14, 6),
        ).pack(side="right", padx=(5, 0))
        ttk.Button(
            footer,
            text="Approve",
            command=lambda: decide(True),
            style="Approve.TButton",
            padding=(14, 6),
        ).pack(side="right")
        dialog.protocol("WM_DELETE_WINDOW", close_without_decision)
        dialog.geometry("760x520")
        dialog.minsize(600, 400)
        dialog.grab_set()

    @staticmethod
    def _describe_changes(base, proposed):
        lines = []
        old_ssot = base.get("ssot", {})
        new_ssot = proposed.get("ssot", {})
        for action in sorted(set(old_ssot) | set(new_ssot), key=str.casefold):
            old_items = old_ssot.get(action, {})
            new_items = new_ssot.get(action, {})
            for item in sorted(old_items.keys() - new_items.keys(), key=str.casefold):
                lines.append(f"- SSOT [{action}]: {item}")
            for item in sorted(new_items.keys() - old_items.keys(), key=str.casefold):
                lines.append(f"+ SSOT [{action}]: {item}")
            for item in sorted(old_items.keys() & new_items.keys(), key=str.casefold):
                if old_items[item] != new_items[item]:
                    lines.append(
                        f"~ SSOT [{action}]: {item} "
                        f"({old_items[item]} -> {new_items[item]})"
                    )

        old_specific = base.get("specific_character", {})
        new_specific = proposed.get("specific_character", {})
        for project_id in sorted(
            old_specific.keys() | new_specific.keys(),
            key=str.casefold,
        ):
            old_profiles = old_specific.get(project_id, {})
            new_profiles = new_specific.get(project_id, {})
            for key in sorted(
                old_profiles.keys() | new_profiles.keys(),
                key=str.casefold,
            ):
                old_profile = old_profiles.get(key)
                new_profile = new_profiles.get(key)
                project_label = project_id
                if old_profile is None:
                    lines.append(
                        f"+ Character checklist [{project_label}]: "
                        f"{new_profile['name']}"
                    )
                    for item in sorted(
                        new_profile["checklist"],
                        key=str.casefold,
                    ):
                        lines.append(f"  + {item}")
                    continue
                if new_profile is None:
                    lines.append(
                        f"- Character checklist [{project_label}]: "
                        f"{old_profile['name']}"
                    )
                    for item in sorted(
                        old_profile["checklist"],
                        key=str.casefold,
                    ):
                        lines.append(f"  - {item}")
                    continue
                if old_profile["name"] != new_profile["name"]:
                    lines.append(
                        f"~ Character checklist [{project_label}]: "
                        f"{old_profile['name']} -> {new_profile['name']}"
                    )
                old_items = old_profile["checklist"]
                new_items = new_profile["checklist"]
                for item in sorted(
                    old_items.keys() - new_items.keys(),
                    key=str.casefold,
                ):
                    lines.append(f"- [{project_label} / {new_profile['name']}] {item}")
                for item in sorted(
                    new_items.keys() - old_items.keys(),
                    key=str.casefold,
                ):
                    lines.append(f"+ [{project_label} / {new_profile['name']}] {item}")
        return "\n".join(lines) if lines else "No differences."
