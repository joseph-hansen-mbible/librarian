import tkinter as tk
import sys
from pathlib import Path
from tkinter import messagebox

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from gui.resource_paths import gui_resource
from gui.methods.BlenderActions import _StopAllBlenderSessionMonitors


def FossaIcon(main_window):
    icon_path = gui_resource("assets", "icon.png")
    photo = tk.PhotoImage(file=str(icon_path))
    main_window.iconphoto(False, photo)
    main_window.mainloop()


def _cancel_scheduled_callbacks(ref, main_window):
    for timer_name in (
        "main_ready_timer",
        "status_bar_timer",
        "main_file_lists_timer",
        "projects_timer",
        "approval_poll_timer",
        "approval_check_idle_timer",
        "close_poll_timer",
    ):
        timer_id = getattr(ref, timer_name, None)
        if timer_id is None:
            continue
        try:
            main_window.after_cancel(timer_id)
        except tk.TclError:
            pass
        setattr(ref, timer_name, None)


def FossaCloseApplication(ref):
    if getattr(ref, "_close_application_started", False):
        return
    ref._close_application_started = True

    main_window = ref.main_window
    _cancel_scheduled_callbacks(ref, main_window)
    _StopAllBlenderSessionMonitors()

    close = getattr(ref, "_close", None)
    if callable(close):
        close()
        return
    try:
        main_window.destroy()
    except tk.TclError:
        pass
