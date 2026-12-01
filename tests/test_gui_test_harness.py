from pathlib import Path
import subprocess
import sys
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from gui.fossa import FossaTestHarnessApp
from gui.objects.Project import Project, Status
from gui.test_harness import GitTestHarnessWorkspace


class GitTestHarnessGuiTests(unittest.TestCase):
    def _require_tk(self):
        try:
            probe = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk display is unavailable: {error}")
        probe.withdraw()
        probe.destroy()

    def test_workspace_uses_only_a_temporary_local_remote(self):
        # TODO: Add an opt-in GitHub HTTPS integration test using disposable CI credentials.
        workspace = GitTestHarnessWorkspace()
        try:
            remote_url = workspace.repository._run_git(
                "remote",
                "get-url",
                "origin",
            ).stdout.strip()
            self.assertEqual(Path(remote_url).resolve(), workspace.remote.resolve())
            self.assertIn(
                "demo-project",
                workspace.repository.read()["projects"],
            )
            self.assertFalse((workspace.root / "test-assets").exists())
        finally:
            workspace.close()

    def test_original_tabs_tables_statusbar_and_settings_are_restored(self):
        # TODO: Compare the live window against the original GUI on macOS.
        self._require_tk()
        workspace = GitTestHarnessWorkspace()
        application = FossaTestHarnessApp(
            workspace.repository,
            test_harness=True,
            bridge_database_path=workspace.root / "bridge.sqlite3",
        )
        application.withdraw()
        try:
            labels = [
                application.tabs_container.tab(tab, "text")
                for tab in application.tabs_container.tabs()
            ]
            self.assertEqual(labels, ["Main", "Projects", "All Files"])
            self.assertTrue(application.current_files_table.winfo_exists())
            self.assertTrue(application.recent_files_treeview.winfo_exists())
            self.assertTrue(application.locks_treeview.winfo_exists())
            self.assertTrue(application.statusbar.winfo_exists())
            self.assertTrue(application.settings_window.winfo_exists())
            self.assertEqual(
                application.project_listbox.get(0),
                "Demo Project",
            )
            self.assertEqual(
                str(application.git_settings_frame.winfo_toplevel()),
                str(application.settings_window),
            )
            self.assertEqual(
                application.git_url_var.get(),
                str(workspace.remote),
            )
        finally:
            application.destroy()
            workspace.close()

    def test_settings_connection_form_connects_to_local_test_remote(self):
        self._require_tk()
        workspace = GitTestHarnessWorkspace()
        application = FossaTestHarnessApp(
            remote_url=str(workspace.remote),
            working_tree_root=workspace.root / "gui-clones",
            settings_path=workspace.root / "connection.json",
            bridge_database_path=workspace.root / "bridge.sqlite3",
        )
        application.withdraw()
        try:
            application.git_artist_name_var.set("Local Test Artist")
            application.git_artist_email_var.set("local-test@example.invalid")
            application._connect()

            self.assertIsNotNone(application.git_repository)
            self.assertIn(
                "demo-project",
                application.git_repository.read()["projects"],
            )
            self.assertEqual(
                application.tabs_container.tab(
                    application.tabs_container.tabs()[1],
                    "text",
                ),
                "Projects",
            )
            settings = (workspace.root / "connection.json").read_text(
                encoding="utf-8"
            )
            self.assertNotIn("password", settings.lower())
            self.assertNotIn("token", settings.lower())
        finally:
            application.destroy()
            workspace.close()

    def test_original_tool_popups_are_available_with_git_metadata(self):
        self._require_tk()
        workspace = GitTestHarnessWorkspace()
        application = FossaTestHarnessApp(
            workspace.repository,
            test_harness=True,
            bridge_database_path=workspace.root / "bridge.sqlite3",
        )
        application.withdraw()
        popups = []
        try:
            menubar = application.nametowidget(application["menu"])
            labels = [
                menubar.entrycget(index, "label")
                for index in range(menubar.index("end") + 1)
            ]
            self.assertEqual(labels, ["Appearance", "Settings", "Tools"])
            tools = application.nametowidget(menubar.entrycget(2, "menu"))
            tool_labels = [
                tools.entrycget(index, "label")
                for index in range(tools.index("end") + 1)
            ]
            self.assertIn("Fix Stranded Checkouts", tool_labels)
            self.assertIn("Show Approval Log", tool_labels)
            self.assertIn("Open Records", tool_labels)
            self.assertIn("Diagnose Git Metadata Storage", tool_labels)

            popups.append(application._show_checkouts())
            popups.append(application._show_approval_log())
            popups.append(application._show_git_log("Fossa Records"))
            popups.append(application._show_storage_diagnostic())
        finally:
            for popup in popups:
                if popup.winfo_exists():
                    popup.destroy()
            application.destroy()
            workspace.close()

    def test_failed_blender_launch_releases_git_checkout(self):
        self._require_tk()
        workspace = GitTestHarnessWorkspace()
        application = FossaTestHarnessApp(
            workspace.repository,
            test_harness=True,
            bridge_database_path=workspace.root / "bridge.sqlite3",
        )
        application.withdraw()
        filepath = workspace.root / "shared" / "asset.blend"
        filepath.parent.mkdir()
        filepath.write_bytes(b"test asset")
        try:
            application.selected_who = "Local Test Artist"
            application.blender_file_path_variable.set("Blender")
            with patch(
                "gui.fossa.subprocess.Popen",
                side_effect=OSError("Blender launch failed"),
            ), patch("gui.fossa.messagebox.showerror") as showerror:
                application._checkout_and_launch(str(filepath))

            self.assertFalse(
                any(
                    artist_state.get("current_file") == str(filepath)
                    for artist_state in application.git_repository.read()[
                        "artists"
                    ].values()
                    if isinstance(artist_state, dict)
                ),
            )
            self.assertIn("Blender launch failed", showerror.call_args.args[1])
        finally:
            application.destroy()
            workspace.close()

    def test_command_bar_creates_file_through_blender_without_git(self):
        self._require_tk()
        workspace = GitTestHarnessWorkspace()
        project_directory = workspace.root / "project"
        project_directory.mkdir()
        application = FossaTestHarnessApp(
            settings_path=workspace.root / "connection.json",
            bridge_database_path=workspace.root / "bridge.sqlite3",
        )
        application.withdraw()
        project = Project(
            "Local Project",
            Status.ACTIVE,
            str(project_directory),
            characters=["Nala"],
            project_code="LOCAL",
        )
        target = project_directory / "LOCAL_CharModel_Nala_wip_01.blend"
        try:
            application.projects = [project]
            application.command_project_var.set(project.name)
            application.command_action_var.set("Work on a character model")
            application.command_character_var.set("Nala")
            application.blender_ready = True
            executable = "/Applications/Blender.app"
            application.blender_file_path_variable.set(executable)

            with patch(
                "gui.fossa.sys",
                SimpleNamespace(platform="darwin"),
            ), patch("gui.fossa.subprocess.Popen") as popen, patch(
                "gui.fossa.messagebox.showerror"
            ) as showerror:
                application._execute_command()

            self.assertIsNone(application.repository)
            showerror.assert_not_called()
            command = popen.call_args.args[0]
            self.assertEqual(
                command[:5],
                ["open", "-a", executable, "--args", "--"],
            )
            command_id = command[command.index("--fossa-command-id") + 1]
            queued = application._bridge.get_blender_command(command_id)
            self.assertEqual(queued["action"], "create_file")
            self.assertEqual(queued["status"], "queued")
            self.assertEqual(queued["payload"]["filepath"], str(target))
            self.assertIn("Both object and data blocks are properly named", queued["payload"]["checklist"])
            self.assertFalse(target.exists())
            self.assertIn(target.name, application.command_status_var.get())
        finally:
            application.destroy()
            workspace.close()

    def test_invalid_cli_option_is_rejected(self):
        result = subprocess.run(
            [sys.executable, "-m", "gui.fossa", "--invalid-option"],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("unrecognized arguments", result.stderr)


if __name__ == "__main__":
    unittest.main()
