import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from gui.resource_paths import gui_resource


class CreatorsSettings:
    @staticmethod
    def create_settings_window(ref):
        settings_window = tk.Toplevel(ref.main_window)
        settings_window.title("Settings")
        settings_window.geometry("900x650")
        settings_window.minsize(600, 450)
        if ref.selected_who is not None:
            settings_window.transient(ref.main_window)
        settings_window.withdraw()
        settings_window.protocol(
            "WM_DELETE_WINDOW",
            lambda: (
                settings_window.withdraw()
                if ref.selected_who
                else settings_window.lift()
            ),
        )

        ref.settings_tab = ttk.Frame(settings_window)
        ref.settings_tab.pack(fill="both", expand=True)
        return settings_window

    @staticmethod
    def create_settings_button(ref, parent):
        settings_icon_path = gui_resource("assets", "settings.png")
        ref.settings_icon = tk.PhotoImage(
            file=str(settings_icon_path),
            master=ref.main_window,
        ).subsample(2, 2)
        ref.settings_button = ttk.Button(
            parent,
            image=ref.settings_icon,
            command=lambda: CreatorsSettings.show_settings_window(ref),
        )
        ref.settings_button.pack(side="right", padx=5)

    @staticmethod
    def show_settings_window(ref):
        ref.settings_window.deiconify()
        ref.settings_window.lift()
        ref.settings_window.focus_set()

    @staticmethod
    def create_settings_who_frame(ref):
        who_frame = ttk.LabelFrame(
            ref.settings_tab,
            text="You must set who you are before proceeding",
        )
        who_frame.pack(fill="x", expand=False, padx=5, pady=5, side="top")
        who_listbox = tk.Listbox(
            who_frame,
            height=10,
            exportselection=False,
        )
        who_listbox.pack(side="left", anchor="w", fill="none", expand=True)

        ref.who_listbox = who_listbox
        ref.who_frame = who_frame
        who_listbox.bind(
            "<<ListboxSelect>>",
            lambda _event: CreatorsSettings.select_who(ref),
        )

    @staticmethod
    def select_who(ref):
        selection = ref.who_listbox.curselection()
        if not selection:
            return
        selected_who = ref.who_listbox.get(selection[0])
        try:
            ref.save_selected_who(selected_who)
        except OSError as error:
            messagebox.showerror(
                "Could not save selection",
                f"Your selection could not be saved: {error}",
                parent=ref.settings_window,
            )
            ref.who_listbox.selection_clear(0, tk.END)
            return

        ref.selected_who = selected_who
        ref.who_frame.destroy()
        ref.main_window.deiconify()
        ref.settings_window.withdraw()
        refresh_git_state = getattr(ref, "refresh_git_state", None)
        if callable(refresh_git_state):
            refresh_git_state()
        else:
            from gui.methods.MainLists import FossaUpdateMainFileLists
            from gui.methods.ProjectActions import FossaCheckProjectApprovals

            FossaUpdateMainFileLists(ref, schedule=False)
            FossaCheckProjectApprovals(ref, schedule=False)

    @staticmethod
    def create_settings_other_frame(ref):
        other_frame = ttk.LabelFrame(ref.settings_tab, text="Settings")
        other_frame.pack(fill="x", expand=False, padx=10, pady=10, side="top")

        approval_schedule_frame = ttk.LabelFrame(
            ref.settings_tab,
            text="Pending approvals reminder",
            padding=8,
        )
        approval_schedule_frame.pack(
            fill="x",
            expand=False,
            padx=10,
            pady=(0, 10),
            side="top",
        )
        approval_schedule_frame.columnconfigure(1, weight=1)
        ttk.Label(
            approval_schedule_frame,
            text="Daily time (24-hour HH:MM; blank disables):",
        ).grid(row=0, column=0, sticky="w", padx=(2, 8), pady=3)
        ttk.Entry(
            approval_schedule_frame,
            textvariable=ref.check_pending_approval_time_var,
            width=10,
        ).grid(row=0, column=1, sticky="w", padx=2, pady=3)
        ttk.Label(
            approval_schedule_frame,
            text="Timezone (IANA name; blank uses system timezone):",
        ).grid(row=1, column=0, sticky="w", padx=(2, 8), pady=3)
        ttk.Entry(
            approval_schedule_frame,
            textvariable=ref.timezone_name_var,
        ).grid(row=1, column=1, sticky="ew", padx=2, pady=3)
        ttk.Button(
            approval_schedule_frame,
            text="Save Reminder",
            command=lambda: CreatorsSettings.save_pending_approval_schedule(ref),
        ).grid(row=0, column=2, rowspan=2, padx=(8, 2), sticky="ns")

        other_row = ttk.Frame(other_frame)
        other_row.pack(fill="x", expand=False, padx=5, pady=5)

        blender_file_path_entry = ttk.Entry(
            other_row,
            textvariable=ref.blender_file_path_variable,
        )
        blender_file_path_entry.pack(side="left", fill="x", expand=True)
        blender_file_path_entry.bind(
            "<Return>",
            lambda _event: CreatorsSettings.save_blender_file_path(ref),
        )
        blender_file_path_entry.bind(
            "<FocusOut>",
            lambda _event: CreatorsSettings.save_blender_file_path(ref),
        )
        choose_blender_file_path_button = ttk.Button(
            other_row,
            text="Blender Executable",
            command=lambda: CreatorsSettings.choose_blender_file_path(ref),
        )
        choose_blender_file_path_button.pack(side="right", padx=5)
        ref.blender_file_path_entry = blender_file_path_entry

        network_row = ttk.Frame(other_frame)
        network_row.pack(fill="x", expand=False, padx=5, pady=5)
        network_base_path_entry = ttk.Entry(
            network_row,
            textvariable=ref.network_base_path_variable,
        )
        network_base_path_entry.pack(side="left", fill="x", expand=True)
        network_base_path_entry.bind(
            "<Return>",
            lambda _event: CreatorsSettings.save_network_base_path(ref),
        )
        network_base_path_entry.bind(
            "<FocusOut>",
            lambda _event: CreatorsSettings.save_network_base_path(ref),
        )
        choose_network_base_path_button = ttk.Button(
            network_row,
            text="Network Folder",
            command=lambda: CreatorsSettings.choose_network_base_path(ref),
        )
        choose_network_base_path_button.pack(side="right", padx=5)
        ref.network_base_path_entry = network_base_path_entry

        ttk.Button(
            ref.settings_tab,
            text="Increase Font Size",
            command=ref.increase_font_size,
        ).pack(padx=10, pady=(0, 5), anchor="w")
        ttk.Button(
            ref.settings_tab,
            text="Decrease Font Size",
            command=ref.decrease_font_size,
        ).pack(padx=10, pady=(0, 10), anchor="w")

    @staticmethod
    def create_git_metadata_frame(ref):
        frame = ttk.LabelFrame(
            ref.settings_tab,
            text="GitHub metadata connection",
            padding=8,
        )
        ref.git_settings_frame = frame
        frame.pack(fill="x", expand=False, padx=10, pady=(0, 8))
        frame.columnconfigure(1, weight=1)
        fields = (
            ("GitHub metadata root", ref.git_url_var),
            ("Branch", ref.git_branch_var),
            ("Artist / commit name", ref.git_artist_name_var),
            ("Commit email", ref.git_artist_email_var),
        )
        ref.git_settings_entries = {}
        for row, (label, variable) in enumerate(fields):
            ttk.Label(frame, text=label).grid(
                row=row,
                column=0,
                sticky="w",
                padx=(2, 8),
                pady=3,
            )
            entry = ttk.Entry(
                frame,
                textvariable=variable,
                state=(
                    "normal"
                    if label != "GitHub metadata root" or ref.test_harness
                    else "readonly"
                ),
            )
            entry.grid(
                row=row,
                column=1,
                sticky="ew",
                padx=2,
                pady=3,
            )
            ref.git_settings_entries[label] = entry
        ref.git_connect_button = ttk.Button(
            frame,
            text="Connect / Refresh",
            command=ref._connect,
        )
        ref.git_connect_button.grid(
            row=0,
            column=2,
            rowspan=2,
            padx=(8, 2),
            sticky="ns",
        )
        ttk.Label(
            frame,
            text="First-time GitHub sign-in instructions are below.",
        ).grid(row=2, column=2, rowspan=2, padx=(8, 2), sticky="w")
        ttk.Label(frame, textvariable=ref.git_status_message_var).grid(
            row=4,
            column=0,
            columnspan=3,
            sticky="w",
            padx=2,
            pady=(6, 2),
        )
        ttk.Label(
            frame,
            text=(
                "First-time setup on each Mac:\n"
                "1. In Terminal, run: brew install --cask git-credential-manager\n"
                "2. Run: git credential-manager configure\n"
                "3. Click Connect / Refresh and complete the GitHub browser sign-in.\n"
                "Use an account with access to museumofthebible/blender-tools and "
                "approve organization SSO if prompted. Fossa does not store your "
                "GitHub credentials."
            ),
            justify="left",
            wraplength=780,
        ).grid(
            row=5,
            column=0,
            columnspan=3,
            sticky="w",
            padx=2,
            pady=(8, 2),
        )

    @staticmethod
    def choose_blender_file_path(ref):
        blender_file_path = filedialog.askopenfilename(
            parent=ref.settings_window,
            title="Select Blender executable",
            filetypes=(("Blender executable", "*"), ("All files", "*")),
        )
        if blender_file_path:
            ref.blender_file_path_variable.set(blender_file_path)
            CreatorsSettings.save_blender_file_path(ref)

    @staticmethod
    def save_blender_file_path(ref):
        ref.save_blender_file_path(ref.blender_file_path_variable.get())
        ref.update_status_bar()

    @staticmethod
    def choose_network_base_path(ref):
        network_base_path = filedialog.askdirectory(
            parent=ref.settings_window,
            title="Select network folder",
            mustexist=True,
        )
        if network_base_path:
            ref.network_base_path_variable.set(network_base_path)
            CreatorsSettings.save_network_base_path(ref)

    @staticmethod
    def save_network_base_path(ref):
        ref.save_network_base_path(ref.network_base_path_variable.get())
        ref.update_status_bar()

    @staticmethod
    def save_pending_approval_schedule(ref):
        try:
            ref.save_pending_approval_schedule(
                ref.check_pending_approval_time_var.get(),
                ref.timezone_name_var.get(),
            )
        except (OSError, ValueError) as error:
            messagebox.showerror(
                "Could not save pending approvals reminder",
                str(error),
                parent=ref.settings_window,
            )
