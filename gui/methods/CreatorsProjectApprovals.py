import tkinter as tk
from tkinter import ttk

class CreatorsProjectApprovals:
    @staticmethod
    def show_project_change_approval_dialog(
        ref,
        change,
        on_decision,
        on_close=None,
    ):
        dialog = tk.Toplevel(ref.main_window)
        dialog.title("Project Changes Need Approval")
        dialog.transient(ref.main_window)

        ttk.Label(
            dialog,
            text=(
                f"{change['requester']} requested changes to "
                f"{change['project_name']}:"
            ),
            wraplength=560,
            justify="left",
        ).pack(fill="x", padx=10, pady=10)

        approvals = change.get("approvals", [])
        rejections = change.get("rejections", [])
        required_approvals = change.get("required_approvals", 2)
        approval_names = ", ".join(approvals) if approvals else "none yet"
        rejection_names = ", ".join(rejections) if rejections else "none yet"
        ttk.Label(
            dialog,
            text=f"Approvals: {len(approvals)}/{required_approvals} ({approval_names})",
        ).pack(fill="x", padx=10, pady=(0, 8))
        ttk.Label(
            dialog,
            text=f"Rejections: {rejection_names}",
        ).pack(fill="x", padx=10, pady=(0, 8))

        summary = CreatorsProjectApprovals.describe_project_structure_change(change)
        details_frame = ttk.Frame(dialog)
        details_frame.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        details = tk.Text(details_frame, wrap="word", height=14, state="normal")
        details_scrollbar = ttk.Scrollbar(
            details_frame,
            orient=tk.VERTICAL,
            command=details.yview,
        )
        details.configure(yscrollcommand=details_scrollbar.set)
        details.insert("1.0", summary)
        details.configure(state="disabled")
        details.pack(side="left", fill="both", expand=True)
        details_scrollbar.pack(side="right", fill="y")

        def close_without_decision():
            ref._approval_dialog_open = False
            if on_close is not None:
                on_close()
            dialog.destroy()

        def decide(approved):
            if on_decision(approved):
                dialog.destroy()

        footer = ttk.Frame(dialog)
        footer.pack(fill="x", padx=10, pady=(0, 10))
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
        CreatorsProjectApprovals.fit_dialog_to_content(dialog, 600, 420)
        dialog.grab_set()

    @staticmethod
    def fit_dialog_to_content(dialog, minimum_width, minimum_height):
        dialog.update_idletasks()
        screen_width = dialog.winfo_screenwidth()
        screen_height = dialog.winfo_screenheight()
        max_width = max(1, screen_width - 40)
        max_height = max(1, screen_height - 80)
        width = min(max(minimum_width, dialog.winfo_reqwidth()), max_width)
        height = min(max(minimum_height, dialog.winfo_reqheight()), max_height)
        x = max(0, (screen_width - width) // 2)
        y = max(0, (screen_height - height) // 2)
        dialog.geometry(f"{width}x{height}+{x}+{y}")
        dialog.minsize(width, height)

    @staticmethod
    def describe_project_structure_change(change):
        current = change["current"]
        proposed = change["proposed"]
        lines = []

        if current.get("project_code", "") != proposed.get("project_code", ""):
            lines.append(
                f"~ Project code: {current.get('project_code', '') or 'Not set'} -> "
                f"{proposed.get('project_code', '') or 'Not set'}"
            )
        if current.get("status") != proposed.get("status"):
            lines.append(
                f"~ Project status: {current.get('status', 'Not Started')} -> "
                f"{proposed.get('status', 'Not Started')}"
            )
        for field, label in (
            ("script_path", "Script"),
            ("storyboard_path", "Storyboard"),
        ):
            current_path = current.get(field, "")
            proposed_path = proposed.get(field, "")
            if current_path != proposed_path:
                lines.append(
                    f"~ {label}: {current_path or 'Not set'} -> "
                    f"{proposed_path or 'Not set'}"
                )

        current_characters = set(current["characters"])
        proposed_characters = set(proposed["characters"])
        for character in sorted(proposed_characters - current_characters):
            lines.append(f"+ Character: {character}")
        for character in sorted(current_characters - proposed_characters):
            lines.append(f"- Character: {character}")

        current_props = set(current.get("props", []))
        proposed_props = set(proposed.get("props", []))
        for prop in sorted(proposed_props - current_props):
            lines.append(f"+ Prop: {prop}")
        for prop in sorted(current_props - proposed_props):
            lines.append(f"- Prop: {prop}")

        current_scenes = {level["name"]: level for level in current["scenes"]}
        proposed_scenes = {level["name"]: level for level in proposed["scenes"]}

        def display_scene(level):
            return (
                f'{level["name"]} - {level["subtitle"]}'
                if level.get("subtitle")
                else level["name"]
            )

        for scene_name in sorted(proposed_scenes.keys() - current_scenes.keys()):
            shots = ", ".join(proposed_scenes[scene_name]["shots"]) or "none"
            settings = (
                ", ".join(proposed_scenes[scene_name].get("settings", []))
                or "none"
            )
            lines.append(
                f"+ Level: {display_scene(proposed_scenes[scene_name])} "
                f"(shots: {shots}; settings: {settings})"
            )
        for scene_name in sorted(current_scenes.keys() - proposed_scenes.keys()):
            settings = ", ".join(
                current_scenes[scene_name].get("settings", [])
            ) or "none"
            lines.append(
                f"- Level: {display_scene(current_scenes[scene_name])} "
                f"(settings: {settings})"
            )
        for scene_name in sorted(current_scenes.keys() & proposed_scenes.keys()):
            old_scene = current_scenes[scene_name]
            new_scene = proposed_scenes[scene_name]
            if old_scene.get("subtitle", "") != new_scene.get("subtitle", ""):
                lines.append(
                    f"~ Level {scene_name} subtitle: "
                    f"{old_scene.get('subtitle', '')!r} -> "
                    f"{new_scene.get('subtitle', '')!r}"
                )
            old_settings = set(old_scene.get("settings", []))
            new_settings = set(new_scene.get("settings", []))
            for setting in sorted(new_settings - old_settings):
                lines.append(f"+ Setting {setting!r} in Level {scene_name}")
            for setting in sorted(old_settings - new_settings):
                lines.append(f"- Setting {setting!r} in Level {scene_name}")
            old_shots = set(old_scene["shots"])
            new_shots = set(new_scene["shots"])
            for shot in sorted(new_shots - old_shots):
                lines.append(f"+ Shot {shot} in Level {scene_name}")
            for shot in sorted(old_shots - new_shots):
                lines.append(f"- Shot {shot} in Level {scene_name}")
            old_ready = old_scene.get("grayboxing_ready", False)
            new_ready = new_scene.get("grayboxing_ready", False)
            if new_ready and not old_ready:
                lines.append(
                    f"+ Ready for Grayboxing Phase: Level {scene_name}"
                )
            elif old_ready and not new_ready:
                lines.append(
                    f"- Ready for Grayboxing Phase: Level {scene_name}"
                )

        return "\n".join(lines) if lines else "No differences."
