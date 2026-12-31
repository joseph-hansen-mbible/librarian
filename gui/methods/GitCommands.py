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
from gui.methods.BlenderActions import _BlenderFileMetadata
from gui.methods.Populators import Populators
from gui.methods.GitConfig import PROJECT_ROOT
from gui.objects.BlenderFile import GRAYBOX_PHASE_ACTIONS, BlenderFile


class GitCommandMethods:
    CREATE_CHECKOUT_TIMEOUT_SECONDS = 30

    def _execute_command(self):
        if self._create_file_commands:
            messagebox.showinfo(
                "Blender file creation in progress",
                "Wait for the current file to finish creating and checking out.",
                parent=self.main_window,
            )
            return

        action = self.command_action_var.get()
        project_name = self.command_project_var.get()
        bridge = None
        command_id = None
        try:
            if action == "Action" or project_name == "Project":
                raise ValueError("Choose an action and project before continuing.")
            project = next(
                (project for project in self.projects if project.name == project_name),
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
                Populators.selected_command_level(self) if needs_scene else None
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
            level_ready = (
                selected_level is not None
                and selected_level.get("grayboxing_ready", False) is True
            )
            if action in GRAYBOX_PHASE_ACTIONS and not level_ready:
                raise ValueError(
                    "This level is not ready for the Grayboxing Phase. "
                    "Request approval for 'Ready for Grayboxing Phase' first."
                )
            if not self.blender_ready:
                raise ValueError("Choose a valid Blender executable in Settings.")
            if self.repository is None:
                raise ValueError("Connect to the Git metadata repository first.")
            if not self.selected_who:
                raise ValueError("Choose an artist before creating a Blender file.")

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
                    if action in Populators.SCENE_ONLY_ACTIONS | Populators.PROP_ACTIONS
                    else None
                ),
                prop=prop if action in Populators.PROP_ACTIONS else None,
                checklists=self._state.get("checklists"),
                project_id=project.id,
            )
            filepath = blender_file.get_path(
                project.directory_path,
                project.project_code,
            )
            if not filepath.is_absolute():
                raise ValueError("The project directory must be an absolute path.")
            family = Populators._version_family(filepath)
            try:
                candidates = (
                    path
                    for path in filepath.parent.iterdir()
                    if Populators._version_family(path) == family and path.is_file()
                )
                latest = max(
                    candidates,
                    key=lambda path: (
                        int(path.stem.rsplit("_", 1)[-1]),
                        path.name.casefold(),
                        path.name,
                    ),
                    default=None,
                )
            except FileNotFoundError:
                latest = None
            if latest is not None:
                filepath = latest
                blender_file.version = int(filepath.stem.rsplit("_", 1)[-1])
            file_metadata = _BlenderFileMetadata(blender_file, project)
            file_metadata["project_code"] = project.project_code
            file_metadata["grayboxing_ready"] = level_ready
            if filepath.exists():
                if not filepath.is_file():
                    raise ValueError(f"The Blender file path is not a file: {filepath}")
                self._checkout_and_launch(
                    str(filepath), file_metadata, project_id=project.id
                )
                return
            filepath.parent.mkdir(parents=True, exist_ok=True)
            bridge = self._ensure_local_bridge()
            command_id = bridge.enqueue_blender_command(
                "create_file",
                {
                    "filepath": str(filepath),
                    "checklist": blender_file.checklist,
                    "metadata": {
                        **file_metadata,
                        "notes": "",
                    },
                },
            )
            self._create_file_commands[command_id] = {
                "filepath": str(filepath),
                "artist": self.selected_who,
            }
            self.command_execute_button.configure(state="disabled")
            try:
                self._launch_blender_command(command_id)
            except (OSError, TypeError, ValueError) as error:
                try:
                    bridge.fail_queued_blender_command(command_id, error)
                except (
                    OSError,
                    RuntimeError,
                    sqlite3.Error,
                    ValueError,
                ) as cancel_error:
                    error = RuntimeError(
                        f"{error}\nCould not cancel the queued Blender command: "
                        f"{cancel_error}"
                    )
                finally:
                    self._finish_create_file_command(command_id)
                raise error
        except (OSError, RuntimeError, sqlite3.Error, TypeError, ValueError) as error:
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
                "-W",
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
        process = subprocess.Popen(command, cwd=PROJECT_ROOT)
        self._blender_command_processes[command_id] = process
        return process

    def _update_command_status(self, message):
        self.command_status_var.set(message)

    def _ensure_local_bridge(self):
        if self._bridge is None:
            self._bridge = LocalMetadataBridge(self._bridge_database_path)
        return self._bridge

    def _finish_create_file_command(self, command_id):
        self._create_file_commands.pop(command_id, None)
        Populators.update_command_execute_state(self)

    def _wait_for_created_file_checkout(
        self,
        command_id,
        filepath,
        artist,
        started_at,
    ):
        if command_id not in self._create_file_commands:
            return
        self.refresh_git_state(show_errors=False)
        artist_state = self._state.get("artists", {}).get(artist, {})
        recent_files = (
            artist_state.get("recent_files", [])
            if isinstance(artist_state, dict)
            else []
        )
        if isinstance(artist_state, dict) and (
            artist_state.get("current_file") == filepath
            or isinstance(recent_files, list)
            and filepath in recent_files
        ):
            self._finish_create_file_command(command_id)
            self._update_command_status(
                f"Blender created and checked out {Path(filepath).name}."
            )
            return
        if time.monotonic() - started_at >= self.CREATE_CHECKOUT_TIMEOUT_SECONDS:
            self._finish_create_file_command(command_id)
            message = (
                f"Blender created {Path(filepath).name}, but Git checkout was "
                "not confirmed. Check the Blender connection before editing."
            )
            self._update_command_status(message)
            messagebox.showwarning(
                "Checkout not confirmed",
                message,
                parent=self.main_window,
            )
            return
        self.after(
            500,
            lambda: self._wait_for_created_file_checkout(
                command_id,
                filepath,
                artist,
                started_at,
            ),
        )

    def _release_open_checkout(self, open_request):
        try:
            self.repository.transact_release_checkout(
                uuid4().hex,
                open_request["artist"],
                open_request["filepath"],
                open_request["artist"],
                "failed_open",
            )
        except (GitMetadataError, OSError, RuntimeError, ValueError) as error:
            return error
        refresh = getattr(self, "refresh_git_state", None)
        if callable(refresh):
            refresh(show_errors=False)
        return None

    def _poll_blender_command(self, command_id, started_at):
        ssot_promotion = self._ssot_copy_commands.get(command_id)
        open_request = self._open_file_commands.get(command_id)
        try:
            bridge = self._ensure_local_bridge()
            command = bridge.get_blender_command(command_id)
        except (OSError, sqlite3.Error, ValueError) as error:
            message = f"Could not read Blender command status: {error}"
            self._update_command_status(message)
            self.after(
                1000,
                lambda: self._poll_blender_command(command_id, started_at),
            )
            return

        if command is None:
            self._blender_command_processes.pop(command_id, None)
            self._ssot_copy_commands.pop(command_id, None)
            self._open_file_commands.pop(command_id, None)
            self._finish_create_file_command(command_id)
            if open_request is not None:
                release_error = self._release_open_checkout(open_request)
                if release_error is not None:
                    self._update_command_status(
                        "Blender command disappeared and its checkout could "
                        f"not be released: {release_error}"
                    )
            self._update_file_buttons()
            message = "Blender command disappeared from the local queue."
            self._update_command_status(message)
            messagebox.showerror(
                "Blender command unavailable",
                message,
                parent=self.main_window,
            )
            return
        response = command.get("response")
        if not isinstance(response, dict):
            response = {}
        process = self._blender_command_processes.get(command_id)
        if command["status"] in {"queued", "processing"} and process is not None:
            exit_code = process.poll()
            if exit_code is not None:
                error = RuntimeError(
                    "Blender exited before completing its file command "
                    f"(exit code {exit_code})."
                )
                try:
                    if command["status"] == "queued":
                        failed = bridge.fail_queued_blender_command(
                            command_id,
                            error,
                        )
                    else:
                        failed = bridge.fail_blender_command(command_id, error)
                except (
                    OSError,
                    RuntimeError,
                    sqlite3.Error,
                    ValueError,
                ) as failure_error:
                    self._update_command_status(
                        f"{error}\nCould not record Blender failure: {failure_error}"
                    )
                    self.after(
                        500,
                        lambda: self._poll_blender_command(command_id, started_at),
                    )
                    return
                self.after(
                    0 if failed else 500,
                    lambda: self._poll_blender_command(command_id, started_at),
                )
                return
        if command["status"] == "completed":
            self._blender_command_processes.pop(command_id, None)
            result = response.get("result", {})
            if open_request is not None:
                if (
                    not isinstance(result, dict)
                    or result.get("filepath") != open_request["filepath"]
                ):
                    release_error = self._release_open_checkout(open_request)
                    self._open_file_commands.pop(command_id, None)
                    self._update_file_buttons()
                    message = (
                        "Blender returned a result that does not match the "
                        "reserved checkout."
                    )
                    if release_error is not None:
                        message += (
                            f" The checkout could not be released: {release_error}"
                        )
                    messagebox.showerror(
                        "Invalid Blender open result",
                        message,
                        parent=self.main_window,
                    )
                    return
                self._open_file_commands.pop(command_id, None)
                self._update_command_status(
                    f"Blender opened {Path(open_request['filepath']).name}."
                )
                self.refresh_git_state(show_errors=False)
                self._maybe_auto_start_pending_ssot_copy(open_request["filepath"])
                return
            if ssot_promotion is not None:
                if (
                    not isinstance(result, dict)
                    or result.get("source_filepath")
                    != ssot_promotion["source_filepath"]
                    or result.get("target_filepath")
                    != ssot_promotion["target_filepath"]
                    or result.get("promotion_id") != ssot_promotion["promotion_id"]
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
            filepath = result.get("filepath") if isinstance(result, dict) else None
            create_request = self._create_file_commands.get(command_id)
            if (
                not isinstance(filepath, str)
                or create_request is not None
                and filepath != create_request["filepath"]
            ):
                self._finish_create_file_command(command_id)
                messagebox.showerror(
                    "Invalid Blender create result",
                    "Blender returned a result that does not match the requested file.",
                    parent=self.main_window,
                )
                return
            self._update_command_status(f"Blender created {Path(filepath).name}.")
            if create_request is not None:
                self._wait_for_created_file_checkout(
                    command_id,
                    filepath,
                    create_request["artist"],
                    time.monotonic(),
                )
            elif self.repository is not None:
                self.refresh_git_state(show_errors=False)
            return
        if command["status"] == "failed":
            self._blender_command_processes.pop(command_id, None)
            error = response.get("error", "Blender could not create the file.")
            self._ssot_copy_commands.pop(command_id, None)
            self._finish_create_file_command(command_id)
            if open_request is not None:
                self._open_file_commands.pop(command_id, None)
                release_error = self._release_open_checkout(open_request)
                if release_error is not None:
                    error = (
                        f"{error}\nThe checkout reservation could not be released: "
                        f"{release_error}"
                    )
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
