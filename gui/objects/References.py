from datetime import date, datetime, time
from pathlib import Path
import tkinter as tk
from tkinter import Menu, ttk
from tkinter import messagebox
import tkinter.font as tkFont
import json
from platformdirs import PlatformDirs
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class References:
    DEFAULT_PENDING_APPROVAL_TIME = "08:00"
    FOSSA_VERSION = 250

    # basically a global manager
    def __init__(self):
        pass
    
    def load_persistence(self):
        preferences_path = self._preferences_path()
        if preferences_path.exists():
            with preferences_path.open(mode="r", encoding="utf-8") as file:
                data = json.load(file)
        else:
            data = {"fontsize": 0}
            self._write_preferences(data)

        self.blender_file_path_variable.set(data.get("blender_file_path", ""))
        network_base_path = data.get("network_base_path")

        selected_font = data.get("selected_font", "Helvetica")
        self.selected_font = (
            selected_font
            if isinstance(selected_font, str) and selected_font.strip()
            else "Helvetica"
        )
        
        selected_notes_emoji = data.get("selected_notes_emoji", "📝")
        self.selected_notes_emoji = (
            selected_notes_emoji
            if isinstance(selected_notes_emoji, str) and selected_notes_emoji.strip()
            else "📝"
        )

        if not isinstance(network_base_path, str):
            network_base_path = self.network_base_path_variable.get()
            if network_base_path:
                data["network_base_path"] = network_base_path
                self._write_preferences(data)
        self.network_base_path_variable.set(network_base_path)
        show_checklist_percentages = data.get(
            "show_checklist_percentages",
            False,
        )
        self.show_checklist_percentages_var.set(
            show_checklist_percentages
            if isinstance(show_checklist_percentages, bool)
            else False
        )
        pending_approval_time = data.get(
            "check_pending_approval_time",
            self.DEFAULT_PENDING_APPROVAL_TIME,
        )
        if not isinstance(pending_approval_time, str):
            raise ValueError("Pending approval time must be text in HH:MM format")
        self.check_pending_approval_time = self._parse_pending_approval_time(
            pending_approval_time
        )
        self.check_pending_approval_time_var.set(pending_approval_time)
        timezone_name = data.get("timezone_name", "")
        if not isinstance(timezone_name, str):
            raise ValueError("Pending approval timezone must be a timezone name")
        self.timezone_name = timezone_name.strip()
        if self.timezone_name:
            try:
                ZoneInfo(self.timezone_name)
            except (ZoneInfoNotFoundError, ValueError) as error:
                raise ValueError(
                    f"Unknown pending approval timezone: {self.timezone_name}"
                ) from error
        self.timezone_name_var.set(self.timezone_name)
        last_check = data.get("last_pending_approval_check")
        if last_check is not None and not isinstance(last_check, str):
            raise ValueError("Last pending approval check must be a date")
        self.last_pending_approval_check = (
            date.fromisoformat(last_check) if last_check else None
        )
        self._set_selected_who(data)
        font_size_ticks = data.get("fontsize", 0)
        self.font_size = font_size_ticks
        self._loading_persistence = True
        try:
            for _ in range(
                0,
                font_size_ticks,
                1 if font_size_ticks > 0 else -1,
            ):
                if font_size_ticks > 0:
                    self.increase_font_size()
                else:
                    self.decrease_font_size()
        finally:
            self._loading_persistence = False
        self._apply_selected_font()

    def load_selected_who(self):
        self._set_selected_who(self._read_preferences())

    def _set_selected_who(self, data):
        selected_who = data.get("who_am_i")
        selected_emoji = data.get("selected_notes_emoji", "📝")
        self.selected_notes_emoji = (
            selected_emoji
            if isinstance(selected_emoji, str) and selected_emoji.strip()
            else "📝"
        )
        self.selected_who = (
            selected_who
            if isinstance(selected_who, str) and selected_who in self.who.options
            else None
        )

    def _preferences_path(self):
        dirs = PlatformDirs("Fossa", "Joseph Hansen", ensure_exists=True)
        return Path(dirs.user_data_path) / "prefs.json"

    def _read_preferences(self):
        preferences_path = self._preferences_path()
        if not preferences_path.exists():
            return {"fontsize": 0, "selected_font": "Helvetica", "selected_notes_emoji": "📝"}
        with preferences_path.open(mode="r", encoding="utf-8") as file:
            data = json.load(file)
        if not isinstance(data, dict):
            raise ValueError("Fossa preferences must be a JSON object")
        return data

    def _write_preferences(self, data):
        preferences_path = self._preferences_path()
        with preferences_path.open(mode="w", encoding="utf-8") as file:
            json.dump(data, file)

    def save_blender_file_path(self, blender_file_path):
        data = self._read_preferences()
        data["blender_file_path"] = blender_file_path
        self._write_preferences(data)

    def save_network_base_path(self, network_base_path):
        data = self._read_preferences()
        data["network_base_path"] = network_base_path
        self._write_preferences(data)

    def save_selected_who(self, selected_who):
        data = self._read_preferences()
        data["who_am_i"] = selected_who
        self._write_preferences(data)

    def save_checklist_percentage_preference(self, enabled):
        data = self._read_preferences()
        data["show_checklist_percentages"] = bool(enabled)
        self._write_preferences(data)

    @staticmethod
    def _parse_pending_approval_time(value):
        if not value:
            return None
        try:
            return datetime.strptime(value, "%H:%M").time()
        except ValueError as error:
            raise ValueError(
                "Pending approval time must use 24-hour HH:MM format"
            ) from error

    def save_pending_approval_schedule(self, time_text, timezone_name):
        if not isinstance(time_text, str) or not isinstance(timezone_name, str):
            raise ValueError("Pending approval schedule values must be text")
        normalized_time = time_text.strip()
        normalized_timezone = timezone_name.strip()
        pending_time = self._parse_pending_approval_time(normalized_time)
        if normalized_timezone:
            try:
                ZoneInfo(normalized_timezone)
            except (ZoneInfoNotFoundError, ValueError) as error:
                raise ValueError(
                    f"Unknown pending approval timezone: {normalized_timezone}"
                ) from error
        data = self._read_preferences()
        data["check_pending_approval_time"] = normalized_time
        data["timezone_name"] = normalized_timezone
        self._write_preferences(data)
        self.check_pending_approval_time = pending_time
        self.check_pending_approval_time_var.set(normalized_time)
        self.timezone_name = normalized_timezone
        self.timezone_name_var.set(normalized_timezone)

    def pending_approval_now(self):
        if self.timezone_name:
            return datetime.now(ZoneInfo(self.timezone_name))
        return datetime.now().astimezone()

    def pending_approval_is_due(self, now=None):
        check_time = self.check_pending_approval_time
        if check_time is None:
            return False
        now = now or self.pending_approval_now()
        return (
            now.time().replace(tzinfo=None) >= check_time
            and self.last_pending_approval_check != now.date()
        )

    def mark_pending_approval_opened(self, now=None):
        now = now or self.pending_approval_now()
        self.last_pending_approval_check = now.date()
        data = self._read_preferences()
        data["last_pending_approval_check"] = now.date().isoformat()
        self._write_preferences(data)

    def get_project_structure_draft(self, project_id):
        drafts = self._read_preferences().get("project_structure_drafts", {})
        if not isinstance(drafts, dict):
            raise ValueError("Project structure drafts must be a JSON object")
        draft = drafts.get(project_id)
        return draft if isinstance(draft, dict) else None

    def save_project_structure_draft(self, project_id, draft):
        data = self._read_preferences()
        drafts = data.setdefault("project_structure_drafts", {})
        if not isinstance(drafts, dict):
            raise ValueError("Project structure drafts must be a JSON object")
        drafts[project_id] = draft
        self._write_preferences(data)

    def clear_project_structure_draft(self, project_id):
        data = self._read_preferences()
        drafts = data.get("project_structure_drafts", {})
        if not isinstance(drafts, dict):
            raise ValueError("Project structure drafts must be a JSON object")
        if project_id in drafts:
            del drafts[project_id]
            self._write_preferences(data)

    def save_font_size(self, ticks):
        if getattr(self, "_loading_persistence", False):
            return
        data = self._read_preferences()
        data["fontsize"] = data.get("fontsize", 0) + ticks
        self._write_preferences(data)

    def increase_font_size(self):
        ref = self
        ref.command_font.config(size=ref.command_font.actual()["size"] + 2)
        ref.treeview_heading_font.config(
            size=ref.treeview_heading_font.actual()["size"] + 2
        )
        ref.treeview_font.config(size=ref.treeview_font.actual()["size"] + 2)
        ref.label_font.config(size=ref.label_font.actual()["size"] + 2)
        ref.status_font.config(size=ref.status_font.actual()["size"] + 2)
        for font in ref.scaled_system_fonts:
            font.config(size=font.actual()["size"] + 2)

        ref.small_treeview_font.config(
            size=ref.small_treeview_font.actual()["size"] + 2
        )
        ref.treeview_heading_font_small.config(
            size=ref.treeview_heading_font_small.actual()["size"] + 2
        )
        ref.gray_font.config(size=ref.gray_font.actual()["size"] + 2)
        ref._update_file_treeview_row_heights()

        treeview_heading_adjustment = (
            ref.treeview_heading_font.actual()["size"] - 10
        ) * 10

        ref.recent_files_treeview.column(
            "File", width=80 + treeview_heading_adjustment
        )
        ref.recent_files_treeview.column(
            "Date", width=100 + treeview_heading_adjustment
        )
        ref.recent_files_treeview.column(
            "Artist", width=110 + treeview_heading_adjustment
        )

        ref.locks_treeview.column(
            "Status", width=90 + treeview_heading_adjustment, stretch=False
        )
        ref.locks_treeview.column(
            "Checklist", width=100 + treeview_heading_adjustment, stretch=False
        )
        ref.locks_treeview.column(
            "Details", width=220 + treeview_heading_adjustment, stretch=True
        )
        ref.locks_treeview.column(
            "Version", width=60 + treeview_heading_adjustment, stretch=False
        )

        window_height = ref.main_window.winfo_screenheight()
        screen_height = ref.main_window.winfo_screenheight()
        center_y = int(screen_height / 2 - window_height / 4)
        ref.main_window.geometry(f"{1450}x{550}+{200}+{center_y}")
        ref.main_window.minsize(1200, 550)

        ref.save_font_size(1)
        
        if not self._loading_persistence:
            messagebox.showinfo(
                "Restart Fossa recommended",
                "Restart Fossa to rebuild the layouts adjusted to your font size changes. Some layouts may not display correctly until you restart.",
                parent=self.main_window,
            )

    def decrease_font_size(self):
        ref = self
        ref.command_font.config(size=ref.command_font.actual()["size"] - 2)
        ref.treeview_heading_font.config(
            size=ref.treeview_heading_font.actual()["size"] - 2
        )
        ref.treeview_font.config(size=ref.treeview_font.actual()["size"] - 2)
        ref.label_font.config(size=ref.label_font.actual()["size"] - 2)
        ref.status_font.config(size=ref.status_font.actual()["size"] - 2)
        for font in ref.scaled_system_fonts:
            font.config(size=font.actual()["size"] - 2)

        ref.small_treeview_font.config(
            size=ref.small_treeview_font.actual()["size"] - 2
        )
        ref.treeview_heading_font_small.config(
            size=ref.treeview_heading_font_small.actual()["size"] - 2
        )
        ref.gray_font.config(size=ref.gray_font.actual()["size"] - 2)
        ref._update_file_treeview_row_heights()

        treeview_heading_adjustment = (
            ref.treeview_heading_font.actual()["size"] - 10
        ) * 10

        ref.recent_files_treeview.column(
            "File", width=80 + treeview_heading_adjustment
        )
        ref.recent_files_treeview.column(
            "Date", width=100 + treeview_heading_adjustment
        )
        ref.recent_files_treeview.column(
            "Artist", width=110 + treeview_heading_adjustment
        )

        ref.locks_treeview.column(
            "Status", width=90 + treeview_heading_adjustment, stretch=False
        )
        ref.locks_treeview.column(
            "Checklist", width=100 + treeview_heading_adjustment, stretch=False
        )
        ref.locks_treeview.column(
            "Details", width=220 + treeview_heading_adjustment, stretch=True
        )
        ref.locks_treeview.column(
            "Version", width=60 + treeview_heading_adjustment, stretch=False
        )

        window_height = ref.main_window.winfo_screenheight()
        screen_height = ref.main_window.winfo_screenheight()
        center_y = int(screen_height / 2 - window_height / 4)
        ref.main_window.geometry(f"{1450}x{550}+{200}+{center_y}")
        ref.main_window.minsize(1200, 550)

        ref.save_font_size(-1)
        
        if not self._loading_persistence:
            messagebox.showinfo(
                "Restart Fossa recommended",
                "Restart Fossa to rebuild the layouts adjusted to your font size changes. Some layouts may not display correctly until you restart.",
                parent=self.main_window,
            )


    def change_font(self, font_name):
        self.selected_font = font_name
        self._apply_selected_font()
        self.save_selected_font(font_name)
    
    def _set_notes_emoji(self, emoji):
        self.selected_notes_emoji = emoji
        self.save_selected_notes_emoji(emoji)
        self.refresh_git_state()
        
    def save_selected_notes_emoji(self, emoji):
        data = self._read_preferences()
        data["selected_notes_emoji"] = emoji
        self._write_preferences(data)

    def _apply_selected_font(self):
        font_name = self.selected_font
        self.command_font.config(family=font_name)
        self.treeview_heading_font.config(family=font_name)
        self.treeview_font.config(family=font_name)
        self.label_font.config(family=font_name)
        self.status_font.config(family=font_name)
        for font in self.scaled_system_fonts:
            font.config(family=font_name)

        self.small_treeview_font.config(family=font_name)
        self.treeview_heading_font_small.config(family=font_name)
        self.gray_font.config(family=font_name)

    def save_selected_font(self, font_name):
        data = self._read_preferences()
        data["selected_font"] = font_name
        self._write_preferences(data)

    def _update_file_treeview_row_heights(self):
        style = ttk.Style(self.main_window)
        style.configure(
            "RecentFiles.Treeview",
            rowheight=self.treeview_font.metrics("linespace") + 8,
        )
        style.configure(
            "AllFiles.Treeview",
            rowheight=self.small_treeview_font.metrics("linespace") + 8,
        )

    def setup_fonts(self):
        ref = self
        ref.selected_font = getattr(ref, "selected_font", "Helvetica")
        style = ttk.Style(ref.main_window)
        ref.command_font = tkFont.Font(family=ref.selected_font, size=13, weight="bold")
        ref.scaled_system_fonts = [
            tkFont.nametofont(name)
            for name in ("TkDefaultFont", "TkMenuFont", "TkTextFont")
        ]
        style.configure("CommandBar.TLabel", font=ref.command_font)
        ref.treeview_heading_font = tkFont.Font(
            family=ref.selected_font, size=13, weight="normal"
        )
        style.configure("Treeview.Heading", font=ref.treeview_heading_font)
        ref.treeview_heading_font_small = tkFont.Font(
            family=ref.selected_font, size=11, weight="normal"
        )
        style.configure("Small.Treeview.Heading", font=ref.treeview_heading_font_small)
        ref.treeview_font = tkFont.Font(
            family=ref.selected_font, size=11, weight="normal"
        )
        style.configure("Treeview", font=ref.treeview_font)
        style.configure("RecentFiles.Treeview", font=ref.treeview_font)
        style.configure(
            "RecentFiles.Treeview.Heading",
            font=ref.treeview_heading_font,
        )
        ref.small_treeview_font = tkFont.Font(
            family=ref.selected_font, size=11, weight="normal"
        )
        style.configure("Small.Treeview", font=ref.small_treeview_font)
        style.configure("AllFiles.Treeview", font=ref.small_treeview_font)
        style.configure(
            "AllFiles.Treeview.Heading",
            font=ref.treeview_heading_font_small,
        )
        ref._update_file_treeview_row_heights()
        ref.gray_font = tkFont.Font(family=ref.selected_font, size=11, weight="normal")
        style.configure("Gray.TLabel", font=ref.gray_font, foreground="#b7b7b7")
        style.configure("CurrentFiles.TFrame", background="#2b2d32")
        style.configure("CurrentFiles.TLabel", background="#2b2d32")
        style.configure(
            "CurrentFilesValue.TLabel",
            font=ref.gray_font,
            foreground="#b7b7b7",
            background="#2b2d32",
        )
        style.configure(
            "CurrentFilesOwnCheckout.TLabel",
            font=ref.gray_font,
            foreground="#ffffff",
            background="#082f4f",
        )
        ref.label_font = tkFont.Font(family=ref.selected_font, size=11, weight="normal")
        ref.status_font = tkFont.Font(
            family=ref.selected_font, size=8, weight="normal", slant="italic"
        )
        style.configure("TLabelframe.Label", font=ref.label_font)
