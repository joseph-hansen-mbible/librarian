import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
from pathlib import Path
import webbrowser

from methods.Filters import Filters
from methods.Populators import Populators
from objects.Project import Project, Status


class CreatorsMaintab:
    @staticmethod
    def create_git_menu(ref):
        menu_bar = tk.Menu(ref, tearoff=False)
        appearance_menu = tk.Menu(menu_bar, tearoff=False)
        appearance_menu.add_command(
            label="Increase Font Size",
            command=ref.increase_font_size,
        )
        appearance_menu.add_command(
            label="Decrease Font Size",
            command=ref.decrease_font_size,
        )
        appearance_menu.add_checkbutton(
            label="Show Checklist As Percentages",
            variable=ref.show_checklist_percentages_var,
            command=ref._toggle_checklist_percentage_display,
        )
        font_menu = tk.Menu(appearance_menu, tearoff=False)
        for font_name in sorted(tkfont.families()):
            font_menu.add_radiobutton(
                label=font_name, command=lambda name=font_name: ref.change_font(name), variable=ref.selected_font, value=font_name
            )
        appearance_menu.add_cascade(label="Font", menu=font_menu)
        
        notes_emoji_menu = tk.Menu(appearance_menu, tearoff=False)
        notes_emoji_menu.add_radiobutton(label="📝", command=lambda: ref._set_notes_emoji("📝"), variable=ref.selected_notes_emoji, value="📝")
        notes_emoji_menu.add_radiobutton(label="🗒️", command=lambda: ref._set_notes_emoji("🗒️"), variable=ref.selected_notes_emoji, value="🗒️")
        notes_emoji_menu.add_radiobutton(label="📃", command=lambda: ref._set_notes_emoji("📃"), variable=ref.selected_notes_emoji, value="📃")
        notes_emoji_menu.add_radiobutton(label="✏️", command=lambda: ref._set_notes_emoji("✏️"), variable=ref.selected_notes_emoji, value="✏️")
        notes_emoji_menu.add_radiobutton(label="🟨", command=lambda: ref._set_notes_emoji("🟨"), variable=ref.selected_notes_emoji, value="🟨")
        notes_emoji_menu.add_radiobutton(label="🟡", command=lambda: ref._set_notes_emoji("🟡"), variable=ref.selected_notes_emoji, value="🟡")
        
        appearance_menu.add_cascade(label="Notes Emoji", menu=notes_emoji_menu)

        menu_bar.add_cascade(label="Appearance", menu=appearance_menu)
        settings_menu = tk.Menu(menu_bar, tearoff=False)
        settings_menu.add_command(
            label="Settings",
            command=ref._show_settings,
        )
        menu_bar.add_cascade(label="Settings", menu=settings_menu)
        tools_menu = tk.Menu(menu_bar, tearoff=False)

        diagnostics_menu = tk.Menu(tools_menu, tearoff=False)
        tools_menu.add_cascade(label="Diagnostics", menu=diagnostics_menu)

        fixes_menu = tk.Menu(tools_menu, tearoff=False)
        tools_menu.add_cascade(label="Fixes", menu=fixes_menu)

        diagnostics_menu.add_command(label="Refresh", command=ref.refresh_git_state)
        fixes_menu.add_command(
            label="Fix Crashed Checkouts",
            command=ref._show_checkouts,
        )
        fixes_menu.add_command(
            label="Fix Missing Incrementals",
            command=ref._fix_missing_incrementals,
        )
        fixes_menu.add_command(
            label="Cleanup Deleted Files",
            command=ref._cleanup_deleted_files,
        )
        fixes_menu.add_command(
            label="Discard Pending SSOT Copies",
            command=ref._discard_pending_ssot_copies,
        )
        fixes_menu.add_command(
            label="Resume Pending SSOT Copies",
            command=ref._resume_pending_ssot_copies,
        )
        tools_menu.add_command(
            label="Show Approval Log",
            command=ref._show_approval_log,
        )
        diagnostics_menu.add_command(
            label="Diagnose Git Metadata Storage",
            command=ref._show_storage_diagnostic,
        )
        diagnostics_menu.add_command(
            label="Process Pending Metadata",
            command=ref._process_pending_metadata,
        )
        fixes_menu.add_command(
            label="Restart Fossa",
            command=ref._confirm_restart,
        )
        tools_menu.add_command(
            label="Pending Approvals",
            command=ref._show_pending_approvals,
        )
        tools_menu.add_command(
            label="Outstanding Approvals",
            command=ref._show_outstanding_approvals,
        )
        menu_bar.add_cascade(label="Tools", menu=tools_menu)
        
        help_menu = tk.Menu(menu_bar, tearoff=False)
        help_menu.add_command(label="Report a Bug", command=lambda: webbrowser.open("https://github.com/joseph-hansen-mbible/librarian/issues/new/choose"))
        help_menu.add_command(label="Request a Feature", command=lambda: webbrowser.open("https://github.com/joseph-hansen-mbible/librarian/issues/new/choose"))
        help_menu.add_command(label="Release Notes", command=lambda: webbrowser.open("https://github.com/joseph-hansen-mbible/librarian/blob/main/CHANGELOG.md"))
        help_menu.add_command(label="Documentation", command=lambda: webbrowser.open("https://github.com/joseph-hansen-mbible/librarian/wiki/Learn-Fossa"))
        menu_bar.add_cascade(label="Help", menu=help_menu)

        ref.configure(menu=menu_bar)
        return menu_bar

    @staticmethod
    def setup_main_window(root):
        root.title("Fossa - MOTB Art Team")
        return root

    @staticmethod
    def create_tab_container(window):
        notebook = ttk.Notebook(window)
        notebook.pack(expand=True, fill="both")
        return notebook

    @staticmethod
    def create_main_toolbar(window):
        toolbar = ttk.Frame(window)
        toolbar.pack(side="top", fill="x")
        return toolbar

    @staticmethod
    def create_main_statusbar(window):
        statusbar = ttk.Frame(window)
        statusbar.pack(side="bottom", fill="x")
        return statusbar

    @staticmethod
    def create_tab_main(notebook):
        main_tab = ttk.Frame(notebook)
        main_tab.pack(fill="both", expand=True)
        notebook.add(main_tab, text="Main")
        return main_tab

    @staticmethod
    def create_tab_all_files(notebook):
        all_files_tab = ttk.Frame(notebook)
        all_files_tab.pack(fill="both", expand=True)
        notebook.add(all_files_tab, text="All Files")
        return all_files_tab

    @staticmethod
    def create_command_entry_frame(parent):
        command_bar_frame = ttk.Frame(parent)
        command_bar_frame.pack(
            fill="x", expand=False, padx=5, pady=40, side="top", anchor="w"
        )
        return command_bar_frame

    @staticmethod
    def fill_command_entry_frame(ref):
        style = ttk.Style(ref.command_bar_frame)
        command_font = ref.command_font
        style.configure("CommandBar.TLabel", font=command_font)
        style.configure("CommandBar.TMenubutton", font=command_font)
        style.configure("Go.TButton", font=command_font, padding=(12, 6))

        ref.command_action_row = ttk.Frame(ref.command_bar_frame)
        ref.command_action_row.pack(side="top", fill="x", anchor="w")
        ref.command_details_row = ttk.Frame(ref.command_bar_frame)
        ref.command_details_row.pack(side="top", fill="x", anchor="w", pady=(5, 0))
        
        ref.command_third_row = ttk.Frame(ref.command_bar_frame)
        ref.command_fourth_row = ttk.Frame(ref.command_bar_frame)
        
        print(ref.font_size)
        if ref.font_size < 2:
            CreatorsMaintab.fill_command_entry_frame_small_text_size(ref)
        else:
            ref.command_third_row.pack(side="top", fill="x", anchor="w", pady=(5, 0))
            ref.command_fourth_row.pack(side="top", fill="x", anchor="w", pady=(5, 0))
            CreatorsMaintab.fill_command_entry_frame_large_text_size(ref)
            # add a third and fourth row for big text size. Have to split methods because 
            # apparently Tkinter does NOT like conditional packing. So I'm packing everything 
            # twice but only showing one of them

    @staticmethod
    def fill_command_entry_frame_small_text_size(ref):
        # For small text sizes:
        # First row: action and project
        # Second row: details and execute button
        command_font = ref.command_font
        action_label = ttk.Label(
            ref.command_action_row,
            text="I want to",
            style="CommandBar.TLabel",
            font=command_font,
        )
        action_label.pack(side="left", padx=5)
        ref.command_action_var = tk.StringVar(value="Action")
        ref.command_action_optionbox = ttk.OptionMenu(
            ref.command_action_row,
            ref.command_action_var,
            "Action",
            "Action",
            style="CommandBar.TMenubutton",
        )
        ref.command_action_optionbox.pack(side="left", padx=5)
        second_command_label = ttk.Label(
            ref.command_details_row,
            text="in",
            style="CommandBar.TLabel",
            font=command_font,
        )
        second_command_label.pack(side="left", padx=5)
        ref.command_project_var = tk.StringVar(value="Project")
        ref.command_project_optionbox = ttk.OptionMenu(
            ref.command_details_row,
            ref.command_project_var,
            "Project",
            "Project",
            style="CommandBar.TMenubutton",
        )
        ref.command_project_optionbox.pack(side="left", padx=5)
        ref.command_target_label = ttk.Label(
            ref.command_details_row,
            text="for",
            style="CommandBar.TLabel",
            font=command_font,
        )
        ref.command_target_label.pack(side="left", padx=5)
        ref.command_character_var = tk.StringVar(value="Character")
        ref.command_character_optionbox = ttk.OptionMenu(
            ref.command_details_row,
            ref.command_character_var,
            "Character",
            "Character",
            style="CommandBar.TMenubutton",
        )
        ref.command_character_optionbox.pack(side="left", padx=5)
        ref.command_prop_var = tk.StringVar(value="Prop")
        ref.command_prop_optionbox = ttk.OptionMenu(
            ref.command_details_row,
            ref.command_prop_var,
            "Prop",
            "Prop",
            style="CommandBar.TMenubutton",
        )
        ref.command_prop_optionbox.pack(side="left", padx=5)
        ref.command_scene_var = tk.StringVar(value="Level")
        ref.command_scene_optionbox = ttk.OptionMenu(
            ref.command_details_row,
            ref.command_scene_var,
            "Level",
            "Level",
            style="CommandBar.TMenubutton",
        )
        ref.command_scene_optionbox.pack(side="left", padx=5)
        ref.command_shot_var = tk.StringVar(value="Shot")
        ref.command_shot_optionbox = ttk.OptionMenu(
            ref.command_details_row,
            ref.command_shot_var,
            "Shot",
            "Shot",
            style="CommandBar.TMenubutton",
        )
        ref.command_shot_optionbox.pack(side="left", padx=5)
        ref.command_setting_var = tk.StringVar(value="Setting")
        ref.command_setting_optionbox = ttk.OptionMenu(
            ref.command_details_row,
            ref.command_setting_var,
            "Setting",
            "Setting",
            style="CommandBar.TMenubutton",
        )
        ref.command_setting_optionbox.pack(side="left", padx=5)
        ref.command_execute_button = ttk.Button(
            ref.command_details_row,
            text="Go",
            style="Go.TButton",
        )
        ref.command_execute_button.pack(side="left", padx=5)
        for optionbox in (
            ref.command_action_optionbox,
            ref.command_project_optionbox,
            ref.command_character_optionbox,
            ref.command_prop_optionbox,
            ref.command_scene_optionbox,
            ref.command_shot_optionbox,
            ref.command_setting_optionbox,
        ):
            optionbox["menu"].configure(font=command_font)
            
    @staticmethod
    def fill_command_entry_frame_large_text_size(ref):
        # For large text sizes:
        # First row: action
        # Second row: project 
        # Third row: details and execute button
        command_font = ref.command_font
        action_label = ttk.Label(
            ref.command_action_row,
            text="I want to",
            style="CommandBar.TLabel",
            font=command_font,
        )
        action_label.pack(side="left", padx=5)
        ref.command_action_var = tk.StringVar(value="Action")
        ref.command_action_optionbox = ttk.OptionMenu(
            ref.command_action_row,
            ref.command_action_var,
            "Action",
            "Action",
            style="CommandBar.TMenubutton",
        )
        ref.command_action_optionbox.pack(side="left", padx=5)
        second_command_label = ttk.Label(
            ref.command_details_row,
            text="in",
            style="CommandBar.TLabel",
            font=command_font,
        )
        second_command_label.pack(side="left", padx=5)
        ref.command_project_var = tk.StringVar(value="Project")
        ref.command_project_optionbox = ttk.OptionMenu(
            ref.command_details_row,
            ref.command_project_var,
            "Project",
            "Project",
            style="CommandBar.TMenubutton",
        )
        ref.command_project_optionbox.pack(side="left", padx=5)
        ref.command_target_label = ttk.Label(
            ref.command_third_row,
            text="for",
            style="CommandBar.TLabel",
            font=command_font,
        )
        ref.command_target_label.pack(side="left", padx=5)
        ref.command_character_var = tk.StringVar(value="Character")
        ref.command_character_optionbox = ttk.OptionMenu(
            ref.command_third_row,
            ref.command_character_var,
            "Character",
            "Character",
            style="CommandBar.TMenubutton",
        )
        ref.command_character_optionbox.pack(side="left", padx=5)
        ref.command_prop_var = tk.StringVar(value="Prop")
        ref.command_prop_optionbox = ttk.OptionMenu(
            ref.command_third_row,
            ref.command_prop_var,
            "Prop",
            "Prop",
            style="CommandBar.TMenubutton",
        )
        ref.command_prop_optionbox.pack(side="left", padx=5)
        ref.command_scene_var = tk.StringVar(value="Level")
        ref.command_scene_optionbox = ttk.OptionMenu(
            ref.command_third_row,
            ref.command_scene_var,
            "Level",
            "Level",
            style="CommandBar.TMenubutton",
        )
        ref.command_scene_optionbox.pack(side="left", padx=5)
        ref.command_shot_var = tk.StringVar(value="Shot")
        ref.command_shot_optionbox = ttk.OptionMenu(
            ref.command_third_row,
            ref.command_shot_var,
            "Shot",
            "Shot",
            style="CommandBar.TMenubutton",
        )
        ref.command_shot_optionbox.pack(side="left", padx=5)
        ref.command_setting_var = tk.StringVar(value="Setting")
        ref.command_setting_optionbox = ttk.OptionMenu(
            ref.command_third_row,
            ref.command_setting_var,
            "Setting",
            "Setting",
            style="CommandBar.TMenubutton",
        )
        ref.command_setting_optionbox.pack(side="left", padx=5)
        ref.command_execute_button = ttk.Button(
            ref.command_fourth_row,
            text="Go",
            style="Go.TButton",
        )
        ref.command_execute_button.pack(side="left", padx=5)
        for optionbox in (
            ref.command_action_optionbox,
            ref.command_project_optionbox,
            ref.command_character_optionbox,
            ref.command_prop_optionbox,
            ref.command_scene_optionbox,
            ref.command_shot_optionbox,
            ref.command_setting_optionbox,
        ):
            optionbox["menu"].configure(font=command_font)
        

    @staticmethod
    def create_current_files_frame(parent):
        current_files_frame = ttk.Frame(parent, style="CurrentFiles.TFrame")
        current_files_frame.pack(
            fill="both", expand=True, side="left", padx=5, pady=5, anchor="s"
        )
        return current_files_frame

    @staticmethod
    def create_current_files_header(ref):
        ttk.Label(
            ref.current_files_frame,
            text="Currently Checked Out",
            font=ref.command_font,
            anchor="w",
            style="CurrentFiles.TLabel",
        ).pack(side="top", fill="x", padx=5, pady=5)

    @staticmethod
    def create_recent_files_frame(parent):
        recent_files_frame = ttk.Frame(parent)
        recent_files_frame.grid(row=0, column=1, columnspan=2, sticky="nsew", padx=(2, 5), pady=5)
        return recent_files_frame

    @staticmethod
    def create_recent_files_header(ref):
        ttk.Label(
            ref.recent_files_frame,
            text="Recent Files",
            font=ref.command_font,
            anchor="w",
        ).pack(side="top", fill="x", pady=5)

    @staticmethod
    def create_recent_files_tree_frame(ref):
        tree_frame = ttk.Frame(ref.recent_files_frame)
        tree_frame.pack(side="top", fill="both", expand=True)
        return tree_frame

    @staticmethod
    def create_recent_files_note_frame(ref):
        notes_frame = ttk.Frame(ref.recent_files_frame)
        notes_frame.pack(side="top", fill="x", expand=False, pady=(5, 0))

        ref.recent_files_mine_only = tk.BooleanVar(ref, value=False)
        ttk.Checkbutton(
            notes_frame,
            text="Show only mine",
            variable=ref.recent_files_mine_only,
            command=lambda: Filters.filter_mine_only_recents(ref),
            takefocus=0,
        ).pack(side="top", anchor="w")

        ttk.Label(
            notes_frame,
            text="Notes",
            font=ref.treeview_heading_font_small,
            anchor="w",
        ).pack(side="top", fill="x", pady=(0, 2))

        notes_text = tk.Text(
            notes_frame,
            height=6,
            wrap="word",
            font=ref.treeview_font,
            state="disabled",
            exportselection=False,
            takefocus=False,
            bg="#2B2D32",
            selectborderwidth=0,
        )
        notes_scrollbar = ttk.Scrollbar(
            notes_frame,
            orient=tk.VERTICAL,
            command=notes_text.yview,
        )
        notes_text.configure(yscrollcommand=notes_scrollbar.set)
        notes_text.pack(side="left", fill="x", expand=True)
        notes_scrollbar.pack(side="right", fill="y")

        ref.recent_files_notes_text = notes_text

    @staticmethod
    def create_recent_files_open_button(ref):
        ref.open_recent_file_button = ttk.Button(
            ref.recent_files_frame,
            text="Open",
            style="Go.TButton",
        )
        ref.open_recent_file_button.pack(side="bottom", fill="x", pady=(5, 0))

    @staticmethod
    def create_file_lists_frame(parent):
        file_lists_frame = ttk.Frame(parent)
        file_lists_frame.pack(fill="both", expand=True, side="top")
        file_lists_frame.grid_columnconfigure(0, weight=6, uniform="file_lists")
        file_lists_frame.grid_columnconfigure(1, weight=5, uniform="file_lists")
        file_lists_frame.grid_rowconfigure(0, weight=1)
        file_lists_frame.ref = parent.ref
        return file_lists_frame

    @staticmethod
    def create_main_content_left_frame(parent):
        left_frame = ttk.Frame(parent)
        left_frame.grid(row=0, column=0, sticky="nsew", padx=(5, 2), pady=5)
        left_frame.ref = parent.ref
        return left_frame

    @staticmethod
    def create_locks_frame(parent):
        parent.grid_columnconfigure(0, weight=2, uniform="all_files")
        parent.grid_columnconfigure(1, weight=1, uniform="all_files")
        parent.grid_rowconfigure(0, weight=1)
        locks_frame = ttk.Frame(parent)
        locks_frame.grid(
            row=0,
            column=0,
            sticky="nsew",
            padx=5,
            pady=5,
        )
        return locks_frame

    @staticmethod
    def create_locks_details_frame(parent):
        locks_details_frame = ttk.Frame(parent)
        locks_details_frame.grid(
            row=0,
            column=1,
            sticky="new",
            padx=5,
            pady=5,
        )
        return locks_details_frame

    @staticmethod
    def create_locks_details_buttons(ref):
        notes_frame = ttk.Frame(ref.locks_details_frame)
        notes_frame.pack(side="top", fill="both", expand=True, pady=(0, 8))
        ttk.Label(
            notes_frame,
            text="File Notes",
            font=ref.treeview_heading_font_small,
            anchor="w",
        ).pack(side="top", fill="x", pady=(0, 2))
        notes_text = tk.Text(
            notes_frame,
            height=8,
            wrap="word",
            font=ref.treeview_font,
            state="disabled",
            exportselection=False,
            takefocus=False,
            bg="#2B2D32",
        )
        notes_scrollbar = ttk.Scrollbar(
            notes_frame,
            orient=tk.VERTICAL,
            command=notes_text.yview,
        )
        notes_text.configure(yscrollcommand=notes_scrollbar.set)
        notes_text.pack(side="left", fill="both", expand=True)
        notes_scrollbar.pack(side="right", fill="y")
        ref.all_files_notes_text = notes_text

        ref.open_file_button = ttk.Button(
            ref.locks_details_frame,
            text="Open File",
            style="Go.TButton",
        )
        ref.ssot_promotion_button = ttk.Button(
            ref.locks_details_frame,
            text="Request SSOT Approval",
        )
        ref.ssot_unlock_button = ttk.Button(
            ref.locks_details_frame,
            text="SSOT Unlock",
        )
        ref.view_ssot_checklist_button = ttk.Button(
            ref.locks_details_frame,
            text="Open SSOT Checklist",
        )
        ref.open_file_button.pack(side="bottom", pady=5, fill="x")
        ref.ssot_unlock_button.pack(side="bottom", pady=5, fill="x")
        ref.view_ssot_checklist_button.pack(side="bottom", pady=5, fill="x")
        ref.ssot_promotion_button.pack(side="bottom", pady=5, fill="x")

    @staticmethod
    def create_locks_treeview(ref):
        columns = ("Details", "Project", "Version", "Type", "Status", "Checklist")
        filter_frame = ttk.Frame(ref.locks_frame)
        filter_frame.pack(fill="x", side="top", padx=5, pady=(0, 5))
        ttk.Label(filter_frame, text="Filter:").pack(side="left", padx=(0, 5))
        ref.all_files_filter_var = tk.StringVar()
        ref.all_files_filter_entry = ttk.Entry(
            filter_frame, textvariable=ref.all_files_filter_var
        )
        ref.all_files_filter_entry.pack(side="left", fill="x", expand=True)
        ttk.Label(filter_frame, text="Type:").pack(side="left", padx=(8, 4))
        ref.all_files_type_filter_var = tk.StringVar(value="All types")
        
        ref.all_files_type_filter = ttk.Combobox(
            filter_frame,
            textvariable=ref.all_files_type_filter_var,
            values=(
                "All types",
                *Populators.ACTION_DISPLAY_NAMES.values(),
            ),
            state="readonly",
            width=13,
        )
        ref.all_files_type_filter.pack(side="right")
        filter_options_frame = ttk.Frame(ref.locks_frame)
        filter_options_frame.pack(
            fill="x",
            side="top",
            padx=5,
            pady=(0, 5),
        )
        ref.all_files_latest_only_var = tk.BooleanVar(ref, value=True)
        ref.no_wip_for_ssot_var = tk.BooleanVar(ref, value=True)
        ttk.Checkbutton(
            filter_options_frame,
            text="Show only latest version of each file",
            variable=ref.all_files_latest_only_var,
            command=lambda: Filters.filter_all_files_treeview(ref),
            takefocus=0,
        ).pack(side="left")
        ttk.Checkbutton(
            filter_options_frame,
            text="Hide WIP files when an SSOT file exists",
            variable=ref.no_wip_for_ssot_var,
            command=lambda: Filters.filter_all_files_treeview(ref),
            takefocus=0,
        ).pack(side="left", padx=(8, 0))

        treeview = ttk.Treeview(
            ref.locks_frame,
            columns=columns,
            show="headings",
        )

        treeview.config(style="AllFiles.Treeview")
        treeview.tag_configure(
            "ssot",
            background="#1f4d2e",
            foreground="#ffffff",
        )
        treeview.tag_configure(
            "checklist_complete",
            background="#f2d675",
            foreground="#111111",
        )
        treeview.tag_configure(
            "version_group_even",
            background="#2b2d32",
            foreground="#eff0f1",
        )
        treeview.tag_configure(
            "version_group_odd",
            background="#35383d",
            foreground="#eff0f1",
        )

        treeview.column("Project", width=80, stretch=False)
        treeview.column("Type", width=120, stretch=False)
        treeview.column("Status", width=60, stretch=False)
        treeview.column("Details", width=220, stretch=True)
        treeview.column("Checklist", width=70, stretch=False)
        treeview.column("Version", width=60, stretch=False)

        for column in columns:
            treeview.heading(
                column,
                text=column,
                command=lambda _column=column: Filters.sort_all_files_treeview(
                    ref, _column, False
                ),
            )
            treeview.column(column, anchor="w")

        v_scrollbar = ttk.Scrollbar(
            ref.locks_frame, orient=tk.VERTICAL, command=treeview.yview
        )

        treeview.configure(yscrollcommand=v_scrollbar.set)
        treeview.pack(side="left", fill="both", expand=True, anchor="w")
        v_scrollbar.pack(side="right", fill="y")

        ref.locks_treeview = treeview
        ref.all_files_item_ids = []
        ref.all_files_detached_item_ids = set()
        ref.recent_files_detached_item_ids = set()
        ref.recent_files_item_ids = []
        Filters.bind_checklist_tooltip(ref, treeview)
        ref.all_files_filter_var.trace_add(
            "write",
            lambda *_: Filters.filter_all_files_treeview(ref),
        )
        ref.all_files_type_filter_var.trace_add(
            "write",
            lambda *_: Filters.filter_all_files_treeview(ref),
        )

    @staticmethod
    def create_file_text_table(parent, ref, columns, column_weights):
        scroll_frame = ttk.Frame(parent, style="CurrentFiles.TFrame")
        scroll_frame.pack(fill="both", expand=True, pady=5)
        canvas = tk.Canvas(
            scroll_frame,
            background="#2b2d32",
            highlightthickness=0,
        )
        scrollbar = ttk.Scrollbar(
            scroll_frame,
            orient=tk.VERTICAL,
            command=canvas.yview,
        )
        canvas.configure(yscrollcommand=scrollbar.set)
        table = ttk.Frame(canvas, style="CurrentFiles.TFrame")
        table_window = canvas.create_window((0, 0), window=table, anchor="nw")
        table.bind(
            "<Configure>",
            lambda _event: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(table_window, width=event.width),
        )
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        ref.current_files_canvas = canvas

        for index, column in enumerate(columns):
            table.grid_columnconfigure(index, weight=column_weights[index])
            ttk.Label(
                table,
                text=column,
                font=ref.treeview_heading_font_small,
                style="CurrentFiles.TLabel",
            ).grid(row=0, column=index, sticky="w", padx=(5, 8), pady=(8, 2))

        return table

    @staticmethod
    def create_current_files_table(ref):
        columns = ("File", "Artist")
        ref.current_files_table = CreatorsMaintab.create_file_text_table(
            ref.current_files_frame,
            ref,
            columns,
            (1, 1),
        )
        ref.current_files_table_next_row = 1

    @staticmethod
    def create_recent_files_treeview(ref):
        columns = ("File", "Artist", "Date")
        treeview = ttk.Treeview(
            ref.recent_files_tree_frame,
            columns=columns,
            show="headings",
            selectmode="browse",
            height=8,
            style="RecentFiles.Treeview",
        )
        treeview.tag_configure(
            "own_recent_file",
            background="#082f4f",
            foreground="#ffffff",
        )
        treeview.column("Date", width=160, stretch=False)
        treeview.column("Artist", width=150, stretch=False)
        treeview.column("File", width=200, stretch=True)
        for column in columns:
            treeview.heading(
                column,
                text=column,
                command=lambda _column=column: Filters.sort_treeview(
                    ref,
                    treeview,
                    _column,
                    False,
                ),
            )
            treeview.column(column, anchor="w")

        v_scrollbar = ttk.Scrollbar(
            ref.recent_files_tree_frame,
            orient=tk.VERTICAL,
            command=treeview.yview,
        )
        treeview.configure(yscrollcommand=v_scrollbar.set)
        treeview.pack(side="left", fill="both", expand=True, anchor="w")
        v_scrollbar.pack(side="right", fill="y")

        ref.recent_files_treeview = treeview
