import argparse
from pathlib import Path
import sys
import tkinter as tk

GUI_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = GUI_ROOT.parent
if str(GUI_ROOT) not in sys.path:
    sys.path.insert(0, str(GUI_ROOT))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fossa_blender.local_bridge import fossa_app_data_path
from gui.methods.GitConnection import GitConnectionMethods
from gui.methods.GitCommands import GitCommandMethods
from gui.methods.GitDialogs import GitDialogMethods
from gui.methods.GitFiles import GitFileMethods
from gui.methods.GitLifecycle import build_git_interface
from gui.methods.GitState import GitStateMethods
from gui.methods.GitConfig import GITHUB_DATA_ROOT
from gui.methods.BlenderActions import _StopAllBlenderSessionMonitors
from gui.objects.References import References
from gui.whoami.Who import Who


class FossaApp(
    tk.Tk,
    References,
    GitConnectionMethods,
    GitStateMethods,
    GitFileMethods,
    GitDialogMethods,
    GitCommandMethods,
):
    """Fossa desktop GUI backed by the configured Git metadata repository."""

    def __init__(
        self,
        repository=None,
        *,
        remote_url=None,
        working_tree_root=None,
        settings_path=None,
        bridge_database_path=None,
        test_harness=False,
    ):
        tk.Tk.__init__(self)
        References.__init__(self)
        self.main_window = self
        self.show_checklist_percentages_var = tk.BooleanVar(self, value=False)
        self.check_pending_approval_time_var = tk.StringVar(
            self,
            value="08:00",
        )
        self.timezone_name_var = tk.StringVar(self, value="")
        self.repository = repository
        self.git_repository = repository
        self.test_harness = test_harness
        self._working_tree_root = (
            Path(working_tree_root)
            if working_tree_root is not None
            else fossa_app_data_path() / "metadata-repositories"
        )
        self._settings_file = (
            Path(settings_path)
            if settings_path is not None
            else fossa_app_data_path() / "connection.json"
        )
        self._bridge_database_path = bridge_database_path
        self._bridge = None
        self._bridge_processor = None
        self._bridge_timer = None
        self._approval_dialog_open = False
        self._shown_approval_requests = set()
        self._ssot_copy_commands = {}
        self._open_file_commands = {}
        self._blender_command_processes = {}
        self._create_file_commands = {}
        self._state = {}
        self.who = Who()
        self.load_selected_who()
        settings = self._read_connection_settings()
        if repository is not None:
            if remote_url is None:
                remote_url = repository._run_git(
                    "remote",
                    "get-url",
                    "origin",
                ).stdout.strip()
            settings["remote_url"] = str(remote_url)
            settings["artist_name"] = repository.author_name
            settings["artist_email"] = repository.author_email

        self.title("Fossa - MOTB Art Team")
        self.geometry("1450x650")
        self.minsize(1200, 550)
        self.blender_file_path_variable = tk.StringVar()
        self.network_base_path_variable = tk.StringVar(value="/Volumes/KidsExperience")
        if repository is not None:
            git_data_root = remote_url if self.test_harness else GITHUB_DATA_ROOT
        elif self.test_harness:
            git_data_root = remote_url or settings.get("remote_url", "")
        else:
            git_data_root = GITHUB_DATA_ROOT
        self.git_url_var = tk.StringVar(value=str(git_data_root))
        self.git_branch_var = tk.StringVar(value=str(settings.get("branch", "main")))
        self.git_artist_name_var = tk.StringVar(
            value=str(settings.get("artist_name", ""))
        )
        self.git_artist_email_var = tk.StringVar(
            value=str(settings.get("artist_email", ""))
        )
        self.git_status_var = tk.StringVar(
            value="Connected" if repository is not None else "Not connected"
        )
        self.git_status_message_var = tk.StringVar(
            value=(
                "Metadata repository is connected."
                if repository is not None
                else "Configure the Git metadata repository in Settings."
            )
        )
        self.command_status_var = tk.StringVar(value="")
        self.update_status_bar = self._update_status_bar

        build_git_interface(self)
        if repository is not None:
            self._start_bridge_processor()
            self.refresh_git_state()
        else:
            self._update_status_bar()
            if not self.test_harness and all(
                variable.get().strip()
                for variable in (
                    self.git_branch_var,
                    self.git_artist_name_var,
                    self.git_artist_email_var,
                )
            ):
                self.after_idle(self._connect)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self._schedule_refresh()

    def _close(self):
        _StopAllBlenderSessionMonitors()
        for timer in (
            getattr(self, "_refresh_timer", None),
            getattr(self, "_bridge_timer", None),
        ):
            if timer is None:
                continue
            try:
                self.after_cancel(timer)
            except tk.TclError:
                pass
        if self._bridge_processor is not None:
            self._bridge_processor.close()
        self.destroy()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fossa Git metadata GUI")
    parser.add_argument(
        "--test-harness",
        action="store_true",
        help="launch an isolated test GUI backed by a temporary local Git remote",
    )
    arguments = parser.parse_args(argv)
    if arguments.test_harness:
        from gui.test_harness import GitTestHarnessWorkspace

        workspace = GitTestHarnessWorkspace()
        try:
            application = FossaApp(
                workspace.repository,
                test_harness=True,
            )
            application.mainloop()
        finally:
            workspace.close()
        return
    application = FossaApp()
    application.mainloop()


def test_harness_main():
    return main(["--test-harness"])


if __name__ == "__main__":
    main()
