import tkinter as tk
from tkinter import messagebox, ttk

from gui.resource_paths import gui_resource


PALETTES = {
    "dark": {
        "background": "#31363b", "foreground": "#eff0f1",
        "field": "#25292d", "surface": "#2b2d32", "muted": "#b7b7b7",
        "alternate": "#35383d", "card": "#3b4045", "log": "#232629",
        "accent": "#3daee9",
        "success_background": "#24482a", "success_foreground": "#ffffff",
        "error_background": "#6d2929", "error_foreground": "#ffffff",
        "own_background": "#082f4f", "own_foreground": "#ffffff",
        "ssot_background": "#1f4d2e", "ssot_foreground": "#ffffff",
        "checklist_background": "#f2d675", "checklist_foreground": "#111111",
        "go_foreground": "#ffffff",
    },
    "light": {
        "background": "#eff0f1", "foreground": "#31363b",
        "field": "#ffffff", "surface": "#f8f9fa", "muted": "#505960",
        "alternate": "#e6e9ec", "card": "#ffffff", "log": "#e0e4e7",
        "accent": "#126b99",
        "success_background": "#c8e6c9", "success_foreground": "#173f1e",
        "error_background": "#ffcdd2", "error_foreground": "#651c23",
        "own_background": "#cee5f5", "own_foreground": "#173c58",
        "ssot_background": "#c8e6c9", "ssot_foreground": "#173f1e",
        "checklist_background": "#fff0bd", "checklist_foreground": "#4b3900",
        "go_foreground": "#173f1e",
    },
}

THEMES = {
    "dark": ("breeze-dark", ("tkbreezedark", "breeze-dark.tcl")),
    "light": ("breeze", ("tkbreezelight", "breeze.tcl")),
}


def configure_file_tree_tags(tree, colors):
    for tag, background, foreground in (
        ("ssot", colors["ssot_background"], colors["ssot_foreground"]),
        ("checklist_complete", colors["checklist_background"], colors["checklist_foreground"]),
        ("version_group_even", colors["surface"], colors["foreground"]),
        ("version_group_odd", colors["alternate"], colors["foreground"]),
    ):
        tree.tag_configure(tag, background=background, foreground=foreground)


def configure_recent_tree_tags(tree, colors):
    tree.tag_configure(
        "own_recent_file",
        background=colors["own_background"], foreground=colors["own_foreground"],
    )


def _update_classic_widgets(widget, colors):
    if isinstance(widget, (tk.Tk, tk.Toplevel)):
        widget.configure(background=colors["background"])
    elif isinstance(widget, tk.Listbox):
        widget.configure(
            background=colors["field"], foreground=colors["foreground"],
            selectbackground="#3daee9", selectforeground="white",
            borderwidth=0, highlightthickness=0, relief="flat",
        )
    elif isinstance(widget, tk.Text):
        widget.configure(
            background=colors["log"] if getattr(widget, "_fossa_approval_log", False)
            else colors["surface"],
            foreground=colors["foreground"], insertbackground=colors["foreground"],
            selectbackground="#3daee9", selectforeground="white",
        )
        if getattr(widget, "_fossa_approval_log", False):
            widget.tag_configure(
                "card", background=colors["card"],
                lmargincolor=colors["card"], rmargincolor=colors["card"],
            )
            widget.tag_configure("card_top", foreground=colors["accent"])
    elif isinstance(widget, tk.Canvas):
        widget.configure(background=colors["surface"] if getattr(
            widget, "_fossa_current_files", False
        ) else colors["background"])
    elif isinstance(widget, tk.Label) and getattr(widget, "_fossa_checklist_tooltip", False):
        widget.configure(background=colors["field"], foreground=colors["foreground"])
    for child in widget.winfo_children():
        _update_classic_widgets(child, colors)


def apply_theme(ref, theme):
    if theme not in THEMES:
        raise ValueError(f"Unknown appearance theme: {theme!r}")
    theme_name, parts = THEMES[theme]
    style = ttk.Style(ref)
    if theme_name not in style.theme_names():
        ref.tk.call("source", str(gui_resource("themes", *parts)))
    style.theme_use(theme_name)
    colors = PALETTES[theme]
    ref._appearance_theme = theme
    ref.theme_var.set(theme)

    for option, value in {
        "*Listbox.background": colors["field"],
        "*Listbox.foreground": colors["foreground"],
        "*Listbox.selectBackground": "#3daee9",
        "*Listbox.selectForeground": "white",
        "*Listbox.borderWidth": 0,
        "*Listbox.highlightThickness": 0,
        "*Listbox.relief": "flat",
        "*Text.background": colors["surface"],
        "*Text.foreground": colors["foreground"],
        "*Text.insertBackground": colors["foreground"],
        "*Text.selectBackground": "#3daee9",
        "*Text.selectForeground": "white",
        "*Canvas.background": colors["background"],
        "*Toplevel.background": colors["background"],
    }.items():
        ref.option_add(option, value, "interactive")

    style.map(
        "TNotebook.Tab",
        background=[("selected", colors["field"]), ("active", colors["alternate"])],
        foreground=[("selected", colors["foreground"])],
    )
    style.configure("Go.TButton", foreground=colors["go_foreground"], padding=(12, 6))
    style.configure(
        "Approve.TButton", foreground=colors["success_foreground"],
        background=colors["success_background"],
    )
    style.configure(
        "Reject.TButton", foreground=colors["error_foreground"],
        background=colors["error_background"],
    )
    style.configure("Gray.TLabel", foreground=colors["muted"])
    style.configure("CurrentFiles.TFrame", background=colors["surface"])
    style.configure("CurrentFiles.TLabel", background=colors["surface"])
    style.configure(
        "CurrentFilesValue.TLabel", foreground=colors["muted"],
        background=colors["surface"],
    )
    style.configure(
        "CurrentFilesOwnCheckout.TLabel", foreground=colors["own_foreground"],
        background=colors["own_background"],
    )
    if hasattr(ref, "command_font"):
        for name, font in (
            ("CommandBar.TLabel", ref.command_font),
            ("CommandBar.TMenubutton", ref.command_font),
            ("Go.TButton", ref.command_font),
            ("Treeview.Heading", ref.treeview_heading_font),
            ("Small.Treeview.Heading", ref.treeview_heading_font_small),
            ("Treeview", ref.treeview_font),
            ("RecentFiles.Treeview", ref.treeview_font),
            ("RecentFiles.Treeview.Heading", ref.treeview_heading_font),
            ("Small.Treeview", ref.small_treeview_font),
            ("AllFiles.Treeview", ref.small_treeview_font),
            ("AllFiles.Treeview.Heading", ref.treeview_heading_font_small),
            ("Gray.TLabel", ref.gray_font),
            ("CurrentFilesValue.TLabel", ref.gray_font),
            ("CurrentFilesOwnCheckout.TLabel", ref.gray_font),
            ("TLabelframe.Label", ref.label_font),
        ):
            style.configure(name, font=font)
        ref._update_file_treeview_row_heights()

    tree = getattr(ref, "locks_treeview", None)
    if tree is not None:
        configure_file_tree_tags(tree, colors)
    tree = getattr(ref, "recent_files_treeview", None)
    if tree is not None:
        configure_recent_tree_tags(tree, colors)
    for label_name, state_name in (
        ("status_bar_github_connection", "database_connected"),
        ("status_bar_network_drive_connection", "network_drive_ready"),
        ("status_bar_blender_connection", "blender_ready"),
        ("status_bar_database_connection", "database_connected"),
    ):
        label = getattr(ref, label_name, None)
        if label is not None:
            status = "success" if getattr(ref, state_name) else "error"
            label.configure(
                background=colors[f"{status}_background"],
                foreground=colors[f"{status}_foreground"],
            )
    _update_classic_widgets(ref, colors)


def change_theme(ref):
    previous = ref._appearance_theme
    selected = ref.theme_var.get()
    try:
        apply_theme(ref, selected)
        data = ref._read_preferences()
        data["theme"] = selected
        ref._write_preferences(data)
    except (OSError, ValueError, tk.TclError) as error:
        apply_theme(ref, previous)
        messagebox.showerror(
            "Could not change theme", str(error), parent=ref.main_window,
        )
