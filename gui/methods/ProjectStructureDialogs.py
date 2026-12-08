import tkinter as tk
from tkinter import messagebox, ttk


class ProjectStructureDialogs:
    @staticmethod
    def prompt_setting(parent, ref, title, levels, selected_levels=None):
        result = {"value": None}
        popup = tk.Toplevel(parent)
        popup.title(title)
        popup.transient(parent)
        popup.geometry("420x500")
        popup.minsize(360, 300)

        ttk.Label(popup, text="Setting name").pack(
            fill="x", padx=10, pady=(10, 4)
        )
        name_var = tk.StringVar()
        name_entry = ttk.Entry(popup, textvariable=name_var, width=48)
        name_entry.pack(
            fill="x", padx=10, pady=4
        )
        ttk.Label(popup, text="Add to levels").pack(
            anchor="w", padx=10, pady=(8, 2)
        )
        levels_frame = ttk.Frame(popup)
        levels_frame.pack(fill="both", expand=True, padx=10)
        canvas = tk.Canvas(levels_frame, highlightthickness=0)
        scrollbar = ttk.Scrollbar(
            levels_frame,
            orient=tk.VERTICAL,
            command=canvas.yview,
        )
        level_options_frame = ttk.Frame(canvas)
        level_options_window = canvas.create_window(
            (0, 0),
            window=level_options_frame,
            anchor="nw",
        )
        level_options_frame.bind(
            "<Configure>",
            lambda event: canvas.configure(
                scrollregion=(0, 0, event.width, event.height)
            ),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(
                level_options_window,
                width=event.width,
            ),
        )
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        level_vars = {}
        selected_levels = set(selected_levels or [])
        for level in sorted(levels, key=lambda item: int(item["name"])):
            label = (
                f'{level["name"]} - {level["subtitle"]}'
                if level.get("subtitle")
                else level["name"]
            )
            level_vars[level["name"]] = tk.BooleanVar(
                value=level["name"] in selected_levels
            )
            ttk.Checkbutton(
                level_options_frame,
                text=label,
                variable=level_vars[level["name"]],
                takefocus = 0,
            ).pack(anchor="w", padx=16, pady=1)

        buttons = ttk.Frame(popup)
        buttons.pack(fill="x", padx=10, pady=10)

        def finish(accepted):
            if accepted:
                result["value"] = (
                    name_var.get(),
                    [
                        level_name
                        for level_name, variable in level_vars.items()
                        if variable.get()
                    ],
                )
            popup.destroy()

        ProjectStructureDialogs.add_cancel_button(
            buttons, ref, lambda: finish(False)
        ).pack(side="right", padx=(5, 0))
        ttk.Button(
            buttons,
            text="OK",
            command=lambda: finish(True),
        ).pack(side="right")
        popup.protocol("WM_DELETE_WINDOW", lambda: finish(False))
        popup.grab_set()
        name_entry.focus_set()
        popup.wait_window()
        return result["value"]

    @staticmethod
    def prompt_text(parent, ref, title, prompt, initial_value=""):
        result = {"value": None}
        popup = tk.Toplevel(parent)
        popup.title(title)
        popup.transient(parent)
        popup.resizable(False, False)
        ttk.Label(popup, text=prompt).pack(
            fill="x",
            padx=10,
            pady=(10, 4),
        )
        value = tk.StringVar(value=initial_value)
        entry = ttk.Entry(popup, textvariable=value, width=48)
        entry.pack(fill="x", padx=10, pady=4)
        buttons = ttk.Frame(popup)
        buttons.pack(fill="x", padx=10, pady=10)

        def finish(accepted):
            if accepted:
                result["value"] = value.get()
            popup.destroy()

        ProjectStructureDialogs.add_cancel_button(
            buttons,
            ref,
            lambda: finish(False),
        ).pack(side="right", padx=(5, 0))
        ttk.Button(
            buttons,
            text="OK",
            command=lambda: finish(True),
        ).pack(side="right")
        popup.protocol("WM_DELETE_WINDOW", lambda: finish(False))
        popup.grab_set()
        entry.focus_set()
        popup.wait_window()
        return result["value"]

    @staticmethod
    def prompt_scene(parent, ref, title, level=None):
        result = {"value": None}
        popup = tk.Toplevel(parent)
        popup.title(title)
        popup.transient(parent)
        popup.resizable(False, False)
        number_var = tk.StringVar(
            value=level["name"] if level is not None else ""
        )
        subtitle_var = tk.StringVar(
            value=level.get("subtitle", "") if level is not None else ""
        )
        ttk.Label(popup, text="Level number (01-99)").grid(
            row=0, column=0, sticky="w", padx=10, pady=(10, 4)
        )
        number_entry = ttk.Entry(popup, textvariable=number_var, width=12)
        number_entry.grid(row=0, column=1, sticky="ew", padx=10, pady=(10, 4))
        ttk.Label(popup, text="Subtitle (optional)").grid(
            row=1, column=0, sticky="w", padx=10, pady=4
        )
        ttk.Entry(popup, textvariable=subtitle_var, width=42).grid(
            row=1, column=1, sticky="ew", padx=10, pady=4
        )
        buttons = ttk.Frame(popup)
        buttons.grid(row=2, column=0, columnspan=2, sticky="e", padx=10, pady=10)

        def finish(accepted):
            if accepted:
                result["value"] = (number_var.get(), subtitle_var.get())
            popup.destroy()

        ProjectStructureDialogs.add_cancel_button(
            buttons,
            ref,
            lambda: finish(False),
        ).pack(side="right", padx=(5, 0))
        ttk.Button(
            buttons,
            text="OK",
            command=lambda: finish(True),
        ).pack(side="right")
        popup.columnconfigure(1, weight=1)
        popup.protocol("WM_DELETE_WINDOW", lambda: finish(False))
        popup.grab_set()
        number_entry.focus_set()
        popup.wait_window()
        return result["value"]

    @staticmethod
    def prompt_bulk(parent, ref, title, prompt):
        result = {"value": None}
        popup = tk.Toplevel(parent)
        popup.title(title)
        popup.transient(parent)
        popup.geometry("420x300")
        ttk.Label(popup, text=prompt).pack(
            fill="x",
            padx=10,
            pady=(10, 4),
        )
        text_frame = ttk.Frame(popup)
        text_frame.pack(fill="both", expand=True, padx=10, pady=4)
        value = tk.Text(text_frame, height=10, wrap="none")
        vertical_scrollbar = ttk.Scrollbar(
            text_frame,
            orient=tk.VERTICAL,
            command=value.yview,
        )
        horizontal_scrollbar = ttk.Scrollbar(
            text_frame,
            orient=tk.HORIZONTAL,
            command=value.xview,
        )
        value.configure(
            yscrollcommand=vertical_scrollbar.set,
            xscrollcommand=horizontal_scrollbar.set,
        )
        text_frame.grid_columnconfigure(0, weight=1)
        text_frame.grid_rowconfigure(0, weight=1)
        value.grid(row=0, column=0, sticky="nsew")
        vertical_scrollbar.grid(row=0, column=1, sticky="ns")
        horizontal_scrollbar.grid(row=1, column=0, sticky="ew")
        buttons = ttk.Frame(popup)
        buttons.pack(fill="x", padx=10, pady=10)

        def finish(accepted):
            if accepted:
                result["value"] = value.get("1.0", "end-1c")
            popup.destroy()

        ProjectStructureDialogs.add_cancel_button(
            buttons,
            ref,
            lambda: finish(False),
        ).pack(side="right", padx=(5, 0))
        ttk.Button(
            buttons,
            text="Add",
            command=lambda: finish(True),
        ).pack(side="right")
        popup.protocol("WM_DELETE_WINDOW", lambda: finish(False))
        popup.grab_set()
        value.focus_set()
        popup.wait_window()
        return result["value"]

    @staticmethod
    def add_cancel_button(parent, ref, command):
        return tk.Button(
            parent,
            text="Cancel",
            command=command,
            bg="#d9d9d9",
            fg="#212121",
            activebackground="#c6c6c6",
            activeforeground="#212121",
            font=ref.scaled_system_fonts[0],
            relief="flat",
            padx=10,
        )

    @staticmethod
    def bulk_lines(text):
        return [
            (line_number, line.strip())
            for line_number, line in enumerate(text.splitlines(), start=1)
            if line.strip()
        ]

    @staticmethod
    def validate_bulk_names(lines, existing, kind):
        known = {value.casefold() for value in existing}
        values = []
        errors = []
        for line_number, value in lines:
            folded = value.casefold()
            if not value:
                errors.append(f"Line {line_number}: name cannot be empty.")
            elif folded in known:
                errors.append(
                    f"Line {line_number}: duplicate {kind.lower()} {value!r}."
                )
            else:
                known.add(folded)
                values.append(value)
        return values, errors

    @staticmethod
    def validate_unique_name(parent, name, existing, kind):
        name = name.strip()
        if not name:
            messagebox.showerror(
                f"Invalid {kind}",
                f"Enter a {kind.lower()} name.",
                parent=parent,
            )
            return None
        if name.casefold() in {item.casefold() for item in existing}:
            messagebox.showerror(
                f"Duplicate {kind}",
                f"A {kind.lower()} named {name!r} already exists.",
                parent=parent,
            )
            return None
        return name
