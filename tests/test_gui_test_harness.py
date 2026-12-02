import json
from datetime import datetime
from pathlib import Path
import subprocess
import sys
import tempfile
import tkinter as tk
from tkinter import ttk
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from db.project_structure import ProjectStructure
from gui.fossa import FossaApp
from gui.methods.CreatorsProjectDetails import CreatorsProjectDetails
from gui.methods.CreatorsProjects import CreatorsProjects
from gui.methods.CreatorsSettings import CreatorsSettings
from gui.methods.Filters import Filters
from gui.methods.GitFiles import GitFileMethods
from gui.methods.GitState import GitStateMethods
from gui.methods.Populators import Populators
from gui.methods.ProjectStructureEditor import ProjectStructureEditor
from db.git_metadata_prototype import GitMetadataError
from gui.objects.BlenderFile import SSOT_CHECKLISTS, infer_file_metadata
from gui.objects.Project import Project, Status
from gui.test_harness import GitTestHarnessWorkspace


class GitTestHarnessGuiTests(unittest.TestCase):
    def test_action_checklists_match_the_approved_mapping(self):
        model_items = (
            "Both object and data blocks are properly named",
            "Faces the -Y direction",
            "Has correct pivot placement",
            "Transforms are applied",
            "Geometry is manifold",
            "Has proper edge flow",
            "Mostly quads",
            "Topology is even",
            "No n-gons",
            "Has few poles",
            "No 6+ poles",
            "Has appropriate normal directions",
            "Has appropriate poly count",
            "Is UV-unwrapped",
            "Only one UV map",
            "No overlapping UVs per material",
            "Minimal UV stretch",
            "Model has at most two materials",
        )
        expected = {
            "Work on a character model": model_items,
            "Work on a character rig": (
                "Rig is properly named through ARP",
                "All parts of character are rigged",
                "Rest pose is T-Pose",
                "All Eye shape keys are present",
                "All Eyebrow shape keys are present",
                "All Nose & Mouth shape keys are present",
                "All Expression shape keys are present",
                "All deformations are believable",
                "Eyes and jawbone move correctly with bones",
                "All rig tests have passed",
            ),
            "Work on a prop": model_items,
            "Graybox": (
                "Layout matches animatic",
                "Cameras match animatic",
            ),
            "Animate characters with graybox": (
                "Characters move believably in space",
                "Characters follow the animatic",
                "No hairs or clothes clipping",
                "No rigs have been scaled in any way",
                "All rig motion is done on the rig using c_traj",
                "Animation layers are baked to one layer",
                "Goo Physics are baked",
            ),
            "Work on a set": (
                "Set looks good",
                "Set includes extras as needed",
                "Set extras are animated",
                "Set extras are parented to empties",
                "Set is combined into minimal materials",
                "Set has one UV map per object",
                "Set has no overlapping UV islands per material",
            ),
            "Test character materials on set": (
                "Materials look good with the set",
                "Materials make sense with the lighting",
            ),
            "Composite a shot": (
                "Composite matches the visual style",
            ),
        }

        self.assertEqual(tuple(Populators.ACTIONS), tuple(expected))
        self.assertEqual(tuple(SSOT_CHECKLISTS), tuple(expected))
        for action, expected_items in expected.items():
            with self.subTest(action=action):
                self.assertEqual(tuple(SSOT_CHECKLISTS[action]), expected_items)
                self.assertTrue(
                    all(value is False for value in SSOT_CHECKLISTS[action].values())
                )

    def test_recognized_action_filenames_infer_checklists(self):
        samples = (
            ("AB_CharModel_Hero_wip_01.blend", "Work on a character model"),
            ("AB_CharRig_Hero_wip_01.blend", "Work on a character rig"),
            (
                "AB_Prop_01_Kitchen_Hammer_wip_01.blend",
                "Work on a prop",
            ),
            ("AB_Graybox_01_01_wip_01.blend", "Graybox"),
            (
                "AB_AnimGraybox_01_01_wip_01.blend",
                "Animate characters with graybox",
            ),
            ("AB_Set_01_Kitchen_wip_01.blend", "Work on a set"),
            (
                "AB_CharMaterials_01_Kitchen_wip_01.blend",
                "Test character materials on set",
            ),
            ("AB_Composite_01_01_wip_01.blend", "Composite a shot"),
        )
        for filename, action in samples:
            with self.subTest(filename=filename):
                metadata = infer_file_metadata(filename)
                self.assertEqual(metadata["action"], action)
                self.assertEqual(
                    metadata["checklist"],
                    SSOT_CHECKLISTS[action],
                )

    def test_all_files_infers_unregistered_prop_details_and_checklist(self):
        filepath = (
            "/Volumes/KidsExperience/Noah/Scene 01/"
            "NOAH_Prop_01_NoahsHouse_NoahBeltHammer_wip_01.blend"
        )
        state = {
            "artists": {
                "Joseph Hansen": {
                    "current_file": filepath,
                },
            },
            "files": {},
            "projects": {
                "noah": {
                    "name": "Noah",
                    "directory_path": "/Volumes/KidsExperience/Noah",
                },
            },
        }

        _current, all_files, _recent = Populators.git_file_rows(state)

        self.assertEqual(
            all_files[0]["values"],
            (
                "01 / NoahsHouse / NoahBeltHammer",
                "Noah",
                "01",
                "Prop",
                "WIP",
                "0/18",
                "",
            ),
        )
        self.assertEqual(
            all_files[0]["metadata"]["checklist"],
            SSOT_CHECKLISTS["Work on a prop"],
        )

    def test_saved_production_connection_settings_reconnect_on_startup(self):
        self._require_tk()
        workspace = GitTestHarnessWorkspace()
        settings_path = workspace.root / "connection.json"
        settings_path.write_text(
            json.dumps(
                {
                    "branch": "fossa-gui-test",
                    "artist_name": "Local Test Artist",
                    "artist_email": "local-test@example.invalid",
                }
            ),
            encoding="utf-8",
        )
        try:
            with patch.object(FossaApp, "_connect", autospec=True) as connect:
                application = FossaApp(
                    settings_path=settings_path,
                    bridge_database_path=workspace.root / "bridge.sqlite3",
                )
                application.withdraw()
                try:
                    application.update_idletasks()
                    connect.assert_called_once_with(application)
                finally:
                    application.destroy()
        finally:
            workspace.close()

    def test_test_harness_skips_saved_production_reconnect(self):
        self._require_tk()
        workspace = GitTestHarnessWorkspace()
        settings_path = workspace.root / "connection.json"
        settings_path.write_text(
            json.dumps(
                {
                    "branch": "fossa-gui-test",
                    "artist_name": "Local Test Artist",
                    "artist_email": "local-test@example.invalid",
                }
            ),
            encoding="utf-8",
        )
        try:
            with patch.object(FossaApp, "_connect", autospec=True) as connect:
                application = FossaApp(
                    settings_path=settings_path,
                    bridge_database_path=workspace.root / "bridge.sqlite3",
                    test_harness=True,
                )
                application.withdraw()
                try:
                    application.update_idletasks()
                    connect.assert_not_called()
                finally:
                    application.destroy()
        finally:
            workspace.close()

    def test_git_status_bar_shows_github_network_and_blender(self):
        self._require_tk()
        workspace = GitTestHarnessWorkspace()
        application = FossaApp(
            workspace.repository,
            test_harness=True,
            bridge_database_path=workspace.root / "bridge.sqlite3",
        )
        application.withdraw()
        try:
            application.network_base_path_variable.set(str(workspace.root))
            application.blender_file_path_variable.set(sys.executable)
            application._update_status_bar()

            self.assertEqual(
                application.status_bar_github_connection.cget("text"),
                "GitHub Status: Connected",
            )
            self.assertEqual(
                application.status_bar_network_drive_connection.cget("text"),
                "Network Drive Status: Ready",
            )
            self.assertEqual(
                application.status_bar_blender_connection.cget("text"),
                "Blender Executable Status: Ready",
            )
        finally:
            application.destroy()
            workspace.close()

    def test_production_git_settings_leave_root_readonly_and_connect_button_works(self):
        self._require_tk()
        root = tk.Tk()
        root.withdraw()
        connect_calls = []
        ref = SimpleNamespace(
            settings_tab=ttk.Frame(root),
            git_url_var=tk.StringVar(root, value="https://example.invalid/data"),
            git_branch_var=tk.StringVar(root, value="main"),
            git_artist_name_var=tk.StringVar(root),
            git_artist_email_var=tk.StringVar(root),
            git_status_message_var=tk.StringVar(root),
            test_harness=False,
            _connect=lambda: connect_calls.append(True),
        )
        try:
            CreatorsSettings.create_git_metadata_frame(ref)

            self.assertTrue(
                ref.git_settings_entries["GitHub metadata root"].instate(
                    ["readonly"]
                )
            )
            for label in ("Branch", "Artist / commit name", "Commit email"):
                self.assertTrue(
                    ref.git_settings_entries[label].instate(
                        ["!readonly", "!disabled"]
                    )
                )
            ref.git_connect_button.invoke()
            self.assertEqual(connect_calls, [True])
        finally:
            root.destroy()

    def test_connect_reports_missing_production_identity_fields(self):
        status_messages = []
        ref = SimpleNamespace(
            test_harness=False,
            git_url_var=SimpleNamespace(get=lambda: ""),
            git_branch_var=SimpleNamespace(get=lambda: "main"),
            git_artist_name_var=SimpleNamespace(get=lambda: ""),
            git_artist_email_var=SimpleNamespace(get=lambda: ""),
            git_status_var=SimpleNamespace(set=status_messages.append),
            git_status_message_var=SimpleNamespace(set=status_messages.append),
            main_window=object(),
        )
        with patch("gui.methods.GitConnection.messagebox.showerror") as showerror:
            FossaApp._connect(ref)

        self.assertEqual(status_messages[0], "Connection failure")
        self.assertIn("artist / commit name", status_messages[1])
        self.assertEqual(
            showerror.call_args.args[0],
            "GitHub connection details required",
        )

    def test_new_project_creates_name_derived_directory_and_records_metadata(self):
        workspace = GitTestHarnessWorkspace()
        parent = workspace.root / "projects"
        parent.mkdir()
        project_directory = parent / "New Project"
        destroyed = []
        refreshed = []
        ref = SimpleNamespace(
            selected_who="Local Test Artist",
            git_repository=workspace.repository,
            network_base_path_variable=SimpleNamespace(
                get=lambda: str(parent),
            ),
            refresh_git_state=lambda: refreshed.append(True),
        )
        dialog = SimpleNamespace(destroy=lambda: destroyed.append(True))
        try:
            with patch(
                "gui.methods.CreatorsProjects.messagebox.showerror"
            ) as showerror:
                CreatorsProjects.save_new_project(
                    ref,
                    dialog,
                    "New Project",
                    "NEW",
                    Status.NOT_STARTED.value,
                )

            self.assertTrue(project_directory.is_dir())
            self.assertEqual(destroyed, [True])
            self.assertEqual(refreshed, [True])
            showerror.assert_not_called()
            project_record = next(
                record
                for record in workspace.repository.read()["projects"].values()
                if record["name"] == "New Project"
            )
            self.assertEqual(
                project_record["directory_path"],
                str(project_directory.resolve()),
            )
        finally:
            workspace.close()

    def test_project_creation_failure_removes_new_empty_directory(self):
        workspace = GitTestHarnessWorkspace()
        parent = workspace.root / "projects"
        parent.mkdir()
        project_directory = parent / "Failed Project"
        ref = SimpleNamespace(
            selected_who="Local Test Artist",
            git_repository=workspace.repository,
            network_base_path_variable=SimpleNamespace(
                get=lambda: str(parent),
            ),
        )
        dialog = SimpleNamespace()
        try:
            with patch.object(
                workspace.repository,
                "transact_create_project",
                side_effect=RuntimeError("metadata push failed"),
            ), patch(
                "gui.methods.CreatorsProjects.messagebox.showerror"
            ) as showerror:
                CreatorsProjects.save_new_project(
                    ref,
                    dialog,
                    "Failed Project",
                    "FAIL",
                    Status.NOT_STARTED.value,
                )

            self.assertFalse(project_directory.exists())
            self.assertIn("metadata push failed", showerror.call_args.args[1])
        finally:
            workspace.close()

    def test_project_creation_requires_existing_network_root(self):
        workspace = GitTestHarnessWorkspace()
        missing_parent = workspace.root / "missing-parent"
        project_directory = missing_parent / "New Project"
        ref = SimpleNamespace(
            selected_who="Local Test Artist",
            git_repository=workspace.repository,
            network_base_path_variable=SimpleNamespace(
                get=lambda: str(missing_parent),
            ),
        )
        try:
            with patch(
                "gui.methods.CreatorsProjects.messagebox.showerror"
            ) as showerror:
                CreatorsProjects.save_new_project(
                    ref,
                    SimpleNamespace(),
                    "New Project",
                    "NEW",
                    Status.NOT_STARTED.value,
                )

            self.assertFalse(missing_parent.exists())
            self.assertIn(
                "Configured Network Folder does not exist",
                showerror.call_args.args[1],
            )
        finally:
            workspace.close()

    def test_project_name_cannot_escape_network_folder(self):
        workspace = GitTestHarnessWorkspace()
        network_root = workspace.root / "projects"
        network_root.mkdir()
        escaped_directory = workspace.root / "escaped"
        ref = SimpleNamespace(
            selected_who="Local Test Artist",
            git_repository=workspace.repository,
            network_base_path_variable=SimpleNamespace(
                get=lambda: str(network_root),
            ),
        )
        try:
            with patch(
                "gui.methods.CreatorsProjects.messagebox.showerror"
            ) as showerror:
                CreatorsProjects.save_new_project(
                    ref,
                    SimpleNamespace(),
                    "../escaped",
                    "ESC",
                    Status.NOT_STARTED.value,
                )

            self.assertFalse(escaped_directory.exists())
            self.assertIn(
                "valid folder name",
                showerror.call_args.args[1],
            )
        finally:
            workspace.close()

    def test_file_rows_show_action_checklist_ratio_and_recent_date(self):
        filepath = "/share/Hero.blend"
        state = {
            "artists": {
                "artist-1": {
                    "recent_files": [filepath],
                    "recent_file_opened_at": {
                        filepath: "2026-02-10T12:34:56+00:00",
                    },
                }
            },
            "files": {
                filepath: {
                    "action": "Work on a character model",
                    "unlock_requested": True,
                    "unlock_approval_names": ["artist-1"],
                    "checklist": {
                        "Geometry is ready": True,
                        "UVs are ready": False,
                    }
                }
            },
            "projects": {},
        }

        _current, all_files, recent_files = Populators.git_file_rows(state)

        self.assertEqual(all_files[0]["values"][3], "Char Model")
        self.assertEqual(all_files[0]["values"][5], "1/2")
        _current, percentage_rows, _recent = Populators.git_file_rows(
            state,
            show_checklist_percentages=True,
        )
        self.assertEqual(percentage_rows[0]["values"][5], "50%")
        self.assertEqual(all_files[0]["values"][6], "1/2")
        self.assertTrue(recent_files[0]["values"][2])

    def test_file_rows_color_complete_wip_and_ssot_and_show_percentage(self):
        complete_wip = "/share/complete.blend"
        ssot_file = "/share/approved.blend"
        state = {
            "artists": {},
            "projects": {},
            "files": {
                complete_wip: {
                    "action": "Work on a prop",
                    "status": "wip",
                    "checklist": {"Ready": True},
                },
                ssot_file: {
                    "action": "Work on a prop",
                    "status": "ssot",
                    "checklist": {"Ready": True},
                },
            },
        }

        _current, rows, _recent = Populators.git_file_rows(state)
        rows_by_path = {row["filepath"]: row for row in rows}

        self.assertEqual(rows_by_path[complete_wip]["values"][5], "1/1")
        self.assertEqual(rows_by_path[complete_wip]["tags"], ("checklist_complete",))
        self.assertEqual(rows_by_path[ssot_file]["values"][5], "1/1")
        self.assertEqual(rows_by_path[ssot_file]["tags"], ("ssot",))
        _current, percentage_rows, _recent = Populators.git_file_rows(
            state,
            show_checklist_percentages=True,
        )
        percentage_rows_by_path = {
            row["filepath"]: row for row in percentage_rows
        }
        self.assertEqual(percentage_rows_by_path[complete_wip]["values"][5], "100%")

    def test_checklist_tooltip_lists_only_unchecked_items(self):
        self.assertEqual(
            Filters.checklist_tooltip_text(
                {
                    "checklist": {
                        "Model is named": True,
                        "Transforms are applied": False,
                        "Geometry is manifold": None,
                    },
                }
            ),
            (
                "Outstanding checklist items:\n"
                "- Transforms are applied\n"
                "- Geometry is manifold"
            ),
        )
        self.assertIsNone(
            Filters.checklist_tooltip_text(
                {"checklist": {"Model is named": True}}
            )
        )

    def test_stale_checkout_reminder_uses_checkout_open_time(self):
        now = datetime.fromisoformat("2026-12-02T18:00:00+00:00")
        filepath = "/share/asset.blend"
        state = {
            "artists": {
                "artist-1": {
                    "current_file": filepath,
                    "recent_file_opened_at": {
                        filepath: "2026-12-02T05:59:59+00:00",
                    },
                },
                "artist-2": {
                    "current_file": "/share/other.blend",
                    "recent_file_opened_at": {
                        "/share/other.blend": "2026-12-02T00:00:00+00:00",
                    },
                },
            },
        }

        self.assertEqual(
            GitStateMethods.stale_checkout_items(state, "artist-1", now),
            [("artist-1", filepath, "2026-12-02T05:59:59+00:00")],
        )
        self.assertEqual(
            GitStateMethods.stale_checkout_items(state, "artist-2", now),
            [("artist-2", "/share/other.blend", "2026-12-02T00:00:00+00:00")],
        )
        self.assertEqual(GitStateMethods.stale_checkout_items(state, "unknown", now), [])
        state["artists"]["artist-1"]["recent_file_opened_at"][filepath] = (
            "2026-12-02T06:00:00+00:00"
        )
        self.assertEqual(
            GitStateMethods.stale_checkout_items(state, "artist-1", now),
            [],
        )

    def test_all_files_type_filter_combines_with_search(self):
        class TreeviewStub:
            def __init__(self):
                self.rows = {
                    "prop": ("Noah", "", "", "Prop", "WIP", "0/18", ""),
                    "model": ("Noah", "", "", "Char Model", "WIP", "0/18", ""),
                }
                self.attached = ["prop", "model"]

            def get_children(self, _parent):
                return tuple(self.attached)

            def item(self, item, _option):
                return self.rows[item]

            def move(self, item, _parent, _index):
                if item in self.attached:
                    self.attached.remove(item)
                self.attached.append(item)

            def detach(self, item):
                self.attached.remove(item)

            def reattach(self, item, _parent, _index):
                self.attached.append(item)

        ref = SimpleNamespace(
            locks_treeview=TreeviewStub(),
            all_files_filter_var=SimpleNamespace(get=lambda: "noah"),
            all_files_type_filter_var=SimpleNamespace(get=lambda: "Prop"),
            all_files_detached_item_ids=set(),
            all_files_item_ids=["prop", "model"],
        )

        Filters.filter_all_files_treeview(ref)

        self.assertEqual(ref.locks_treeview.get_children(""), ("prop",))
        self.assertEqual(ref.all_files_detached_item_ids, {"model"})

    def test_scheduled_pending_approvals_open_when_due(self):
        due = [False]
        ref = SimpleNamespace(
            selected_who="artist-1",
            pending_approval_is_due=lambda: due[0],
            _show_pending_approvals=lambda: None,
        )
        with patch.object(ref, "_show_pending_approvals") as show:
            GitStateMethods._check_scheduled_pending_approvals(ref)
            show.assert_not_called()

            due[0] = True
            GitStateMethods._check_scheduled_pending_approvals(ref)
            show.assert_called_once_with()

    def test_latest_version_filter_composes_with_search_and_type_filters(self):
        class Value:
            def __init__(self, value):
                self.value = value

            def get(self):
                return self.value

            def set(self, value):
                self.value = value

        class TreeviewStub:
            def __init__(self, rows):
                self.rows = rows
                self.attached = list(rows)

            def get_children(self, _parent):
                return tuple(self.attached)

            def item(self, item, _option):
                return self.rows[item]

            def move(self, item, _parent, _index):
                if item in self.attached:
                    self.attached.remove(item)
                self.attached.append(item)

            def detach(self, item):
                self.attached.remove(item)

            def reattach(self, item, _parent, _index):
                self.attached.append(item)

        paths = {
            "asset_2": "/Noah/asset_2.blend",
            "asset_10": "/Noah/asset_10.blend",
            "asset_plain": "/Noah/asset.blend",
            "scene_1": "/Noah/scene_1.blend",
            "scene_3": "/Noah/scene_3.blend",
            "notes": "/Noah/notes.blend",
        }
        rows = {
            item: (
                "Noah",
                "",
                "",
                "Prop" if item.startswith("asset") or item == "notes" else "Char Model",
                "WIP",
                "0/18",
                "",
            )
            for item in paths
        }
        query = Value("")
        selected_type = Value("All types")
        latest_only = Value(True)
        ref = SimpleNamespace(
            locks_treeview=TreeviewStub(rows),
            all_files_filter_var=query,
            all_files_type_filter_var=selected_type,
            all_files_latest_only_var=latest_only,
            all_files_detached_item_ids=set(),
            all_files_item_ids=list(paths),
            all_files_paths=paths,
        )

        Filters.filter_all_files_treeview(ref)

        self.assertEqual(
            set(ref.locks_treeview.get_children("")),
            {"asset_10", "asset_plain", "scene_3", "notes"},
        )
        self.assertEqual(
            ref.all_files_detached_item_ids,
            {"asset_2", "scene_1"},
        )

        query.set("noah")
        selected_type.set("Prop")
        Filters.filter_all_files_treeview(ref)
        self.assertEqual(
            set(ref.locks_treeview.get_children("")),
            {"asset_10", "asset_plain", "notes"},
        )

        latest_only.set(False)
        query.set("")
        selected_type.set("All types")
        Filters.filter_all_files_treeview(ref)
        self.assertEqual(set(ref.locks_treeview.get_children("")), set(paths))

    def test_missing_incremental_scan_finds_unregistered_versions_without_moving_checkout(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            asset_directory = root / "Noah" / "Scene 01"
            asset_directory.mkdir(parents=True)
            source = asset_directory / "NOAH_CharModel_Dog_wip_01.blend"
            second = asset_directory / "NOAH_CharModel_Dog_wip_02.blend"
            third = asset_directory / "NOAH_CharModel_Dog_wip_03.blend"
            for path in (source, second, third):
                path.write_bytes(b"Blender file")
            state = {
                "files": {
                    str(source): {
                        "project_name": "Noah",
                        "action": "Work on a character model",
                        "status": "wip",
                        "checklist": {"Ready": False},
                        "notes": "Review this model",
                    },
                },
                "artists": {
                    "artist-1": {
                        "current_file": str(source),
                        "recent_files": [str(source)],
                    },
                },
            }

            missing = GitFileMethods.discover_missing_incrementals(state, str(root))

            self.assertEqual(
                [entry["filepath"] for entry in missing],
                [str(second), str(third)],
            )
            self.assertEqual(
                missing[0]["metadata"]["increment"],
                {"from": str(source), "to": str(second)},
            )
            self.assertEqual(
                missing[1]["metadata"]["increment"],
                {"from": str(second), "to": str(third)},
            )
            self.assertEqual(missing[1]["metadata"]["notes"], "Review this model")
            self.assertEqual(state["artists"]["artist-1"]["current_file"], str(source))

    def test_pending_approvals_lists_actionable_project_and_ssot_requests(self):
        state = {
            "projects": {
                "project-1": {
                    "name": "Project One",
                    "pending_change": {
                        "request_id": "project-request",
                        "requester": "artist-1",
                        "status": "pending",
                        "approvals": [],
                        "rejections": [],
                        "base_structure": {},
                        "proposed_structure": {},
                    },
                },
                "project-2": {
                    "pending_change": {
                        "request_id": "already-reviewed",
                        "requester": "artist-1",
                        "status": "pending",
                        "approvals": ["artist-2"],
                        "rejections": [],
                    },
                },
                "project-3": {
                    "pending_change": {
                        "request_id": "own-request",
                        "requester": "artist-2",
                        "status": "pending",
                        "approvals": [],
                        "rejections": [],
                    },
                },
            },
            "files": {
                "/share/asset.blend": {
                    "unlock_requested": True,
                    "unlock_requested_by": "artist-1",
                    "unlock_approval_names": [],
                    "unlock_rejection_names": [],
                },
                "/share/own-ssot.blend": {
                    "unlock_requested": True,
                    "unlock_requested_by": "artist-2",
                    "unlock_approval_names": [],
                    "unlock_rejection_names": [],
                },
            },
        }

        items = FossaApp.pending_approval_items(state, "artist-2")

        self.assertEqual(
            [(item["type"], item.get("request_id", item.get("filepath"))) for item in items],
            [
                ("project", "project-request"),
                ("ssot", "/share/asset.blend"),
            ],
        )

    def test_pending_approval_decision_refreshes_without_reopening_prompt(self):
        decisions = []
        refreshes = []
        status_messages = []
        application = SimpleNamespace(
            repository=SimpleNamespace(
                transact_rejection=lambda *args: decisions.append(args),
            ),
            selected_who="artist-2",
            refresh_git_state=lambda **kwargs: refreshes.append(kwargs),
        )
        item = {
            "type": "project",
            "project_id": "project-1",
        }
        status = SimpleNamespace(
            configure=lambda **kwargs: status_messages.append(kwargs["text"]),
        )
        refreshed_cards = []

        FossaApp._decide_pending_approval(
            application,
            item,
            False,
            object(),
            status,
            lambda: refreshed_cards.append(True),
        )

        self.assertEqual(decisions[0][1:], ("project-1", "artist-2"))
        self.assertEqual(refreshes, [{"show_errors": False, "check_approvals": False}])
        self.assertEqual(len(refreshed_cards), 1)
        self.assertIn("Decision recorded", status_messages[0])

    def test_ssot_request_button_enables_for_complete_checked_in_file(self):
        button_states = []
        application = SimpleNamespace(
            locks_treeview=SimpleNamespace(selection=lambda: ("file-1",)),
            all_files_paths={"file-1": "/share/Hero_wip_01.blend"},
            all_files_metadata={
                "file-1": {
                    "checked_out_by": "",
                    "status": "WIP",
                    "checklist": {"Geometry is ready": True},
                }
            },
            _state={"artists": {}},
            selected_who="artist-1",
            blender_file_path_variable=SimpleNamespace(get=lambda: ""),
            open_file_button=SimpleNamespace(configure=lambda **_kwargs: None),
            view_ssot_checklist_button=SimpleNamespace(
                configure=lambda **_kwargs: None
            ),
            request_unlock_ssot_button=SimpleNamespace(
                configure=lambda **kwargs: button_states.append(kwargs)
            ),
            repository=object(),
        )

        FossaApp._update_file_buttons(application)

        self.assertEqual(button_states[-1]["state"], "normal")

    def test_project_approval_dialog_forwards_close_callback(self):
        on_close = lambda: None
        with patch(
            "methods.CreatorsProjectApprovals.CreatorsProjectApprovals."
            "show_project_change_approval_dialog"
        ) as show_dialog:
            CreatorsProjects.show_project_change_approval_dialog(
                object(),
                {},
                lambda _approved: True,
                on_close=on_close,
            )

        self.assertIs(show_dialog.call_args.kwargs["on_close"], on_close)

    def test_invalid_project_status_is_not_replaced_with_default(self):
        record = {
            "name": "Project",
            "directory_path": "/share/project",
            "structure": {
                "scenes": [],
                "characters": [],
                "props": [],
                "status": "Unknown",
                "project_code": "AB",
            },
        }

        with self.assertRaisesRegex(ValueError, "Unknown project status"):
            Populators.project_from_git_record("project-1", record)

    def test_project_shared_file_paths_validate_allowed_extensions_and_network_root(self):
        structure = ProjectStructure.Normalize(
            {
                "scenes": [],
                "characters": [],
                "props": [],
                "status": "Not Started",
                "script_path": "/share/script.pdf",
                "storyboard_path": "/share/board.fadein",
            }
        )
        self.assertEqual(structure["script_path"], "/share/script.pdf")
        self.assertEqual(structure["storyboard_path"], "/share/board.fadein")
        with self.assertRaisesRegex(ValueError, "one of"):
            ProjectStructure.Normalize(
                {
                    "scenes": [],
                    "characters": [],
                    "props": [],
                    "status": "Not Started",
                    "script_path": "/share/script.txt",
                }
            )

        with tempfile.TemporaryDirectory() as temporary_directory:
            network_root = Path(temporary_directory) / "share"
            network_root.mkdir()
            allowed_paths = []
            for extension in (".pdf", ".ai", ".fadein"):
                path = network_root / f"project-file{extension}"
                path.write_bytes(b"project file")
                allowed_paths.append(path)
                self.assertEqual(
                    ProjectStructureEditor.validate_shared_file_path(
                        str(path),
                        str(network_root),
                        "Project file",
                    ),
                    path.resolve(),
                )

            outside_path = Path(temporary_directory) / "outside.pdf"
            outside_path.write_bytes(b"outside")
            with self.assertRaisesRegex(ValueError, "under the configured"):
                ProjectStructureEditor.validate_shared_file_path(
                    str(outside_path),
                    str(network_root),
                    "Script",
                )

            with self.assertRaisesRegex(ValueError, "one of"):
                ProjectStructureEditor.validate_shared_file_path(
                    str(network_root / "unsupported.txt"),
                    str(network_root),
                    "Storyboard",
                )

    def test_project_view_opens_shared_script_with_default_application(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            network_root = Path(temporary_directory)
            script_path = network_root / "script.pdf"
            script_path.write_bytes(b"script")
            project = Project(
                "Project",
                Status.ACTIVE,
                str(network_root),
                script_path=str(script_path),
            )
            ref = SimpleNamespace(
                selected_project=project,
                network_base_path_variable=SimpleNamespace(
                    get=lambda: str(network_root)
                ),
                projects_tab=object(),
            )

            with patch(
                "gui.methods.CreatorsProjectDetails.sys.platform",
                "darwin",
            ), patch(
                "gui.methods.CreatorsProjectDetails.subprocess.Popen"
            ) as popen:
                CreatorsProjectDetails.open_project_file(ref, "script_path")

        popen.assert_called_once_with(["open", str(script_path.resolve())])

    def test_ssot_blender_result_commits_metadata_only_after_success(self):
        promotion = {
            "promotion_id": "promotion-1",
            "source_filepath": "/share/asset_wip.blend",
            "target_filepath": "/share/asset_ssot.blend",
        }
        bridge = SimpleNamespace(
            get_blender_command=lambda _command_id: {
                "status": "completed",
                "response": {
                    "result": {
                        **promotion,
                    }
                },
            }
        )
        repository = SimpleNamespace(
            transact_complete_ssot_copy=lambda *args: completed.append(args),
        )
        completed = []
        application = SimpleNamespace(
            _ssot_copy_commands={"command-1": promotion},
            _open_file_commands={},
            _ensure_local_bridge=lambda: bridge,
            repository=repository,
            _update_command_status=lambda _message: None,
            refresh_git_state=lambda **_kwargs: None,
            main_window=object(),
        )

        FossaApp._poll_blender_command(
            application,
            "command-1",
            0,
        )

        self.assertEqual(
            completed,
            [
                (
                    "ssot-copy-complete-promotion-1",
                    promotion["source_filepath"],
                    promotion["target_filepath"],
                    promotion["promotion_id"],
                )
            ],
        )
        self.assertEqual(application._ssot_copy_commands, {})

    def test_failed_blender_open_releases_only_its_checkout(self):
        released = []
        request = {
            "artist": "artist-1",
            "filepath": "/share/missing.blend",
        }
        bridge = SimpleNamespace(
            get_blender_command=lambda _command_id: {
                "status": "failed",
                "response": {"error": "Blender file does not exist"},
            }
        )
        repository = SimpleNamespace(
            transact_release_checkout=lambda *args: released.append(args),
        )
        application = SimpleNamespace(
            _ssot_copy_commands={},
            _open_file_commands={"open-1": request},
            _ensure_local_bridge=lambda: bridge,
            repository=repository,
            _update_command_status=lambda _message: None,
            refresh_git_state=lambda **_kwargs: None,
            main_window=object(),
        )
        with patch("gui.methods.GitCommands.messagebox.showerror") as showerror:
            FossaApp._poll_blender_command(
                application,
                "open-1",
                0,
            )

        self.assertEqual(len(released), 1)
        self.assertTrue(released[0][0])
        self.assertEqual(
            released[0][1:],
            (
                request["artist"],
                request["filepath"],
                request["artist"],
                "failed_open",
            ),
        )
        self.assertIn("Could not open Blender file", showerror.call_args.args[0])

    def test_timed_out_queued_open_cancels_and_releases_checkout(self):
        released = []
        request = {
            "artist": "artist-1",
            "filepath": "/share/slow.blend",
        }
        command = {"status": "queued", "response": None}

        def fail_queued(_command_id, error):
            command.update(
                status="failed",
                response={"error": str(error)},
            )
            return True

        bridge = SimpleNamespace(
            get_blender_command=lambda _command_id: dict(command),
            fail_queued_blender_command=fail_queued,
        )
        repository = SimpleNamespace(
            transact_release_checkout=lambda *args: released.append(args),
        )
        application = SimpleNamespace(
            _ssot_copy_commands={},
            _open_file_commands={"open-1": request},
            _ensure_local_bridge=lambda: bridge,
            repository=repository,
            _update_command_status=lambda _message: None,
            refresh_git_state=lambda **_kwargs: None,
            main_window=object(),
            _poll_blender_command=lambda command_id, started_at: (
                FossaApp._poll_blender_command(
                    application,
                    command_id,
                    started_at,
                )
            ),
        )

        with patch("gui.methods.GitCommands.time.monotonic", return_value=91), patch(
            "gui.methods.GitCommands.messagebox.showerror"
        ) as showerror:
            FossaApp._poll_blender_command(
                application,
                "open-1",
                0,
            )

        self.assertEqual(application._open_file_commands, {})
        self.assertEqual(len(released), 1)
        self.assertEqual(released[0][-1], "failed_open")
        self.assertEqual(showerror.call_args.args[0], "Could not open Blender file")

    def test_dismissed_approval_request_can_be_reopened(self):
        request = {
            "request_id": "request-1",
            "requester": "artist-1",
            "status": "pending",
            "approvals": [],
            "rejections": [],
            "required_approvals": 2,
            "base_structure": {},
            "proposed_structure": {},
        }
        application = SimpleNamespace(
            repository=object(),
            selected_who="artist-2",
            _state={
                "projects": {
                    "project-1": {
                        "name": "Project",
                        "pending_change": request,
                    }
                }
            },
            _shown_approval_requests=set(),
            _approval_dialog_open=False,
        )
        callbacks = []
        with patch(
            "gui.methods.GitState.CreatorsProjects.show_project_change_approval_dialog",
            side_effect=lambda _ref, _change, _decide, on_close=None: (
                callbacks.append(on_close)
            ),
        ) as show_dialog:
            FossaApp._check_project_approvals(application)
            self.assertIn("request-1", application._shown_approval_requests)
            callbacks[-1]()
            self.assertFalse(application._approval_dialog_open)
            self.assertNotIn("request-1", application._shown_approval_requests)

            FossaApp._check_project_approvals(application)

        self.assertEqual(show_dialog.call_count, 2)

    def test_close_cancels_refresh_and_bridge_timers(self):
        canceled = []
        application = SimpleNamespace(
            _refresh_timer="refresh",
            _bridge_timer="bridge",
            _bridge_processor=SimpleNamespace(close=lambda: None),
            after_cancel=lambda timer: canceled.append(timer),
            destroy=lambda: None,
        )

        FossaApp._close(application)

        self.assertEqual(canceled, ["refresh", "bridge"])

    def test_restart_relaunches_current_command_before_closing(self):
        closed = []
        application = SimpleNamespace(
            main_window=object(),
            _close=lambda: closed.append(True),
        )
        with patch("gui.methods.GitDialogs.messagebox.askyesno", return_value=True), patch(
            "gui.methods.GitDialogs.subprocess.Popen"
        ) as popen:
            FossaApp._confirm_restart(application)

        self.assertEqual(popen.call_count, 1)
        command = popen.call_args.args[0]
        self.assertEqual(command[0], sys.executable)
        self.assertEqual(command[1], str(Path(__file__).parents[1] / "gui/fossa.py"))
        self.assertEqual(popen.call_args.kwargs["cwd"], Path(__file__).parents[1])
        self.assertEqual(closed, [True])

    def test_stale_draft_cleanup_failure_is_reported(self):
        project = SimpleNamespace(
            id="project-1",
            scenes=[],
            characters=[],
            props=[],
            status=SimpleNamespace(value="Not Started"),
            project_code="AB",
            script_path="",
            storyboard_path="",
        )
        cached = {
            "base_structure": {
                "scenes": [],
                "characters": [],
                "props": [],
                "status": "Active",
                "project_code": "AB",
            },
            "scenes": [],
            "characters": [],
            "props": [],
        }

        def fail_to_clear(_project_id):
            raise OSError("disk unavailable")

        ref = SimpleNamespace(
            get_project_structure_draft=lambda _project_id: cached,
            clear_project_structure_draft=fail_to_clear,
        )
        editor = ProjectStructureEditor(ref, project)

        with self.assertRaisesRegex(OSError, "could not be removed"):
            editor._load_draft()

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
        application = FossaApp(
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
            style = ttk.Style(application)
            self.assertEqual(
                int(style.lookup("RecentFiles.Treeview", "rowheight")),
                application.treeview_font.metrics("linespace") + 4,
            )
            self.assertEqual(
                int(style.lookup("AllFiles.Treeview", "rowheight")),
                application.small_treeview_font.metrics("linespace") + 4,
            )
            self.assertEqual(
                application.all_files_tab.grid_columnconfigure(0)["weight"],
                2,
            )
            self.assertEqual(
                application.all_files_tab.grid_columnconfigure(1)["weight"],
                1,
            )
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

    def test_file_table_sorts_by_details_and_highlights_own_checkout(self):
        self._require_tk()
        workspace = GitTestHarnessWorkspace()
        application = FossaApp(
            workspace.repository,
            test_harness=True,
            bridge_database_path=workspace.root / "bridge.sqlite3",
        )
        application.withdraw()
        try:
            application.selected_who = "artist-1"
            Populators.populate_current_files_table(
                application,
                [
                    ("own-file.blend", "artist-1"),
                    ("other-file.blend", "artist-2"),
                ],
            )
            styles_by_row = {}
            for label in application.current_files_table.winfo_children():
                row = label.grid_info()["row"]
                styles_by_row.setdefault(row, []).append(label.cget("style"))
            self.assertEqual(
                styles_by_row[1],
                [
                    "CurrentFilesOwnCheckout.TLabel",
                    "CurrentFilesOwnCheckout.TLabel",
                ],
            )
            self.assertEqual(
                styles_by_row[2],
                [
                    "CurrentFilesValue.TLabel",
                    "CurrentFilesValue.TLabel",
                ],
            )

            Populators.populate_locks_treeview(
                application,
                [
                    {
                        "filepath": "/share/animal_02.blend",
                        "metadata": {},
                        "values": (
                            "Zulu",
                            "Project",
                            "02",
                            "Prop",
                            "WIP",
                            "",
                            "",
                        ),
                    },
                    {
                        "filepath": "/share/alpha.blend",
                        "metadata": {},
                        "values": (
                            "Alpha",
                            "Project",
                            "01",
                            "Prop",
                            "WIP",
                            "",
                            "",
                        ),
                    },
                    {
                        "filepath": "/share/animal_01.blend",
                        "metadata": {},
                        "values": (
                            "Zulu",
                            "Project",
                            "01",
                            "Prop",
                            "WIP",
                            "",
                            "",
                        ),
                    },
                ],
            )
            self.assertEqual(
                [
                    application.locks_treeview.item(item, "values")[:3]
                    for item in application.locks_treeview.get_children("")
                ],
                [
                    ("Alpha", "Project", "01"),
                    ("Zulu", "Project", "01"),
                    ("Zulu", "Project", "02"),
                ],
            )
        finally:
            application.destroy()
            workspace.close()

    def test_recent_files_highlight_current_artist_not_checkout_owner(self):
        self._require_tk()
        workspace = GitTestHarnessWorkspace()
        application = FossaApp(
            workspace.repository,
            test_harness=True,
            bridge_database_path=workspace.root / "bridge.sqlite3",
        )
        application.withdraw()
        try:
            application.selected_who = "artist-1"
            Populators.populate_recent_files_treeview(
                application,
                [
                    {
                        "filepath": "/share/own-recent.blend",
                        "checked_out_by": "artist-2",
                        "metadata": {},
                        "opened_at": "2026-12-02T10:00:00+00:00",
                        "values": (
                            "own-recent.blend",
                            "artist-1",
                            "2026-12-02",
                            "WIP",
                        ),
                    },
                    {
                        "filepath": "/share/other-recent.blend",
                        "checked_out_by": "artist-1",
                        "metadata": {},
                        "opened_at": "2026-12-02T09:00:00+00:00",
                        "values": (
                            "other-recent.blend",
                            "artist-2",
                            "2026-12-02",
                            "WIP",
                        ),
                    },
                ],
            )

            tags_by_file = {
                application.recent_files_treeview.item(item, "values")[0]:
                    application.recent_files_treeview.item(item, "tags")
                for item in application.recent_files_treeview.get_children("")
            }
            self.assertEqual(
                tags_by_file["own-recent.blend"],
                ("own_recent_file",),
            )
            self.assertFalse(tags_by_file["other-recent.blend"])
        finally:
            application.destroy()
            workspace.close()

    def test_settings_connection_form_connects_to_local_test_remote(self):
        self._require_tk()
        workspace = GitTestHarnessWorkspace()
        application = FossaApp(
            remote_url=str(workspace.remote),
            working_tree_root=workspace.root / "gui-clones",
            settings_path=workspace.root / "connection.json",
            bridge_database_path=workspace.root / "bridge.sqlite3",
            test_harness=True,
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

    def test_github_access_failure_shows_repository_access_popup(self):
        self._require_tk()
        workspace = GitTestHarnessWorkspace()
        application = FossaApp(
            settings_path=workspace.root / "connection.json",
            bridge_database_path=workspace.root / "bridge.sqlite3",
        )
        application.withdraw()
        try:
            application.git_artist_name_var.set("Local Test Artist")
            application.git_artist_email_var.set("local-test@example.invalid")
            with patch(
                "gui.methods.GitConnection.GitMetadataRepository.connect",
                side_effect=GitMetadataError("Permission denied"),
            ) as connect, patch(
                "gui.methods.GitConnection.messagebox.showerror"
            ) as showerror:
                application._connect()

            self.assertEqual(
                connect.call_args.args[0],
                "https://github.com/museumofthebible/blender-tools.git",
            )
            self.assertEqual(
                connect.call_args.kwargs["metadata_path"],
                "fossa-data/metadata.json",
            )
            self.assertEqual(
                application.git_url_var.get(),
                "https://github.com/museumofthebible/blender-tools/fossa-data",
            )
            self.assertIn("access", showerror.call_args.args[0].lower())
            self.assertIn("Permission denied", showerror.call_args.args[1])
        finally:
            application.destroy()
            workspace.close()

    def test_original_tool_popups_are_available_with_git_metadata(self):
        self._require_tk()
        workspace = GitTestHarnessWorkspace()
        application = FossaApp(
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
            self.assertIn("Fix Crashed Checkouts", tool_labels)
            self.assertIn("Show Approval Log", tool_labels)
            self.assertIn("Pending Approvals", tool_labels)
            self.assertNotIn("Project approvals", tool_labels)
            self.assertIn("Open Records", tool_labels)
            self.assertIn("Diagnose Git Metadata Storage", tool_labels)
            self.assertTrue(application.locks_treeview.bind("<Motion>"))

            popups.append(application._show_checkouts())
            popups.append(application._show_approval_log())
            with patch.object(application, "mark_pending_approval_opened") as mark_opened:
                pending_popup = application._show_pending_approvals()
                mark_opened.assert_called_once_with()
            popups.append(pending_popup)
            self.assertEqual(
                str(application._pending_approvals_scrollbar.cget("orient")),
                "vertical",
            )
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
        application = FossaApp(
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
                "gui.methods.GitCommands.subprocess.Popen",
                side_effect=OSError("Blender launch failed"),
            ), patch("gui.methods.GitFiles.messagebox.showerror") as showerror:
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
        application = FossaApp(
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
                "gui.methods.GitCommands.sys",
                SimpleNamespace(platform="darwin"),
            ), patch("gui.methods.GitCommands.subprocess.Popen") as popen, patch(
                "gui.methods.GitCommands.messagebox.showerror"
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
