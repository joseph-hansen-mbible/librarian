from tkinter import ttk

from gui.methods.Creators import CreatorsMaintab as Creators
from gui.methods.CreatorsChecklists import CreatorsChecklists
from gui.methods.CreatorsProjects import CreatorsProjects
from gui.methods.CreatorsSettings import CreatorsSettings
from gui.methods.Populators import Populators
from gui.resource_paths import gui_resource


def build_git_interface(ref):
    style = ttk.Style(ref)
    theme_script = gui_resource("themes", "tkbreezedark", "breeze-dark.tcl")
    ref.tk.call("source", str(theme_script))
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
    ref.setup_fonts()
    ref.main_toolbar_frame = Creators.create_main_toolbar(ref)
    ref.statusbar = Creators.create_main_statusbar(ref)
    Creators.create_git_menu(ref)

    ref.settings_window = CreatorsSettings.create_settings_window(ref)
    CreatorsSettings.create_settings_button(ref, ref.main_toolbar_frame)
    ref.tabs_container = Creators.create_tab_container(ref)
    ref.main_tab = Creators.create_tab_main(ref.tabs_container)
    ref.main_tab.ref = ref
    ref.main_window.ref = ref
    ref.projects_tab = CreatorsProjects.create_projects_tab(
        ref,
        ref.tabs_container,
    )
    ref.projects_tab.ref = ref
    ref.checklists_tab = CreatorsChecklists.create_checklists_tab(
        ref,
        ref.tabs_container,
    )
    ref.checklists_tab.ref = ref
    ref.all_files_tab = Creators.create_tab_all_files(ref.tabs_container)
    ref.all_files_tab.ref = ref

    ref.file_lists_frame = Creators.create_file_lists_frame(ref.main_tab)
    ref.recent_files_frame = Creators.create_recent_files_frame(ref.file_lists_frame)
    ref.main_content_left_frame = Creators.create_main_content_left_frame(
        ref.file_lists_frame
    )
    ref.command_bar_frame = Creators.create_command_entry_frame(
        ref.main_content_left_frame
    )

    ref.current_files_frame = Creators.create_current_files_frame(
        ref.main_content_left_frame
    )
    Creators.create_current_files_header(ref)
    Creators.create_current_files_table(ref)
    Creators.create_recent_files_header(ref)
    ref.recent_files_tree_frame = Creators.create_recent_files_tree_frame(ref)
    Creators.create_recent_files_treeview(ref)
    Creators.create_recent_files_note_frame(ref)
    Creators.create_recent_files_open_button(ref)
    ref.open_recent_file_button.configure(
        command=ref._open_selected_recent_file,
        state="disabled",
    )
    ref.recent_files_treeview.bind(
        "<<TreeviewSelect>>",
        ref._recent_file_selected,
    )

    ref.locks_frame = Creators.create_locks_frame(ref.all_files_tab)
    ref.locks_details_frame = Creators.create_locks_details_frame(ref.all_files_tab)
    Creators.create_locks_treeview(ref)
    Creators.create_locks_details_buttons(ref)
    ref.locks_treeview.bind("<<TreeviewSelect>>", ref._all_file_selected)
    ref.open_file_button.configure(
        command=ref._open_selected_all_file,
        state="disabled",
    )
    ref.view_ssot_checklist_button.configure(
        command=ref._show_selected_file_metadata,
        state="disabled",
    )
    ref.ssot_promotion_button.configure(
        command=ref._request_ssot_promotion,
        state="disabled",
    )
    ref.ssot_unlock_button.configure(
        command=ref._request_ssot_unlock,
        state="disabled",
    )
    CreatorsSettings.create_settings_other_frame(ref)
    CreatorsSettings.create_git_metadata_frame(ref)
    Populators.initialize_git_status_bar(ref)

    Populators.populate_project_listbox(ref, [])
    Populators.populate_recent_files_treeview(ref)
    Populators.populate_current_files_table(ref)
    Populators.populate_locks_treeview(ref)
    
    ref.load_persistence()
    
    Creators.fill_command_entry_frame(ref)
    Populators.initialize_command_bar(ref)

    ref.command_execute_button.configure(command=ref._execute_command)
    
    if ref.selected_who is None:
        CreatorsSettings.create_settings_who_frame(ref)
        Populators.populate_who_listbox(ref, ref.who)
        ref.who_listbox.unbind("<<ListboxSelect>>")
        ref.who_listbox.bind(
            "<<ListboxSelect>>",
            lambda _event: ref._select_who(),
        )
        ref.withdraw()
        CreatorsSettings.show_settings_window(ref)
    ref._update_status_bar()
