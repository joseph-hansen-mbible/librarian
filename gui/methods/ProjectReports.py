import csv
from pathlib import Path
import re
from tkinter import filedialog, messagebox

from gui.objects.BlenderFile import infer_file_metadata


class ProjectReports:
    CSV_FIELDS = (
        "Project",
        "Project Code",
        "Project Status",
        "Category",
        "Asset",
        "Status",
        "File",
    )
    VERSION_PATTERN = re.compile(r"_(\d+)(?=\.blend$)", re.IGNORECASE)

    @staticmethod
    def _normalize_asset_name(value):
        return "".join(character.casefold() for character in value if character.isalnum())

    @staticmethod
    def _file_belongs_to_project(filepath, metadata, project):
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
            metadata = infer_file_metadata(filepath)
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
    def _asset_row(cls, project, category, asset, files, predicate):
        matching = [
            item
            for item in files
            if predicate(item["metadata"])
        ]
        if not matching:
            status = "Not Started"
            filepath = ""
        else:
            selected = max(
                matching,
                key=lambda item: (
                    item["status"] == "ssot",
                    item["status"] == "wip",
                    item["version"],
                    item["filepath"].casefold(),
                ),
            )
            status = selected["status"].upper()
            filepath = selected["filepath"]
        return {
            "Project": project.name,
            "Project Code": project.project_code,
            "Project Status": project.status.value,
            "Category": category,
            "Asset": asset,
            "Status": status,
            "File": filepath,
        }

    @classmethod
    def build_status_rows(cls, project, state):
        files = cls._project_files(project, state)
        rows = []

        def matches(field, value):
            target = cls._normalize_asset_name(value)
            return lambda metadata: cls._normalize_asset_name(
                str(metadata.get(field, ""))
            ) == target

        for character in project.characters:
            rows.append(
                cls._asset_row(
                    project,
                    "Character",
                    character,
                    files,
                    matches("character", character),
                )
            )

        for level in project.scenes:
            scene_name = level["name"]
            level_label = (
                f'{scene_name} - {level["subtitle"]}'
                if level.get("subtitle")
                else scene_name
            )
            scene_matches = matches("scene", scene_name)
            rows.append(
                cls._asset_row(
                    project,
                    "Level",
                    level_label,
                    files,
                    scene_matches,
                )
            )
            for shot in level["shots"]:
                shot_matches = lambda metadata, scene=scene_name, item=shot: (
                    cls._normalize_asset_name(str(metadata.get("scene", "")))
                    == cls._normalize_asset_name(scene)
                    and cls._normalize_asset_name(str(metadata.get("shot", "")))
                    == cls._normalize_asset_name(item)
                )
                rows.append(
                    cls._asset_row(
                        project,
                        "Shot",
                        f"{scene_name} / {shot}",
                        files,
                        shot_matches,
                    )
                )
            for setting in level["settings"]:
                setting_matches = lambda metadata, scene=scene_name, item=setting: (
                    cls._normalize_asset_name(str(metadata.get("scene", "")))
                    == cls._normalize_asset_name(scene)
                    and cls._normalize_asset_name(
                        str(metadata.get("setting", ""))
                    )
                    == cls._normalize_asset_name(item)
                )
                rows.append(
                    cls._asset_row(
                        project,
                        "Setting",
                        f"{scene_name} / {setting}",
                        files,
                        setting_matches,
                    )
                )

        for prop in project.props:
            rows.append(
                cls._asset_row(
                    project,
                    "Prop",
                    prop,
                    files,
                    matches("prop", prop),
                )
            )
        return rows

    @classmethod
    def write_csv(cls, destination, rows):
        with Path(destination).open(
            "w",
            newline="",
            encoding="utf-8-sig",
        ) as report_file:
            writer = csv.DictWriter(report_file, fieldnames=cls.CSV_FIELDS)
            writer.writeheader()
            writer.writerows(rows)

    @classmethod
    def export_selected_project_csv(cls, ref):
        project = getattr(ref, "selected_project", None)
        if project is None:
            return
        try:
            rows = cls.build_status_rows(project, ref._state)
        except (TypeError, ValueError) as error:
            messagebox.showerror(
                "Could not build project status report",
                str(error),
                parent=ref.main_window,
            )
            return
        filename = re.sub(
            r"[^A-Za-z0-9._-]+",
            "_",
            project.name.strip(),
        ).strip("._")
        filename = f"{filename or 'project'}_status_report.csv"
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
            cls.write_csv(destination, rows)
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
