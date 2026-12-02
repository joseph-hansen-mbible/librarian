"""Blender command execution for Git-backed metadata workflows."""

from pathlib import Path
import sqlite3
import subprocess
import sys
from tkinter import messagebox
import time
from uuid import uuid4

from db.git_metadata_prototype import GitMetadataError
from fossa_blender.local_bridge import LocalMetadataBridge
from gui.methods.Populators import Populators
from gui.methods.GitConfig import PROJECT_ROOT
from gui.objects.BlenderFile import BlenderFile


class GitCommandMethods:
    def _execute_command(self):
        action = self.command_action_var.get()
        project_name = self.command_project_var.get()
        try:
            if action == "Action" or project_name == "Project":
                raise ValueError("Choose an action and project before continuing.")
            project = next(
                (
                    project
                    for project in self.projects
                    if project.name == project_name
                ),
                None,
            )
            if project is None:
                raise ValueError("The selected project is no longer available.")
            if action not in Populators.ACTIONS:
                raise ValueError(f"Unknown Blender action {action!r}.")

            needs_scene = (
                action
                in Populators.SCENE_ONLY_ACTIONS
                | Populators.SHOT_ACTIONS
                | Populators.PROP_ACTIONS
            )
            selected_level = (
                Populators.selected_command_level(self)
                if needs_scene
                else None
            )
            scene = selected_level["name"] if selected_level is not None else None
            shot = self.command_shot_var.get()
            character = self.command_character_var.get()
            prop = self.command_prop_var.get()
            setting = self.command_setting_var.get()

            if action in Populators.CHARACTER_ACTIONS and character == "Character":
                raise ValueError("Choose a character before continuing.")
            if action in Populators.PROP_ACTIONS and prop == "Prop":
                raise ValueError("Choose a prop before continuing.")
            if needs_scene and scene is None:
                raise ValueError("Choose a scene before continuing.")
            if action in Populators.SCENE_ONLY_ACTIONS | Populators.PROP_ACTIONS:
                if setting == "Setting":
                    raise ValueError("Choose a setting before continuing.")
            if action in Populators.SHOT_ACTIONS and shot == "Shot":
                raise ValueError("Choose a shot before continuing.")
            if not self.blender_ready:
                raise ValueError("Choose a valid Blender executable in Settings.")

            blender_file = BlenderFile(
                project,
                action,
                scene=scene,
                shot=shot if action in Populators.SHOT_ACTIONS else None,
                character=(
                    character if action in Populators.CHARACTER_ACTIONS else None
                ),
                setting=(
                    setting
                    if action
                    in Populators.SCENE_ONLY_ACTIONS | Populators.PROP_ACTIONS
                    else None
                ),
                prop=prop if action in Populators.PROP_ACTIONS else None,
            )
            filepath = blender_file.get_path(
                project.directory_path,
                project.project_code,
            )
            if not filepath.is_absolute():
                raise ValueError(
                    "The project directory must be an absolute path."
                )
            bridge = self._ensure_local_bridge()
            command_id = bridge.enqueue_blender_command(
                "create_file",
                {
                    "filepath": str(filepath),
                    "checklist": blender_file.checklist,
                    "metadata": {
                        "project_name": project.name,
                        "project_code": project.project_code,
                        "action": action,
                        "scene": scene,
                        "shot": (
                            shot if action in Populators.SHOT_ACTIONS else None
                        ),
                        "character": (
                            character
                            if action in Populators.CHARACTER_ACTIONS
                            else None
                        ),
                        "prop": prop if action in Populators.PROP_ACTIONS else None,
                        "setting": (
                            setting
                            if action
                            in Populators.SCENE_ONLY_ACTIONS
                            | Populators.PROP_ACTIONS
                            else None
                        ),
                        "status": "wip",
                        "checklist": blender_file.checklist,
                        "notes": "",
                    },
                },
            )
            try:
                self._launch_blender_command(command_id)
            except OSError as error:
                bridge.fail_queued_blender_command(command_id, error)
                raise
        except (OSError, ValueError, TypeError) as error:
            messagebox.showerror(
                "Could not create Blender file",
                str(error),
                parent=self.main_window,
            )
            self._update_command_status(str(error))
            return

        self._update_command_status(
            f"Waiting for Blender to create {Path(filepath).name}."
        )
        self._poll_blender_command(command_id, time.monotonic())

    def _launch_blender_command(self, command_id):
        executable = self.blender_file_path_variable.get().strip()
        if not executable:
            raise ValueError("Choose a Blender executable in Settings.")
        if sys.platform == "darwin" and executable.endswith(".app"):
            command = [
                "open",
                "-a",
                executable,
                "--args",
                "--",
                "--fossa-command-id",
                command_id,
            ]
        else:
            command = [
                executable,
                "--",
                "--fossa-command-id",
                command_id,
            ]
        return subprocess.Popen(command, cwd=PROJECT_ROOT)

    def _update_command_status(self, message):
        self.command_status_var.set(message)

    def _ensure_local_bridge(self):
        if self._bridge is None:
            self._bridge = LocalMetadataBridge(self._bridge_database_path)
        return self._bridge

    def _poll_blender_command(self, command_id, started_at):
        ssot_promotion = self._ssot_copy_commands.get(command_id)
        open_request = self._open_file_commands.get(command_id)
        try:
            command = self._ensure_local_bridge().get_blender_command(command_id)
        except (OSError, sqlite3.Error, ValueError) as error:
            message = f"Could not read Blender command status: {error}"
            self._update_command_status(message)
            messagebox.showerror(
                "Could not read Blender command status",
                message,
                parent=self.main_window,
            )
            return

        if command is None:
            self._ssot_copy_commands.pop(command_id, None)
            self._open_file_commands.pop(command_id, None)
            self._update_file_buttons()
            message = "Blender command disappeared from the local queue."
            self._update_command_status(message)
            messagebox.showerror(
                "Blender command unavailable",
                message,
                parent=self.main_window,
            )
            return
        if command["status"] == "completed":
            result = command["response"].get("result", {})
            if open_request is not None:
                self._open_file_commands.pop(command_id, None)
                if (
                    not isinstance(result, dict)
                    or result.get("filepath") != open_request["filepath"]
                ):
                    self._update_file_buttons()
                    messagebox.showerror(
                        "Invalid Blender open result",
                        "Blender returned a result that does not match the reserved checkout.",
                        parent=self.main_window,
                    )
                    return
                self._update_command_status(
                    f"Blender opened {Path(open_request['filepath']).name}."
                )
                self.refresh_git_state(show_errors=False)
                return
            if ssot_promotion is not None:
                if (
                    not isinstance(result, dict)
                    or result.get("source_filepath")
                    != ssot_promotion["source_filepath"]
                    or result.get("target_filepath")
                    != ssot_promotion["target_filepath"]
                    or result.get("promotion_id")
                    != ssot_promotion["promotion_id"]
                ):
                    self._ssot_copy_commands.pop(command_id, None)
                    messagebox.showerror(
                        "Invalid SSOT copy result",
                        "Blender returned a result that does not match the pending promotion.",
                        parent=self.main_window,
                    )
                    return
                try:
                    self.repository.transact_complete_ssot_copy(
                        f"ssot-copy-complete-{ssot_promotion['promotion_id']}",
                        ssot_promotion["source_filepath"],
                        ssot_promotion["target_filepath"],
                        ssot_promotion["promotion_id"],
                    )
                except (GitMetadataError, OSError, ValueError) as error:
                    self._ssot_copy_commands.pop(command_id, None)
                    messagebox.showerror(
                        "SSOT copy saved; metadata update failed",
                        (
                            "Blender created the copy, but Git metadata was not "
                            f"updated. Retry the SSOT copy after resolving the Git error:\n{error}"
                        ),
                        parent=self.main_window,
                    )
                    return
                self._ssot_copy_commands.pop(command_id, None)
                self._update_command_status(
                    f"SSOT copy created: {Path(ssot_promotion['target_filepath']).name}."
                )
                self.refresh_git_state(show_errors=False)
                return
            filepath = result["filepath"]
            self._update_command_status(
                f"Blender created {Path(filepath).name}."
            )
            if self.repository is not None:
                self.refresh_git_state(show_errors=False)
            return
        if command["status"] == "failed":
            error = command["response"].get("error", "Blender could not create the file.")
            self._ssot_copy_commands.pop(command_id, None)
            if open_request is not None:
                self._open_file_commands.pop(command_id, None)
                try:
                    self.repository.transact_release_checkout(
                        uuid4().hex,
                        open_request["artist"],
                        open_request["filepath"],
                        open_request["artist"],
                        "failed_open",
                    )
                except (GitMetadataError, OSError, ValueError) as release_error:
                    error = (
                        f"{error}\nThe checkout reservation could not be released: "
                        f"{release_error}"
                    )
                self.refresh_git_state(show_errors=False)
            self._update_command_status(str(error))
            messagebox.showerror(
                (
                    "Could not create SSOT copy"
                    if ssot_promotion is not None
                    else (
                        "Could not open Blender file"
                        if open_request is not None
                        else "Could not create Blender file"
                    )
                ),
                str(error),
                parent=self.main_window,
            )
            return
        if time.monotonic() - started_at >= 90 and command["status"] == "queued":
            message = (
                "Blender did not respond to the file command. "
                "Confirm the Fossa Blender connector is enabled."
            )
            try:
                cancelled = self._ensure_local_bridge().fail_queued_blender_command(
                    command_id,
                    message,
                )
            except (OSError, sqlite3.Error, ValueError) as error:
                message += f"\nCould not cancel the queued command: {error}"
                self._update_command_status(message)
                messagebox.showerror(
                    "Could not cancel Blender command",
                    message,
                    parent=self.main_window,
                )
                return
            if not cancelled:
                self.after(
                    500,
                    lambda: self._poll_blender_command(command_id, started_at),
                )
                return
            self._poll_blender_command(command_id, started_at)
            return
        if command["status"] == "processing":
            # TODO: Add a processing lease so a crashed Blender instance can be distinguished from a slow save.
            self._update_command_status("Blender is still saving the new file.")
            self.after(
                5000,
                lambda: self._poll_blender_command(command_id, started_at),
            )
            return
        self.after(
            500,
            lambda: self._poll_blender_command(command_id, started_at),
        )
