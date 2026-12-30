"""Git metadata connection, settings, and refresh timer methods."""

from concurrent.futures import Future
import hashlib
import json
import os
from pathlib import Path
import threading
from tkinter import messagebox
from db.git_metadata_prototype import GitMetadataError, GitMetadataRepository
from fossa_blender.local_bridge import LocalMetadataBridge
from gui.methods.Populators import Populators
from gui.metadata_bridge import GitMetadataBridgeProcessor
from gui.methods.GitConfig import GITHUB_REPOSITORY_URL, GITHUB_METADATA_PATH


class GitConnectionMethods:
    def _read_connection_settings(self):
        try:
            with self._settings_file.open("r", encoding="utf-8") as file:
                settings = json.load(file)
        except FileNotFoundError:
            return {}
        except (OSError, json.JSONDecodeError) as error:
            self._settings_load_error = str(error)
            return {}
        return settings if isinstance(settings, dict) else {}

    def _save_connection_settings(self):
        path = self._settings_file
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = path.with_suffix(".tmp")
        with temporary_path.open("w", encoding="utf-8") as file:
            json.dump(
                {
                    "remote_url": (
                        self.git_url_var.get().strip()
                        if self.test_harness
                        else GITHUB_REPOSITORY_URL
                    ),
                    "data_root": self.git_url_var.get().strip(),
                    "metadata_path": (
                        "metadata.json"
                        if self.test_harness
                        else GITHUB_METADATA_PATH
                    ),
                    "branch": self.git_branch_var.get().strip(),
                    "artist_name": self.git_artist_name_var.get().strip(),
                    "artist_email": self.git_artist_email_var.get().strip(),
                },
                file,
                sort_keys=True,
                indent=2,
            )
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary_path, path)

    def _connect(self):
        remote_url = (
            self.git_url_var.get().strip()
            if self.test_harness
            else GITHUB_REPOSITORY_URL
        )
        metadata_path = (
            "metadata.json"
            if self.test_harness
            else GITHUB_METADATA_PATH
        )
        branch = self.git_branch_var.get().strip()
        artist_name = self.git_artist_name_var.get().strip()
        artist_email = self.git_artist_email_var.get().strip()
        if not all((remote_url, branch, artist_name, artist_email)):
            self.git_status_var.set("Connection failure")
            message = (
                "Enter the GitHub metadata root, branch, artist name, and email."
                if self.test_harness
                else "Enter the branch, artist / commit name, and commit email."
            )
            self.git_status_message_var.set(message)
            messagebox.showerror(
                "GitHub connection details required",
                message,
                parent=self.main_window,
            )
            return
        key = hashlib.sha256(
            f"{remote_url}\n{branch}\n{metadata_path}".encode("utf-8")
        ).hexdigest()[:24]
        try:
            repository = GitMetadataRepository.connect(
                remote_url,
                self._working_tree_root / key,
                artist_name,
                artist_email,
                branch=branch,
                metadata_path=metadata_path,
            )
            self._save_connection_settings()
        except (GitMetadataError, OSError, ValueError) as error:
            self.git_status_var.set("Connection failure")
            self.git_status_message_var.set(
                f"Could not access GitHub data root "
                f"{self.git_url_var.get().strip()}: {error}"
            )
            self._update_status_bar()
            messagebox.showerror(
                "GitHub repository access failed",
                "Fossa could not access the GitHub data root "
                f"{self.git_url_var.get().strip()}.\n\n"
                "Confirm that your GitHub account has access to "
                "museumofthebible/blender-tools. On macOS, install and configure "
                "Git Credential Manager using the instructions in Settings, "
                f"then retry.\n\nDetails: {error}",
                parent=self.main_window,
            )
            return
        self.repository = repository
        self.git_repository = repository
        if self.selected_who is None:
            self.selected_who = artist_name
        self.git_status_var.set("Git metadata connected")
        self.git_status_message_var.set(
            f"Connected to {self.git_url_var.get().strip()} ({branch}). "
            "Credentials remain in Git Credential Manager."
        )
        self._start_bridge_processor()
        self.refresh_git_state()

    def _start_bridge_processor(self):
        if self._bridge_processor is not None:
            self._bridge_processor.close()
        if self._bridge is None:
            self._bridge = LocalMetadataBridge(self._bridge_database_path)
        self._bridge_processor = GitMetadataBridgeProcessor(
            self._bridge,
            self.repository,
        )
        if self._bridge_timer is None:
            self._poll_bridge()

    def _poll_bridge(self):
        if self._bridge_processor is None:
            self._bridge_timer = None
            return
        self._bridge_processor.poll()
        self._bridge_timer = self.after(250, self._poll_bridge)

    def _schedule_refresh(self):
        repository = self.repository
        if repository is None:
            self._refresh_timer = self.after(5000, self._schedule_refresh)
            return
        # git fetch takes most of a second, so only the UI update runs on this thread.
        pending = Future()

        def read():
            try:
                pending.set_result(repository.read())
            except Exception as error:
                pending.set_exception(error)

        threading.Thread(target=read, daemon=True).start()
        self._refresh_timer = self.after(
            50, self._finish_refresh, pending, repository, self._state
        )

    def _finish_refresh(self, pending, repository, state_at_start):
        if not pending.done():
            self._refresh_timer = self.after(
                50, self._finish_refresh, pending, repository, state_at_start
            )
            return
        # A refresh made while we were fetching is newer than this result.
        if self.repository is repository and self._state is state_at_start:
            self.refresh_git_state(show_errors=False, read=pending.result)
        self._refresh_timer = self.after(5000, self._schedule_refresh)

    def _update_status_bar(self):
        Populators.update_git_status_bar(self)

    def _select_who(self):
        selection = self.who_listbox.curselection()
        if not selection:
            return
        selected = self.who_listbox.get(selection[0])
        try:
            self.save_selected_who(selected)
        except OSError as error:
            messagebox.showerror(
                "Could not save selection",
                str(error),
                parent=self.settings_window,
            )
            return
        self.selected_who = selected
        self.who_frame.destroy()
        self.deiconify()
        self.settings_window.withdraw()
        self._update_status_bar()
        self.refresh_git_state()

    def _show_settings(self):
        self.settings_window.deiconify()
        self.settings_window.lift()
        self.settings_window.focus_set()
