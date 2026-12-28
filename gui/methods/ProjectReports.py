import csv
from pathlib import Path
import re
from tkinter import filedialog, messagebox

from gui.objects.BlenderFile import BlenderFileActions, infer_file_metadata


class ProjectReports:
    CATEGORY_OPTIONS = [
        ("Project", None),
        ("Character", BlenderFileActions.CHARACTER_MODEL.value),
        ("Rig", BlenderFileActions.CHARACTER_RIG.value),
        ("Prop", BlenderFileActions.PROP.value),
        ("Graybox", BlenderFileActions.GRAYBOX.value),
        ("Animation", BlenderFileActions.ANIMATE_GRAYBOX.value),
        ("Set", BlenderFileActions.SET_WORK.value),
        ("Preview", BlenderFileActions.CHARACTER_MATERIALS.value),
        ("Shot", BlenderFileActions.COMPOSITE.value),
    ]

    CATEGORY_LABELS = {
        BlenderFileActions.CHARACTER_MODEL.value: "Character",
        BlenderFileActions.CHARACTER_RIG.value: "Rig",
        BlenderFileActions.PROP.value: "Prop",
        BlenderFileActions.GRAYBOX.value: "Graybox",
        BlenderFileActions.ANIMATE_GRAYBOX.value: "Animation",
        BlenderFileActions.SET_WORK.value: "Set",
        BlenderFileActions.CHARACTER_MATERIALS.value: "Preview",
        BlenderFileActions.COMPOSITE.value: "Shot",
    }

    CSV_FIELDS_ALL = (
        "Category",
        "Level",
        "Scene",
        "Setting",
        "Shot",
        "Asset",
        "Filename",
        "Status",
    )

    CSV_FIELDS_BY_ACTION = {
        BlenderFileActions.CHARACTER_MODEL.value: ("Asset", "Filename", "Status"),
        BlenderFileActions.CHARACTER_RIG.value: ("Asset", "Filename", "Status"),
        BlenderFileActions.PROP.value: ("Scene", "Setting", "Asset", "Filename", "Status"),
        BlenderFileActions.GRAYBOX.value: ("Level", "Scene", "Shot", "Filename", "Status"),
        BlenderFileActions.ANIMATE_GRAYBOX.value: ("Level", "Scene", "Shot", "Filename", "Status"),
        BlenderFileActions.SET_WORK.value: ("Level", "Scene", "Setting", "Filename", "Status"),
        BlenderFileActions.CHARACTER_MATERIALS.value: ("Level", "Scene", "Setting", "Filename", "Status"),
        BlenderFileActions.COMPOSITE.value: ("Level", "Scene", "Shot", "Filename", "Status"),
    }

    VERSION_PATTERN = re.compile(r"_(\d+)(?=\.blend$)", re.IGNORECASE)

    @staticmethod
    def _normalize_asset_name(value):
        return "".join(character.casefold() for character in value if character.isalnum())

    @staticmethod
    def _file_belongs_to_project(filepath, metadata, project):
        project_id = metadata.get("project_id")
        if isinstance(project_id, str) and project_id:
            return project_id == project.id
        project_code = str(project.project_code or "").casefold()
        file_project_code = str(metadata.get("project_code", "")).casefold()
        if project_code and file_project_code == project_code:
            return True

        project_name = str(project.name or "").casefold()
        file_project_name = str(metadata.get("project_name", "")).casefold()
        if project_name and file_project_name == project_name:
            return True

        try:
            return Path(filepath).expanduser().resolve().is_relative_to(
                Path(project.directory_path).expanduser().resolve()
            )
        except (OSError, RuntimeError, ValueError):
            return False

    @classmethod
    def _project_files(cls, project, state):
        files = state.get("files", {})
        if not isinstance(files, dict):
            raise ValueError("File metadata must be a JSON object")
        project_files = []
        for filepath, stored_metadata in files.items():
            if not isinstance(filepath, str) or not filepath:
                continue
            metadata = infer_file_metadata(
                filepath,
                state.get("checklists"),
                projects=state.get("projects"),
                file_metadata=stored_metadata if isinstance(stored_metadata, dict) else None,
            )
            if isinstance(stored_metadata, dict):
                metadata.update(stored_metadata)
            if not cls._file_belongs_to_project(filepath, metadata, project):
                continue
            status = str(metadata.get("status", "wip")).casefold()
            if status not in {"wip", "ssot"}:
                status = "unknown"
            version = metadata.get("version")
            if isinstance(version, str) and version.isdigit():
                version_number = int(version)
            elif isinstance(version, int) and not isinstance(version, bool):
                version_number = version
            else:
                match = cls.VERSION_PATTERN.search(filepath)
                version_number = int(match.group(1)) if match else -1
            project_files.append(
                {
                    "filepath": filepath,
                    "metadata": metadata,
                    "status": status,
                    "version": version_number,
                }
            )
        return project_files

    @classmethod
    def _best_file(cls, files, predicate):
        """Return (status_str, filepath) for the best matching file, or ('Not Started', '')."""
        matching = [item for item in files if predicate(item["metadata"])]
        if not matching:
            return "Not Started", ""
        selected = max(
            matching,
            key=lambda item: (
                item["status"] == "ssot",
                item["status"] == "wip",
                item["version"],
                item["filepath"].casefold(),
            ),
        )
        return selected["status"].upper(), selected["filepath"]

    @classmethod
    def _make_row(cls, action_value, level="", scene="", setting="", shot="", asset="", filename="", status="Not Started"):
        """Build a full CSV row dict; write_csv will select only the relevant fields."""
        return {
            "Category": cls.CATEGORY_LABELS[action_value],
            "Level": level,
            "Scene": scene,
            "Setting": setting,
            "Shot": shot,
            "Asset": asset,
            "Filename": filename,
            "Status": status,
        }

    @classmethod
    def _rows_for_action(cls, action_value, project, files):
        """Return all rows for a single action/category."""
        norm = cls._normalize_asset_name

        def matches_field(field, value):
            target = norm(value)
            return lambda metadata: norm(str(metadata.get(field, ""))) == target

        def matches_action(av):
            return lambda metadata: metadata.get("action") == av

        def and_pred(*preds):
            return lambda metadata: all(p(metadata) for p in preds)

        rows = []

        if action_value == BlenderFileActions.CHARACTER_MODEL.value:
            for character in project.characters:
                pred = and_pred(matches_action(action_value), matches_field("character", character))
                status, filepath = cls._best_file(files, pred)
                rows.append(cls._make_row(action_value, asset=character, filename=filepath, status=status))

        elif action_value == BlenderFileActions.CHARACTER_RIG.value:
            for character in project.characters:
                pred = and_pred(matches_action(action_value), matches_field("character", character))
                status, filepath = cls._best_file(files, pred)
                rows.append(cls._make_row(action_value, asset=character, filename=filepath, status=status))

        elif action_value == BlenderFileActions.PROP.value:
            for prop in project.props:
                pred = and_pred(matches_action(action_value), matches_field("prop", prop))
                matched_items = [item for item in files if pred(item["metadata"])]
                if matched_items:
                    best = max(
                        matched_items,
                        key=lambda item: (
                            item["status"] == "ssot",
                            item["status"] == "wip",
                            item["version"],
                            item["filepath"].casefold(),
                        ),
                    )
                    meta = best["metadata"]
                    scene_val = meta.get("scene", "")
                    setting_val = meta.get("setting", "")
                    status = best["status"].upper()
                    filepath = best["filepath"]
                else:
                    scene_val = setting_val = ""
                    status = "Not Started"
                    filepath = ""
                rows.append(cls._make_row(
                    action_value,
                    scene=scene_val,
                    setting=setting_val,
                    asset=prop,
                    filename=filepath,
                    status=status,
                ))

        else:
            # Scene-based actions: iterate project scenes
            for level in project.scenes:
                scene_name = level["name"]
                level_label = (
                    f'{scene_name} - {level["subtitle"]}'
                    if level.get("subtitle")
                    else scene_name
                )

                if action_value in (
                    BlenderFileActions.GRAYBOX.value,
                    BlenderFileActions.ANIMATE_GRAYBOX.value,
                    BlenderFileActions.COMPOSITE.value,
                ):
                    for shot in level.get("shots", []):
                        pred = and_pred(
                            matches_action(action_value),
                            matches_field("scene", scene_name),
                            matches_field("shot", shot),
                        )
                        status, filepath = cls._best_file(files, pred)
                        rows.append(cls._make_row(
                            action_value,
                            level=level_label,
                            scene=scene_name,
                            shot=shot,
                            filename=filepath,
                            status=status,
                        ))

                elif action_value in (
                    BlenderFileActions.SET_WORK.value,
                    BlenderFileActions.CHARACTER_MATERIALS.value,
                ):
                    for setting in level.get("settings", []):
                        pred = and_pred(
                            matches_action(action_value),
                            matches_field("scene", scene_name),
                            matches_field("setting", setting),
                        )
                        status, filepath = cls._best_file(files, pred)
                        rows.append(cls._make_row(
                            action_value,
                            level=level_label,
                            scene=scene_name,
                            setting=setting,
                            filename=filepath,
                            status=status,
                        ))

        return rows

    @classmethod
    def build_status_rows(cls, project, state, action_filter=None):
        """
        Build report rows.

        action_filter=None  → full project report (all categories, CSV_FIELDS_ALL)
        action_filter=<str> → single-category report (CSV_FIELDS_BY_ACTION columns)
        Returns (rows, fieldnames).
        """
        files = cls._project_files(project, state)

        if action_filter is not None:
            rows = cls._rows_for_action(action_filter, project, files)
            fieldnames = cls.CSV_FIELDS_BY_ACTION[action_filter]
            rows = [{k: row.get(k, "") for k in fieldnames} for row in rows]
            return rows, fieldnames

        all_rows = []
        for _label, action_value in cls.CATEGORY_OPTIONS:
            if action_value is None:
                continue
            all_rows.extend(cls._rows_for_action(action_value, project, files))
        return all_rows, cls.CSV_FIELDS_ALL

    @classmethod
    def write_csv(cls, destination, rows, fieldnames):
        with Path(destination).open(
            "w",
            newline="",
            encoding="utf-8-sig",
        ) as report_file:
            writer = csv.DictWriter(report_file, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

    @classmethod
    def export_selected_project_csv(cls, ref):
        project = getattr(ref, "selected_project", None)
        if project is None:
            return

        dropdown_label = ref.project_report_var.get()
        action_filter = None
        for label, action_value in cls.CATEGORY_OPTIONS:
            if label == dropdown_label:
                action_filter = action_value
                break

        try:
            rows, fieldnames = cls.build_status_rows(project, ref._state, action_filter)
        except (TypeError, ValueError) as error:
            messagebox.showerror(
                "Could not build project status report",
                str(error),
                parent=ref.main_window,
            )
            return

        project_slug = re.sub(
            r"[^A-Za-z0-9._-]+",
            "_",
            project.name.strip(),
        ).strip("._") or "project"

        if action_filter is None:
            filename = f"{project_slug}_status_report.csv"
        else:
            category_slug = re.sub(r"[^A-Za-z0-9._-]+", "_", dropdown_label).strip("._")
            filename = f"{project_slug}_{category_slug}_status_report.csv"

        destination = filedialog.asksaveasfilename(
            parent=ref.main_window,
            title="Export Project Status Report",
            initialfile=filename,
            defaultextension=".csv",
            filetypes=(("CSV files", "*.csv"),),
        )
        if not destination:
            return
        try:
            cls.write_csv(destination, rows, fieldnames)
        except (OSError, csv.Error, ValueError) as error:
            messagebox.showerror(
                "Could not export project status report",
                str(error),
                parent=ref.main_window,
            )
            return
        messagebox.showinfo(
            "Project status report exported",
            f"Saved status report to {destination}.",
            parent=ref.main_window,
        )
