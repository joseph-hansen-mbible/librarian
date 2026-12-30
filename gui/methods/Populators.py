from datetime import datetime
import hashlib
import os
from pathlib import Path
import re
import tkinter as tk
from tkinter import ttk

from db.project_structure import ProjectStructure
from gui.objects.BlenderFile import (
    GRAYBOX_PHASE_ACTIONS,
    BlenderFileActions,
    ProjectResolutionError,
    infer_file_metadata,
    normalize_checklist_definitions,
)
from gui.objects.Project import Project, Status
from methods.Filters import Filters


class Populators:
    STATUS_SUCCESS_BACKGROUND = "#24482a"
    STATUS_ERROR_BACKGROUND = "#6d2929"
    APPROVE_BACKGROUND = "#24482a"
    REJECT_BACKGROUND = "#6d2929"

    ACTIONS = (
        "Work on a character model",
        "Work on a character rig",
        "Work on a prop",
        "Graybox",
        "Animate characters with graybox",
        "Work on a set",
        "Test character materials on set",
        "Composite a shot",
    )
    CHARACTER_ACTIONS = {
        "Work on a character model",
        "Work on a character rig",
    }
    PROP_ACTIONS = {"Work on a prop"}
    SCENE_ONLY_ACTIONS = {
        "Work on a set",
        "Test character materials on set",
    }
    SHOT_ACTIONS = {
        "Graybox",
        "Animate characters with graybox",
        "Composite a shot",
    }
    ACTION_DISPLAY_NAMES = {
        "Work on a character model": "Char Model",
        "Work on a character rig": "Char Rig",
        "Work on a prop": "Prop",
        "Graybox": "Graybox",
        "Animate characters with graybox": "Animation",
        "Work on a set": "Set",
        "Test character materials on set": "Materials",
        "Composite a shot": "Composite",
    }

    @staticmethod
    def project_from_git_record(project_id, record):
        if not isinstance(record, dict):
            raise ValueError("Project record must be a JSON object")
        structure = ProjectStructure.Validate(record.get("structure"))
        name = record.get("name")
        directory_path = record.get("directory_path")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Project name must be non-empty text")
        if not isinstance(directory_path, str) or not directory_path.strip():
            raise ValueError("Project directory must be non-empty text")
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
            status = Status(structure["status"])
        except ValueError as error:
            raise ValueError(f"Project {project_id!r} has an invalid status") from error
        project = Project(
            name,
            status,
            directory_path,
            scenes=structure.get("scenes", []),
            characters=structure.get("characters", []),
            props=structure.get("props", []),
            pending_change=pending,
            project_code=str(structure.get("project_code", "")),
            script_path=structure["script_path"],
            storyboard_path=structure["storyboard_path"],
        )
        project._id = str(project_id)
        return project

    @staticmethod
    def _version_family(filepath):
        path = Path(filepath)
        match = re.match(
            r"^(?P<prefix>.*)_(?P<version>\d+)(?P<extension>\.blend)$",
            path.name,
            re.IGNORECASE,
        )
        return (
            str(path.parent).casefold(),
            (match.group("prefix") if match else path.stem).casefold(),
            path.suffix.casefold(),
            match is not None,
        )

    @staticmethod
    def git_file_rows(
        selected_notes_emoji,
        state,
        show_checklist_percentages=False,
        checklist_definitions=None,
    ):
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
            recent_timestamps = artist_state.get("recent_file_opened_at", {})
            if not isinstance(recent_timestamps, dict):
                recent_timestamps = {}
            recent_files = artist_state.get("recent_files", [])
            if not isinstance(recent_files, list):
                recent_files = []
            for filepath in recent_files:
                if isinstance(filepath, str) and filepath:
                    recent_entries[(filepath, str(artist))] = {
                        "opened_at": recent_timestamps.get(filepath, ""),
                    }
        all_paths = set(files)
        all_paths.update(filepath for filepath, _artist in recent_entries)
        all_paths.update(checked_out)
        sorted_paths = sorted(all_paths, key=str.casefold)
        version_family_tags = {}
        for filepath in sorted_paths:
            family = Populators._version_family(filepath)
            if family not in version_family_tags:
                version_family_tags[family] = (
                    "version_group_even"
                    if len(version_family_tags) % 2 == 0
                    else "version_group_odd"
                )
        project_records = state.get("projects", {})
        checklist_definitions = normalize_checklist_definitions(checklist_definitions)
        all_rows = []
        recent_rows = []
        for filepath in sorted_paths:
            metadata = files.get(filepath, {})
            if not isinstance(metadata, dict):
                metadata = {}
            try:
                inferred_metadata = infer_file_metadata(
                    filepath,
                    checklist_definitions,
                    projects=project_records,
                    file_metadata=metadata,
                    checklists_normalized=True,
                )
            except ProjectResolutionError as error:
                inferred_metadata = {}
                metadata = {**metadata, "project_resolution_error": str(error)}
            metadata = {**inferred_metadata, **metadata}
            inferred_checklist = inferred_metadata.get("checklist")
            current_checklist = metadata.get("checklist")
            if isinstance(inferred_checklist, dict):
                if (
                    isinstance(current_checklist, dict)
                    and str(metadata.get("status", "")).casefold() == "ssot"
                ):
                    metadata["checklist"] = current_checklist
                elif isinstance(current_checklist, dict):
                    metadata["checklist"] = {
                        item: current_checklist.get(item, checked)
                        for item, checked in inferred_checklist.items()
                    }
                elif not current_checklist:
                    metadata["checklist"] = inferred_checklist

            project_name = metadata.get("project_name", "")
            if not project_name and isinstance(project_records, dict):
                record = project_records.get(metadata.get("project_id"))
                if isinstance(record, dict):
                    project_name = record.get("name", "")
            version = ""
            match = re.search(r"_(\d+)(?=\.blend$)", filepath, re.IGNORECASE)
            if match:
                version = match.group(1)
            details = " / ".join(
                str(metadata.get(key))
                for key in ("scene", "shot", "character", "setting", "prop")
                if metadata.get(key)
            )
            checklist = metadata.get("checklist", {})
            checklist_count = (
                sum(value is True for value in checklist.values())
                if isinstance(checklist, dict)
                else 0
            )
            checklist_total = len(checklist) if isinstance(checklist, dict) else 0
            approval_names = metadata.get("ssot_promotion_approval_names", [])
            if not isinstance(approval_names, list):
                approval_names = []
            approval_names = [name for name in approval_names if isinstance(name, str)]
            approval_count = metadata.get(
                "ssot_promotion_approvals",
                len(approval_names),
            )
            if not isinstance(approval_count, int) or isinstance(approval_count, bool):
                approval_count = len(approval_names)
            action = metadata.get("action")
            if not isinstance(action, str) or not action:
                filename_parts = Path(filepath).stem.split("_")
                action_prefix = filename_parts[1] if len(filename_parts) > 1 else ""
                action = {
                    "CharModel": BlenderFileActions.CHARACTER_MODEL.value,
                    "CharRig": BlenderFileActions.CHARACTER_RIG.value,
                    "Prop": BlenderFileActions.PROP.value,
                    "Graybox": BlenderFileActions.GRAYBOX.value,
                    "AnimGraybox": BlenderFileActions.ANIMATE_GRAYBOX.value,
                    "Set": BlenderFileActions.SET_WORK.value,
                    "CharMaterials": BlenderFileActions.CHARACTER_MATERIALS.value,
                    "Composite": BlenderFileActions.COMPOSITE.value,
                }.get(action_prefix, "Unknown")
            file_status = str(metadata.get("status", "WIP")).upper()
            ssot_requested = bool(metadata.get("ssot_promotion_requested"))
            display_action = Populators.ACTION_DISPLAY_NAMES.get(action, action)
            approvals_visible = (
                bool(metadata.get("ssot_promotion_requested"))
                or isinstance(metadata.get("ssot_promotion_pending"), dict)
                or bool(metadata.get("ssot_promotion_ready"))
                or file_status.casefold() == "ssot"
            )
            display_status = file_status
            if file_status != "SSOT" and approvals_visible:
                display_status = f"{approval_count}/2 ✓"
            owner = checked_out.get(filepath, "")
            row_metadata = {
                **metadata,
                "project_name": str(project_name or ""),
                "action": action,
                "status": file_status,
                "checklist_complete": (
                    checklist_total > 0 and checklist_count == checklist_total
                ),
                "version": version,
                "checked_out_by": owner,
                "ssot_promotion_requested": bool(
                    metadata.get("ssot_promotion_requested", False)
                ),
            }
                    
            has_notes = metadata.get("notes", "") != ""
            
            all_rows.append(
                {
                    "filepath": filepath,
                    "metadata": row_metadata,
                    "values": (
                        details if not has_notes else details + " " + selected_notes_emoji,
                        str(project_name or ""),
                        version,
                        display_action,
                        display_status,
                        (
                            f"{round(checklist_count * 100 / checklist_total)}%"
                            if show_checklist_percentages and checklist_total
                            else (
                                f"{checklist_count}/{checklist_total}"
                                if checklist_total
                                else ""
                            )
                        ),
                    ),
                    "tags": (
                        ("ssot",)
                        if file_status == "SSOT"
                        else (
                            ("checklist_complete",)
                            if (
                                checklist_total > 0
                                and checklist_count == checklist_total
                                and not ssot_requested
                                and not ssot_requested
                                and not isinstance(
                                    metadata.get("ssot_promotion_pending"),
                                    dict,
                                )
                                and not metadata.get("ssot_promotion_ready")
                            )
                            else (
                                version_family_tags[
                                    Populators._version_family(filepath)
                                ],
                            )
                        )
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
                            Path(filepath).name if not has_notes else Path(filepath).name + " " + selected_notes_emoji,
                            artist,
                            Populators.format_recent_open_date(
                                recent_metadata.get("opened_at")
                            ),
                            file_status,
                        ),
                    }
                )
        return current_rows, all_rows, recent_rows

    @staticmethod
    def format_recent_open_date(value):
        if not isinstance(value, str) or not value:
            return ""
        try:
            opened_at = datetime.fromisoformat(value)
        except ValueError:
            return ""
        return opened_at.astimezone().strftime("%Y-%m-%d %H:%M")

    @staticmethod
    def initialize_git_status_bar(ref):
        Populators.update_git_status_bar(ref)

    @staticmethod
    def update_git_status_bar(ref):
        ref.database_connected = ref.repository is not None
        github_status = (
            "Connected" if ref.database_connected else ref.git_status_var.get()
        )
        github_background = (
            Populators.STATUS_SUCCESS_BACKGROUND
            if ref.database_connected
            else Populators.STATUS_ERROR_BACKGROUND
        )

        network_folder = ref.network_base_path_variable.get().strip()
        if not network_folder:
            network_status = "Not configured"
            network_ready = False
        else:
            network_path = Path(network_folder).expanduser()
            if not network_path.is_dir():
                network_status = "Unavailable"
                network_ready = False
            elif os.access(network_path, os.R_OK | os.W_OK | os.X_OK):
                network_status = "Ready"
                network_ready = True
            else:
                network_status = "Not writable"
                network_ready = False
        ref.network_drive_ready = network_ready
        network_background = (
            Populators.STATUS_SUCCESS_BACKGROUND
            if network_ready
            else Populators.STATUS_ERROR_BACKGROUND
        )

        blender_path = ref.blender_file_path_variable.get().strip()
        ref.blender_ready = bool(blender_path and Path(blender_path).exists())
        blender_status = (
            "Ready"
            if ref.blender_ready
            else "Not configured" if not blender_path else "Unavailable"
        )
        blender_background = (
            Populators.STATUS_SUCCESS_BACKGROUND
            if ref.blender_ready
            else Populators.STATUS_ERROR_BACKGROUND
        )

        statuses = (
            (
                "status_bar_github_connection",
                f"GitHub Status: {github_status}",
                github_background,
            ),
            (
                "status_bar_network_drive_connection",
                f"Network Drive Status: {network_status}",
                network_background,
            ),
            (
                "status_bar_blender_connection",
                f"Blender Executable Status: {blender_status}",
                blender_background,
            ),
        )
        for column, (attribute, text, background) in enumerate(statuses):
            label = getattr(ref, attribute, None)
            if label is None:
                label = ttk.Label(
                    ref.statusbar,
                    text=text,
                    font=ref.status_font,
                    anchor="center",
                    background=background,
                    foreground="#ffffff",
                )
                setattr(ref, attribute, label)
                ref.statusbar.columnconfigure(column, weight=1, uniform="status")
                label.grid(row=0, column=column, sticky="ew", padx=2)
            else:
                label.configure(
                    text=text,
                    background=background,
                    foreground="#ffffff",
                )

    @staticmethod
    def populate_who_listbox(ref, who):
        ref.who_listbox.delete(0, tk.END)
        for option in who.options:
            ref.who_listbox.insert(tk.END, option)

    @staticmethod
    def clear_project_details(ref):
        ref.selected_project = None
        ref.project_details_label.configure(text="Project Details")
        ref.project_status_var.set("Status")
        ref.project_details_code.configure(text="")
        ref.project_details_directory_path.configure(text="")
        ref.project_status_menu.configure(state="disabled")
        ref.project_structure_status_label.configure(text="")
        ref.project_structure_button.configure(state="disabled")
        ref.project_structure_discard_button.configure(state="disabled")
        ref.project_report_button.configure(state="disabled")
        ref.project_report_dropdown.configure(state="disabled")
        ref.project_structure_button.pack_forget()
        ref.project_structure_discard_button.pack_forget()
        for listbox in (
            ref.project_character_listbox,
            ref.project_scene_listbox,
            ref.project_shot_listbox,
            ref.project_prop_listbox,
            ref.project_setting_listbox,
        ):
            listbox.delete(0, tk.END)
        for frame, title in ref.project_structure_frames.items():
            frame.configure(text=f"{title} (0)")
        if hasattr(ref, "command_project_var"):
            ref.command_project_var.set("Project")

    @staticmethod
    def populate_project_listbox(ref, projects):
        selected_project_id = None
        selection = ref.project_listbox.curselection()
        if selection and selection[0] < len(ref.projects):
            selected_project_id = ref.projects[selection[0]].id

        ref.project_listbox.delete(0, tk.END)
        ref.projects = list(projects)
        for project in ref.projects:
            ref.project_listbox.insert(tk.END, project.name)
        if ref.project_listbox.size():
            selected_index = next(
                (
                    index
                    for index, project in enumerate(ref.projects)
                    if project.id == selected_project_id
                ),
                None,
            )
            if selected_index is None and selected_project_id is None:
                selected_index = 0
        else:
            selected_index = None
        if selected_index is not None:
            ref.project_listbox.selection_set(selected_index)
            ref.project_listbox.activate(selected_index)
            ref.project_listbox.event_generate("<<ListboxSelect>>")
        else:
            ref.project_listbox.selection_clear(0, tk.END)
            Populators.clear_project_details(ref)

    @staticmethod
    def populate_command_project_optionbox(ref, projects):
        project_names = [project.name for project in projects]
        menu = ref.command_project_optionbox["menu"]
        menu.delete(0, tk.END)
        menu.add_command(
            label="Project",
            command=tk._setit(ref.command_project_var, "Project"),
        )
        for project_name in project_names:
            menu.add_command(
                label=project_name,
                command=tk._setit(ref.command_project_var, project_name),
            )

        current_project = ref.command_project_var.get()
        selected_project = getattr(ref, "selected_project", None)
        if (
            current_project == "Project"
            and selected_project is not None
            and selected_project.name in project_names
        ):
            current_project = selected_project.name
        if current_project not in project_names:
            current_project = "Project"
        ref.command_project_var.set(current_project)

    @staticmethod
    def initialize_command_bar(ref):
        Populators.populate_command_action_menu(ref)
        ref.command_action_var.trace_add(
            "write",
            lambda *_: Populators.update_command_action_fields(ref),
        )
        ref.command_project_var.trace_add(
            "write",
            lambda *_: Populators.populate_command_structure_optionboxes(ref),
        )
        ref.command_scene_var.trace_add(
            "write",
            lambda *_: Populators.populate_command_level_fields(ref),
        )
        Populators.populate_command_structure_optionboxes(ref)
        Populators.update_command_action_fields(ref)

    @staticmethod
    def populate_command_action_menu(ref):
        menu = ref.command_action_optionbox["menu"]
        menu.delete(0, tk.END)
        menu.add_command(
            label="Action",
            command=tk._setit(ref.command_action_var, "Action"),
        )
        for action in Populators.ACTIONS:
            menu.add_command(
                label=action,
                command=tk._setit(ref.command_action_var, action),
            )
        if ref.command_action_var.get() not in Populators.ACTIONS:
            ref.command_action_var.set("Action")

    @staticmethod
    def _populate_optionbox(ref, optionbox, variable, placeholder, options):
        menu = optionbox["menu"]
        menu.delete(0, tk.END)
        menu.add_command(
            label=placeholder,
            command=tk._setit(variable, placeholder),
        )
        for option in options:
            menu.add_command(
                label=option,
                command=tk._setit(variable, option),
            )
        current = variable.get()
        if current not in options:
            current = placeholder
        variable.set(current)

    @staticmethod
    def populate_command_structure_optionboxes(ref):
        selected_name = ref.command_project_var.get()
        project = next(
            (
                project
                for project in getattr(ref, "projects", [])
                if project.name == selected_name
            ),
            None,
        )
        Populators._populate_optionbox(
            ref,
            ref.command_character_optionbox,
            ref.command_character_var,
            "Character",
            project.characters if project is not None else [],
        )
        Populators._populate_optionbox(
            ref,
            ref.command_prop_optionbox,
            ref.command_prop_var,
            "Prop",
            project.props if project is not None else [],
        )
        Populators._populate_optionbox(
            ref,
            ref.command_scene_optionbox,
            ref.command_scene_var,
            "Level",
            (
                [
                    (
                        f'{level["name"]} - {level["subtitle"]}'
                        if level.get("subtitle")
                        else level["name"]
                    )
                    for level in project.scenes
                ]
                if project is not None
                else []
            ),
        )
        Populators.populate_command_level_fields(ref)

    @staticmethod
    def selected_command_level(ref):
        selected_project = ref.command_project_var.get()
        project = next(
            (
                project
                for project in getattr(ref, "projects", [])
                if project.name == selected_project
            ),
            None,
        )
        if project is None:
            return None
        selected_level_text = ref.command_scene_var.get()
        return next(
            (
                level
                for level in project.scenes
                if (
                    f'{level["name"]} - {level["subtitle"]}'
                    if level.get("subtitle")
                    else level["name"]
                )
                == selected_level_text
            ),
            None,
        )

    @staticmethod
    def populate_command_level_fields(ref):
        Populators.populate_command_shots(ref)
        Populators.populate_command_settings(ref)
        Populators.update_command_execute_state(ref)

    @staticmethod
    def update_command_execute_state(ref):
        action = ref.command_action_var.get()
        level = Populators.selected_command_level(ref)
        phase_locked = (
            action in GRAYBOX_PHASE_ACTIONS
            and (level is None or level.get("grayboxing_ready", False) is not True)
        )
        busy = bool(getattr(ref, "_create_file_commands", None)) or bool(
            getattr(ref, "_pending_blender_creation", None)
        )
        ref.command_execute_button.configure(
            state="disabled" if phase_locked or busy else "normal"
        )

    @staticmethod
    def populate_command_shots(ref):
        selected_level = Populators.selected_command_level(ref)
        Populators._populate_optionbox(
            ref,
            ref.command_shot_optionbox,
            ref.command_shot_var,
            "Shot",
            selected_level["shots"] if selected_level is not None else [],
        )

    @staticmethod
    def populate_command_settings(ref):
        selected_level = Populators.selected_command_level(ref)
        Populators._populate_optionbox(
            ref,
            ref.command_setting_optionbox,
            ref.command_setting_var,
            "Setting",
            selected_level["settings"] if selected_level is not None else [],
        )

    @staticmethod
    def update_command_action_fields(ref):
        action = ref.command_action_var.get()
        widgets_to_pack = []

        for widget in (
            ref.command_target_label,
            ref.command_character_optionbox,
            ref.command_prop_optionbox,
            ref.command_scene_optionbox,
            ref.command_shot_optionbox,
            ref.command_setting_optionbox,
        ):
            widget.pack_forget()

        if action in Populators.CHARACTER_ACTIONS:
            widgets_to_pack = [
                ref.command_target_label,
                ref.command_character_optionbox,
            ]
        elif action in Populators.PROP_ACTIONS:
            widgets_to_pack = [
                ref.command_target_label,
                ref.command_prop_optionbox,
                ref.command_scene_optionbox,
                ref.command_setting_optionbox,
            ]
        elif action in Populators.SCENE_ONLY_ACTIONS | Populators.SHOT_ACTIONS:
            widgets_to_pack = [
                ref.command_target_label,
                ref.command_scene_optionbox,
            ]
            if action in Populators.SCENE_ONLY_ACTIONS:
                widgets_to_pack.append(ref.command_setting_optionbox)
            if action in Populators.SHOT_ACTIONS:
                widgets_to_pack.append(ref.command_shot_optionbox)

        for widget in widgets_to_pack:
            widget.pack(side="left", padx=5)

        if ref.font_size < 2:
            ref.command_execute_button.pack_forget()
            ref.command_execute_button.pack(side="left", padx=5)
        Populators.update_command_execute_state(ref)

    @staticmethod
    def populate_current_files_table(ref, rows=None):
        if rows is None:
            rows = []

        for widget in ref.current_files_table.winfo_children():
            widget.destroy()
        ref.current_files_table_next_row = 1

        selected_who = getattr(ref, "selected_who", None)
        for row in rows:
            is_own_checkout = (
                selected_who is not None and len(row) > 1 and row[1] == selected_who
            )
            value_style = (
                "CurrentFilesOwnCheckout.TLabel"
                if is_own_checkout
                else "CurrentFilesValue.TLabel"
            )
            for column, value in enumerate(row):
                ttk.Label(
                    ref.current_files_table,
                    text=value,
                    style=value_style,
                ).grid(
                    row=ref.current_files_table_next_row,
                    column=column,
                    sticky="w",
                    padx=(5, 8),
                    pady=2,
                )
            ref.current_files_table_next_row += 1

    @staticmethod
    def populate_recent_files_treeview(ref, rows=None):
        if rows is not None:
            for r in rows:
                t = r.get("values", [])
                u = list(t)
                u = u[:-1] # remove status column
                u[2] = (
                    datetime.strptime(u[2], "%Y-%m-%d %H:%M").strftime(
                        "%b. %d %I:%M %p"
                    )
                    if u[2]
                    else ""
                )
                r["values"] = tuple(u)
        
        # remove rows that aren't mine if ref.recent_files_mine_only
        if getattr(ref, "recent_files_mine_only", None) and ref.recent_files_mine_only.get():
            selected_who = getattr(ref, "selected_who", None)
            if selected_who is not None:
                rows = [
                    row
                    for row in (rows or [])
                    if len(row.get("values", [])) > 1 and row["values"][1] == selected_who
                ]

        treeview = ref.recent_files_treeview
        selection = treeview.selection()
        focused_item = treeview.focus()
        yview = treeview.yview()
        widget_focus = treeview.focus_get()
        if widget_focus is None:
            had_widget_focus = False
        else:
            had_widget_focus = widget_focus == treeview

        if not hasattr(ref, "recent_files_item_ids"):
            ref.recent_files_item_ids = []
        if not hasattr(ref, "recent_files_detached_item_ids"):
            ref.recent_files_detached_item_ids = set()
        ref.recent_file_paths = {}
        ref.recent_file_checkout_owners = {}
        ref.recent_file_metadata = {}
        visible_items = set()
        selected_who = getattr(ref, "selected_who", None)
        for index, row in enumerate(rows or []):
            filepath = row["filepath"]
            values = row["values"]
            tags = (
                ("own_recent_file",)
                if selected_who is not None
                and len(values) > 1
                and values[1] == selected_who
                else ()
            )
            item_id = hashlib.sha256(
                f"{values[1]}\0{filepath}".encode("utf-8")
            ).hexdigest()
            if treeview.exists(item_id):
                treeview.item(item_id, values=values, tags=tags)
            else:
                treeview.insert(
                    "",
                    "end",
                    iid=item_id,
                    values=values,
                    tags=tags,
                )
            visible_items.add(item_id)
            ref.recent_file_paths[item_id] = filepath
            ref.recent_file_checkout_owners[item_id] = row["checked_out_by"]
            ref.recent_file_metadata[item_id] = row["metadata"]
            treeview.move(item_id, "", index)

        for item_id in treeview.get_children(""):
            if item_id not in ref.recent_files_item_ids:
                ref.recent_files_item_ids.append(item_id)
            if item_id not in visible_items:
                treeview.delete(item_id)
                if item_id in ref.recent_files_detached_item_ids:
                    ref.recent_files_detached_item_ids.remove(item_id)

        if selection and selection[0] in visible_items:
            treeview.selection_set(selection)
        if focused_item in visible_items:
            treeview.focus(focused_item)
        if yview:
            treeview.yview_moveto(yview[0])
        if had_widget_focus:
            treeview.focus_set()

    @staticmethod
    def populate_locks_treeview(ref, rows=None):
        treeview = ref.locks_treeview
        selection = treeview.selection()
        selected_paths = {
            ref.all_files_paths[item_id]
            for item_id in selection
            if item_id in getattr(ref, "all_files_paths", {})
        }
        focused_item = treeview.focus()
        focused_path = getattr(ref, "all_files_paths", {}).get(focused_item)
        yview = treeview.yview()
        widget_focus = treeview.focus_get()
        had_widget_focus = widget_focus == treeview

        if not hasattr(ref, "all_files_item_ids"):
            ref.all_files_item_ids = []
        if not hasattr(ref, "all_files_detached_item_ids"):
            ref.all_files_detached_item_ids = set()
        ref.all_files_paths = {}
        ref.all_files_metadata = {}
        visible_items = set()
        for row in rows or []:
            if isinstance(row, dict):
                values = row["values"]
                filepath = row["filepath"]
                metadata = row["metadata"]
                tags = row.get("tags", ())
            else:
                values = row
                filepath = ""
                metadata = {}
                tags = ()
            item = (
                hashlib.sha256(filepath.encode("utf-8")).hexdigest()
                if filepath
                else hashlib.sha256(repr(values).encode("utf-8")).hexdigest()
            )
            if treeview.exists(item):
                treeview.item(item, values=values, tags=tags)
            else:
                treeview.insert(
                    "",
                    "end",
                    iid=item,
                    values=values,
                    tags=tags,
                )
            visible_items.add(item)
            if item not in ref.all_files_item_ids:
                ref.all_files_item_ids.append(item)
            if filepath:
                ref.all_files_paths[item] = filepath
                ref.all_files_metadata[item] = metadata
        for item_id in tuple(ref.all_files_item_ids):
            if item_id not in visible_items:
                if treeview.exists(item_id):
                    treeview.delete(item_id)
                ref.all_files_detached_item_ids.discard(item_id)
                ref.all_files_item_ids.remove(item_id)
        Filters.sort_all_files_treeview(ref, "Details", False)
        selected_items = [
            item_id
            for item_id in ref.all_files_item_ids
            if ref.all_files_paths.get(item_id) in selected_paths
            and item_id not in ref.all_files_detached_item_ids
        ]
        if selected_items:
            treeview.selection_set(selected_items)
        focused_items = [
            item_id
            for item_id in ref.all_files_item_ids
            if ref.all_files_paths.get(item_id) == focused_path
            and item_id not in ref.all_files_detached_item_ids
        ]
        if focused_items:
            treeview.focus(focused_items[0])
        if yview:
            treeview.yview_moveto(yview[0])
        if had_widget_focus:
            treeview.focus_set()

    @staticmethod
    def update_status_bar(ref):
        database_text = (
            "Database connected" if ref.database_connected else "Connection failure"
        )
        database_background = (
            Populators.STATUS_SUCCESS_BACKGROUND
            if ref.database_connected
            else Populators.STATUS_ERROR_BACKGROUND
        )

        blender_text = (
            "Fruitbat ready"
            if ref.blender_ready
            else "Set the path to Fruitbat executable in settings"
        )
        blender_background = (
            Populators.STATUS_SUCCESS_BACKGROUND
            if ref.blender_ready
            else Populators.STATUS_ERROR_BACKGROUND
        )

        if not hasattr(ref, "status_bar_database_connection"):
            ref.status_bar_database_connection = ttk.Label(
                ref.statusbar,
                text=database_text,
                font=ref.status_font,
                anchor="center",
                background=database_background,
                foreground="#ffffff",
            )

            ref.status_bar_database_connection.pack(
                side="left", fill="x", expand=True, padx="2"
            )

        else:
            ref.status_bar_database_connection.configure(
                text=database_text,
                background=database_background,
                foreground="#ffffff",
            )

        if not hasattr(ref, "status_bar_blender_connection"):
            ref.status_bar_blender_connection = ttk.Label(
                ref.statusbar,
                text=blender_text,
                font=ref.status_font,
                anchor="center",
                background=blender_background,
                foreground="#ffffff",
            )
            ref.status_bar_blender_connection.pack(
                side="left", fill="x", expand=True, padx="2"
            )
        else:
            ref.status_bar_blender_connection.configure(
                text=blender_text,
                background=blender_background,
                foreground="#ffffff",
            )
