import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import types
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from db.fossadb import FossaDB
from workers.blender_session import BlenderSessionMonitor
from workers.platform_dirs import PlatformDirs


class _FakeCollection(list):
    def add(self):
        item = types.SimpleNamespace(name="", checked=False)
        self.append(item)
        return item


class _FakeTimers:
    def __init__(self):
        self.callbacks = {}

    def register(self, callback, first_interval=0.0):
        self.callbacks[callback] = first_interval

    def is_registered(self, callback):
        return callback in self.callbacks

    def unregister(self, callback):
        self.callbacks.pop(callback, None)


@contextlib.contextmanager
def _blender_harness():
    with tempfile.TemporaryDirectory() as temporary_directory:
        root = Path(temporary_directory)
        network_path = root / "network"
        network_path.mkdir()
        artist = "Lifecycle Test Artist"
        base_file = network_path / "Rig_wip_01.blend"
        base_file.write_bytes(b"blender test file")

        if sys.platform == "darwin":
            app_data_path = root / "Library" / "Application Support" / "Fossa"
            environment = {"HOME": str(root)}
        elif os.name == "nt":
            app_data_path = root / "Joseph Hansen" / "Fossa"
            environment = {"LOCALAPPDATA": str(root)}
        else:
            app_data_path = root / "xdg" / "Fossa"
            environment = {"XDG_DATA_HOME": str(root / "xdg")}

        app_data_path.mkdir(parents=True)
        (app_data_path / "prefs.json").write_text(
            json.dumps(
                {
                    "who_am_i": artist,
                    "network_base_path": str(network_path),
                }
            ),
            encoding="utf-8",
        )

        database = FossaDB(network_path)
        if not database.CanCheckOutBlenderFile(artist, str(base_file)):
            raise AssertionError("Could not reserve the test Blender file")
        database.RecordBlenderFileUse(
            artist,
            str(base_file),
            {
                "project_name": "Rig",
                "status": "wip",
                "version": 1,
                "checklist": {"Rig complete": False},
                "notes": "Initial notes",
            },
        )

        artist_hash = hashlib.sha256(artist.encode("utf-8")).hexdigest()
        cache_path = app_data_path / f"blender_{artist_hash}.flf"
        cache_path.write_text(
            json.dumps(
                {
                    "revision": 1,
                    "blender_open": True,
                    "current_file": str(base_file.resolve()),
                    "recent_files": [str(base_file.resolve())],
                    "current_file_checklist": {"Rig complete": False},
                    "unlock_ssot_request": False,
                    "ssot_unlock_count": 0,
                    "current_file_notes": "Initial notes",
                    "increment_from": "",
                    "increment_to": "",
                    "closing_file": "",
                }
            ),
            encoding="utf-8",
        )

        handlers = types.ModuleType("bpy.app.handlers")
        handlers.save_post = []
        handlers.load_post = []
        handlers.persistent = lambda callback: callback

        timers = _FakeTimers()
        app = types.ModuleType("bpy.app")
        app.handlers = handlers
        app.timers = timers
        app.version_string = "test"

        scene = types.SimpleNamespace(
            fossa_checklist_items=_FakeCollection(
                [types.SimpleNamespace(name="Rig complete", checked=False)]
            ),
            fossa_notes="Initial notes",
        )
        bpy = types.ModuleType("bpy")
        bpy.app = app
        bpy.context = types.SimpleNamespace(
            window_manager=object(),
            window=object(),
            scene=scene,
        )
        bpy.data = types.SimpleNamespace(filepath=str(base_file.resolve()))
        bpy.props = types.SimpleNamespace(
            StringProperty=lambda **_kwargs: None,
            BoolProperty=lambda **_kwargs: False,
            CollectionProperty=lambda **_kwargs: None,
        )
        bpy.types = types.SimpleNamespace(
            PropertyGroup=type("PropertyGroup", (), {}),
            Panel=type("Panel", (), {}),
            Scene=type("Scene", (), {}),
        )
        bpy.utils = types.SimpleNamespace(register_class=lambda _cls: None)
        bpy.ops = types.SimpleNamespace(
            wm=types.SimpleNamespace(
                open_mainfile=lambda **_kwargs: {"CANCELLED"},
                save_as_mainfile=lambda **_kwargs: {"CANCELLED"},
            )
        )

        module_name = f"fossa_blender_side_test_{id(bpy)}"
        source_path = (
            Path(__file__).resolve().parents[1]
            / "workers"
            / "blender-side.py"
        )
        spec = importlib.util.spec_from_file_location(module_name, source_path)
        module = importlib.util.module_from_spec(spec)
        fake_modules = {
            "bpy": bpy,
            "bpy.app": app,
            "bpy.app.handlers": handlers,
        }
        with patch.dict(os.environ, environment), patch.dict(
            sys.modules,
            fake_modules,
        ):
            spec.loader.exec_module(module)
            try:
                yield types.SimpleNamespace(
                    module=module,
                    database=database,
                    network_path=network_path,
                    base_file=base_file.resolve(),
                    artist=artist,
                    cache_path=cache_path,
                    app_data_path=app_data_path,
                )
            finally:
                module.unregister()


class BlenderLifecycleTests(unittest.TestCase):
    @staticmethod
    def _trigger_handler(harness, handler_list_name, callback_name):
        handlers = harness.module.bpy.app.handlers
        callback = next(
            handler
            for handler in getattr(handlers, handler_list_name)
            if handler.__name__ == callback_name
        )
        callback(None)

    @staticmethod
    def _save_as_version(harness, number):
        target = harness.base_file.with_name(f"Rig_wip_{number:02d}.blend")
        target.write_bytes(f"version {number}".encode("utf-8"))
        harness.module.bpy.data.filepath = str(target.resolve())
        BlenderLifecycleTests._trigger_handler(
            harness,
            "save_post",
            "fossa_save_post",
        )
        return target.resolve()

    @staticmethod
    def _forward_cache_to_database(harness):
        network_cache_path = harness.network_path / "fossa" / "cache.flf"
        network_cache_path.parent.mkdir(parents=True, exist_ok=True)
        network_cache_path.write_bytes(harness.cache_path.read_bytes())
        return harness.database.TryUpdateFromNetworkCache(
            harness.artist,
            network_cache_path,
        )

    def test_blender_save_post_tracks_any_higher_numbered_version(self):
        with _blender_harness() as harness:
            version_three = self._save_as_version(harness, 3)
            cache = json.loads(harness.cache_path.read_text(encoding="utf-8"))

            self.assertEqual(cache["increment_from"], str(harness.base_file))
            self.assertEqual(cache["increment_to"], str(version_three))
            self.assertIn(str(version_three), cache["recent_files"])
            self.assertTrue(self._forward_cache_to_database(harness))

            snapshot = harness.database.GetDatabaseSnapshot()
            artist_data = snapshot[harness.artist]
            self.assertEqual(artist_data["current_file"], str(version_three))
            self.assertIn(str(version_three), snapshot["__blender_files__"])
            self.assertEqual(
                snapshot["__blender_files__"][str(version_three)]["version"],
                3,
            )

    def test_save_as_load_post_moves_checkout_and_adds_version_to_file_lists(self):
        with _blender_harness() as harness:
            version_two = self._save_as_version(harness, 2)
            self._trigger_handler(
                harness,
                "load_post",
                "fossa_load_post",
            )

            cache = json.loads(harness.cache_path.read_text(encoding="utf-8"))
            self.assertTrue(cache["blender_open"])
            self.assertEqual(cache["current_file"], str(version_two))
            self.assertEqual(cache["increment_from"], str(harness.base_file))
            self.assertEqual(cache["increment_to"], str(version_two))
            self.assertFalse(harness.module.STATE["closing"])
            self.assertTrue(self._forward_cache_to_database(harness))

            snapshot = harness.database.GetDatabaseSnapshot()
            artist_data = snapshot[harness.artist]
            self.assertEqual(artist_data["current_file"], str(version_two))
            self.assertIn(str(version_two), artist_data["recent_files"])
            self.assertIn(str(version_two), snapshot["__blender_files__"])

            from gui.methods.MainLists import _BuildBlenderFileListRows

            all_file_rows, recent_file_rows = _BuildBlenderFileListRows(
                SimpleNamespace(projects=[]),
                snapshot,
            )
            self.assertIn(
                str(version_two),
                {row["filepath"] for row in all_file_rows},
            )
            self.assertIn(
                str(version_two),
                {row["filepath"] for row in recent_file_rows},
            )

    def test_rapid_increment_saves_keep_original_checkout_as_base(self):
        with _blender_harness() as harness:
            version_two = self._save_as_version(harness, 2)
            self._save_as_version(harness, 2)
            version_three = self._save_as_version(harness, 3)
            cache = json.loads(harness.cache_path.read_text(encoding="utf-8"))

            self.assertEqual(cache["increment_from"], str(harness.base_file))
            self.assertEqual(cache["increment_to"], str(version_three))
            self.assertEqual(
                cache["recent_files"][-2:],
                [str(version_two), str(version_three)],
            )
            self.assertTrue(self._forward_cache_to_database(harness))

            snapshot = harness.database.GetDatabaseSnapshot()
            self.assertEqual(
                snapshot[harness.artist]["current_file"],
                str(version_three),
            )
            self.assertIn(str(version_two), snapshot[harness.artist]["recent_files"])
            self.assertIn(str(version_three), snapshot[harness.artist]["recent_files"])
            from gui.methods.MainLists import _BuildBlenderFileListRows

            all_file_rows, recent_file_rows = _BuildBlenderFileListRows(
                SimpleNamespace(projects=[]),
                snapshot,
            )
            all_file_paths = {row["filepath"] for row in all_file_rows}
            recent_file_paths = {row["filepath"] for row in recent_file_rows}
            self.assertTrue(
                {str(version_two), str(version_three)}.issubset(
                    all_file_paths
                )
            )
            self.assertTrue(
                {str(version_two), str(version_three)}.issubset(
                    recent_file_paths
                )
            )

    def test_checkin_before_cache_poll_commits_increment_and_releases_checkout(self):
        with _blender_harness() as harness:
            version_two = self._save_as_version(harness, 2)
            version_three = self._save_as_version(harness, 3)
            harness.module.bpy.context.scene.fossa_notes = "Final notes"
            harness.module.bpy.data.filepath = ""
            self._trigger_handler(
                harness,
                "load_post",
                "fossa_load_post",
            )

            cache = json.loads(harness.cache_path.read_text(encoding="utf-8"))
            self.assertFalse(cache["blender_open"])
            self.assertEqual(cache["current_file"], "")
            self.assertEqual(cache["closing_file"], str(version_three))
            self.assertEqual(cache["increment_from"], str(harness.base_file))
            self.assertEqual(cache["increment_to"], str(version_three))
            self.assertTrue(self._forward_cache_to_database(harness))

            snapshot = harness.database.GetDatabaseSnapshot()
            artist_data = snapshot[harness.artist]
            self.assertEqual(artist_data["current_file"], "")
            self.assertIn(str(version_two), artist_data["recent_files"])
            self.assertIn(str(version_three), artist_data["recent_files"])
            self.assertEqual(
                snapshot["__blender_files__"][str(version_three)]["notes"],
                "Final notes",
            )

    def test_blender_44_process_exit_fallback_checks_in_increment(self):
        with _blender_harness() as harness:
            version_two = self._save_as_version(harness, 2)
            version_three = self._save_as_version(harness, 3)

            self.assertTrue(
                harness.module.STATE["atexit_checkin_registered"]
            )
            harness.module.fossa_process_exit_checkin()

            cache = json.loads(
                harness.cache_path.read_text(encoding="utf-8")
            )
            self.assertFalse(cache["blender_open"])
            self.assertEqual(cache["current_file"], "")
            self.assertEqual(cache["closing_file"], str(version_three))
            self.assertEqual(cache["increment_from"], str(harness.base_file))
            self.assertEqual(cache["increment_to"], str(version_three))
            self.assertTrue(self._forward_cache_to_database(harness))

            snapshot = harness.database.GetDatabaseSnapshot()
            self.assertEqual(snapshot[harness.artist]["current_file"], "")
            self.assertIn(str(version_two), snapshot[harness.artist]["recent_files"])
            self.assertIn(str(version_three), snapshot[harness.artist]["recent_files"])
            self.assertIn(str(version_three), snapshot["__blender_files__"])

    def test_checkin_after_increment_was_applied_still_releases_checkout(self):
        with _blender_harness() as harness:
            version_two = self._save_as_version(harness, 2)
            self.assertTrue(self._forward_cache_to_database(harness))
            harness.module.bpy.data.filepath = ""
            self._trigger_handler(
                harness,
                "load_post",
                "fossa_load_post",
            )

            self.assertTrue(self._forward_cache_to_database(harness))
            snapshot = harness.database.GetDatabaseSnapshot()
            self.assertEqual(snapshot[harness.artist]["current_file"], "")
            self.assertIn(
                str(version_two),
                snapshot[harness.artist]["recent_files"],
            )

    def test_checkin_writes_latest_panel_values_before_closing_cache(self):
        with _blender_harness() as harness:
            scene = harness.module.bpy.context.scene
            scene.fossa_checklist_items[0].checked = True
            scene.fossa_notes = "Saved on check-in"
            harness.module.bpy.data.filepath = ""
            self._trigger_handler(
                harness,
                "load_post",
                "fossa_load_post",
            )

            cache = json.loads(harness.cache_path.read_text(encoding="utf-8"))
            self.assertEqual(
                cache["current_file_checklist"],
                {"Rig complete": True},
            )
            self.assertEqual(cache["current_file_notes"], "Saved on check-in")
            self.assertFalse(cache["blender_open"])
            self.assertTrue(self._forward_cache_to_database(harness))

            snapshot = harness.database.GetDatabaseSnapshot()
            self.assertEqual(snapshot[harness.artist]["current_file"], "")
            record = snapshot["__blender_files__"][str(harness.base_file)]
            self.assertEqual(record["checklist"], {"Rig complete": True})
            self.assertEqual(record["notes"], "Saved on check-in")

    def test_local_panel_edits_survive_database_sync_until_acknowledged(self):
        with _blender_harness() as harness:
            module = harness.module
            scene = module.bpy.context.scene
            scene.fossa_checklist_items[0].checked = True
            scene.fossa_notes = "Locally edited notes"
            module.write_panel_to_cache()

            cache = json.loads(harness.cache_path.read_text(encoding="utf-8"))
            self.assertTrue(cache["panel_sync_pending"])
            self.assertEqual(cache["panel_sync_target"], str(harness.base_file))

            module.fossa_checkout()
            module.sync_panel_from_database()

            cache = json.loads(harness.cache_path.read_text(encoding="utf-8"))
            self.assertTrue(cache["panel_sync_pending"])
            self.assertEqual(
                cache["current_file_checklist"],
                {"Rig complete": True},
            )
            self.assertEqual(
                cache["current_file_notes"],
                "Locally edited notes",
            )
            self.assertTrue(scene.fossa_checklist_items[0].checked)
            self.assertEqual(scene.fossa_notes, "Locally edited notes")

            self.assertTrue(module.fossa_checkin())
            cache = json.loads(harness.cache_path.read_text(encoding="utf-8"))
            self.assertFalse(cache["blender_open"])
            self.assertTrue(cache["panel_sync_pending"])
            module.STATE["closing"] = False
            module.STATE["session_opened"] = False
            module.fossa_checkout()
            module.sync_panel_from_database()

            cache = json.loads(harness.cache_path.read_text(encoding="utf-8"))
            self.assertTrue(cache["blender_open"])
            self.assertTrue(cache["panel_sync_pending"])
            self.assertEqual(
                cache["current_file_checklist"],
                {"Rig complete": True},
            )
            self.assertEqual(scene.fossa_notes, "Locally edited notes")

            self.assertTrue(self._forward_cache_to_database(harness))
            module.sync_panel_from_database()

            cache = json.loads(harness.cache_path.read_text(encoding="utf-8"))
            self.assertFalse(cache["panel_sync_pending"])
            snapshot = harness.database.GetDatabaseSnapshot()
            record = snapshot["__blender_files__"][str(harness.base_file)]
            self.assertEqual(record["checklist"], {"Rig complete": True})
            self.assertEqual(record["notes"], "Locally edited notes")

    def test_checkout_waits_for_database_to_acknowledge_increment(self):
        with _blender_harness() as harness:
            version_two = self._save_as_version(harness, 2)
            open_mainfile = harness.module.bpy.ops.wm.open_mainfile
            with patch.object(
                harness.module.bpy.ops.wm,
                "open_mainfile",
                wraps=open_mainfile,
            ) as open_mock:
                harness.module.fossa_checkout()

            open_mock.assert_not_called()
            self.assertEqual(
                harness.module.STATE["waiting_for_increment_target"],
                str(version_two),
            )

    def test_session_monitor_commits_increment_and_checklist_while_blender_is_open(
        self,
    ):
        with _blender_harness() as harness:
            version_two = harness.base_file.with_name("Rig_wip_02.blend")
            version_two.write_bytes(b"version 2")
            module = harness.module
            module.write_cache(
                str(version_two),
                blender_open=True,
                recent_files=[
                    str(harness.base_file),
                    str(version_two),
                ],
                checklist={"Rig complete": True},
                notes="Live edit",
                increment_from=str(harness.base_file),
                increment_to=str(version_two),
            )

            monitor = BlenderSessionMonitor(
                harness.artist,
                harness.network_path,
                harness.database,
                harness.cache_path,
            )
            monitor._Schedule = lambda _delay: None
            monitor._Poll()

            snapshot = harness.database.GetDatabaseSnapshot()
            artist_data = snapshot[harness.artist]
            self.assertEqual(artist_data["current_file"], str(version_two))
            self.assertTrue(artist_data["blender_open"])
            self.assertEqual(
                snapshot["__blender_files__"][str(version_two)]["checklist"],
                {"Rig complete": True},
            )
            self.assertEqual(
                snapshot["__blender_files__"][str(version_two)]["notes"],
                "Live edit",
            )
            monitor.Stop()

    def test_ignored_non_fossa_checkin_does_not_leave_session_closing(self):
        with _blender_harness() as harness:
            external_file = harness.network_path / "external.blend"
            external_file.write_bytes(b"not checked out")
            harness.module.bpy.data.filepath = str(external_file.resolve())

            harness.module.fossa_checkin()

            cache = json.loads(harness.cache_path.read_text(encoding="utf-8"))
            self.assertTrue(cache["blender_open"])
            self.assertFalse(harness.module.STATE["closing"])
            self.assertTrue(harness.module.STATE["session_opened"])

    def test_failed_checkin_cache_write_keeps_session_retryable(self):
        with _blender_harness() as harness:
            with patch.object(harness.module, "write_cache", return_value=False):
                result = harness.module.fossa_checkin()

            self.assertFalse(result)
            self.assertFalse(harness.module.STATE["closing"])
            self.assertTrue(harness.module.STATE["session_opened"])
            cache = json.loads(harness.cache_path.read_text(encoding="utf-8"))
            self.assertTrue(cache["blender_open"])

    def test_idle_polling_and_startup_log_are_bounded(self):
        with _blender_harness() as harness:
            module = harness.module
            cache_path = harness.cache_path
            cache_path.unlink()
            log_path = harness.app_data_path / "blender-startup.log"
            original_log = log_path.read_text(encoding="utf-8")
            self.assertEqual(module.read_cache(), {})
            self.assertEqual(
                log_path.read_text(encoding="utf-8"),
                original_log,
            )

            module.BLENDER_LOG_MAX_BYTES = 100
            for index in range(20):
                module.write_log(f"bounded test log entry {index:02d}")

            log_files = sorted(
                harness.app_data_path.glob("blender-startup.log*")
            )
            self.assertLessEqual(
                len(log_files),
                module.BLENDER_LOG_BACKUP_COUNT + 1,
            )
            self.assertTrue(
                all(path.stat().st_size < 200 for path in log_files)
            )
            self.assertEqual(
                module._retry_timer(),
                module.BLENDER_POLL_SECONDS,
            )
            updated_log = log_path.read_text(encoding="utf-8")
            self.assertNotIn("Timer callback number=", updated_log)
            self.assertNotIn("No queued Blender checkout", updated_log)
            self.assertEqual(module.BLENDER_POLL_SECONDS, 2.0)

    def test_database_cache_monitor_polls_frequently_enough_for_checkins(self):
        from workers.blender_session import BLENDER_CACHE_POLL_SECONDS

        self.assertEqual(BLENDER_CACHE_POLL_SECONDS, 2)

    def test_real_blender_increment_and_shutdown_checkin_from_preferences(self):
        preferences_path = (
            Path(
                PlatformDirs(
                    "Fossa",
                    "Joseph Hansen",
                ).user_data_path
            )
            / "prefs.json"
        )
        if not preferences_path.is_file():
            self.skipTest(f"Blender preferences not found: {preferences_path}")
        preferences = json.loads(
            preferences_path.read_text(encoding="utf-8")
        )
        blender_setting = preferences.get("blender_file_path")
        if not isinstance(blender_setting, str) or not blender_setting:
            self.skipTest(
                f"No blender_file_path is configured in {preferences_path}"
            )

        executable = Path(blender_setting).expanduser()
        if executable.suffix.casefold() == ".app":
            executable = (
                executable
                / "Contents"
                / "MacOS"
                / "Blender"
            )
        if not executable.is_file():
            self.fail(
                "The Blender executable configured in prefs.json does not "
                f"exist: {executable}"
            )

        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            network_path = root / "network"
            network_path.mkdir()
            artist = "Real Blender Lifecycle Test"
            base_file = network_path / "Rig_wip_01.blend"
            version_three = network_path / "Rig_wip_03.blend"

            if sys.platform == "darwin":
                app_data_path = (
                    root / "Library" / "Application Support" / "Fossa"
                )
                child_environment = {"HOME": str(root)}
            elif os.name == "nt":
                app_data_path = root / "Joseph Hansen" / "Fossa"
                child_environment = {"LOCALAPPDATA": str(root)}
            else:
                app_data_path = root / "xdg" / "Fossa"
                child_environment = {"XDG_DATA_HOME": str(root / "xdg")}
            app_data_path.mkdir(parents=True)

            test_preferences = {
                **preferences,
                "blender_file_path": blender_setting,
                "network_base_path": str(network_path),
                "who_am_i": artist,
            }
            (app_data_path / "prefs.json").write_text(
                json.dumps(test_preferences),
                encoding="utf-8",
            )

            create_base_expression = (
                "import bpy; "
                f"result=bpy.ops.wm.save_as_mainfile(filepath={str(base_file)!r}); "
                "assert 'FINISHED' in result, result"
            )
            environment = os.environ.copy()
            environment.update(child_environment)
            creation = subprocess.run(
                [
                    str(executable),
                    "--background",
                    "--factory-startup",
                    "--python-expr",
                    create_base_expression,
                ],
                capture_output=True,
                text=True,
                timeout=120,
                env=environment,
                check=False,
            )
            self.assertEqual(
                creation.returncode,
                0,
                creation.stdout[-4000:] + creation.stderr[-4000:],
            )
            self.assertTrue(base_file.is_file())

            database = FossaDB(network_path)
            self.assertTrue(
                database.CanCheckOutBlenderFile(artist, str(base_file))
            )
            database.RecordBlenderFileUse(
                artist,
                str(base_file),
                {
                    "project_name": "Rig",
                    "status": "wip",
                    "version": 1,
                    "checklist": {
                        f"Checklist {index:02d}": False
                        for index in range(18)
                    },
                    "notes": "",
                },
            )
            artist_hash = hashlib.sha256(
                artist.encode("utf-8")
            ).hexdigest()
            cache_path = app_data_path / f"blender_{artist_hash}.flf"
            cache_path.write_text(
                json.dumps(
                    {
                        "revision": 1,
                        "blender_open": True,
                        "current_file": str(base_file.resolve()),
                        "recent_files": [str(base_file.resolve())],
                        "current_file_checklist": {},
                        "unlock_ssot_request": False,
                        "ssot_unlock_count": 0,
                        "current_file_notes": "",
                        "increment_from": "",
                        "increment_to": "",
                        "closing_file": "",
                    }
                ),
                encoding="utf-8",
            )

            driver_path = root / "blender_lifecycle_driver.py"
            result_path = root / "blender_lifecycle_result.json"
            worker_script = (
                Path(__file__).resolve().parents[1]
                / "workers"
                / "blender-side.py"
            )
            driver_path.write_text(
                "\n".join(
                    (
                        "import json, os, runpy, bpy",
                        "base = os.environ['FOSSA_TEST_BASE']",
                        "target = os.environ['FOSSA_TEST_TARGET']",
                        "worker = os.environ['FOSSA_TEST_WORKER']",
                        "result_path = os.environ['FOSSA_TEST_RESULT']",
                        "events = {'save_post': 0, 'load_post': 0}",
                        "try:",
                        "    bpy.ops.wm.open_mainfile(filepath=base)",
                        "    namespace = runpy.run_path(worker)",
                        "    def save_observer(_dummy): events['save_post'] += 1",
                        "    bpy.app.handlers.save_post.append(save_observer)",
                        "    save_result = bpy.ops.wm.save_as_mainfile(filepath=target, check_existing=False)",
                        "    assert 'FINISHED' in save_result, save_result",
                        "    bpy.app.handlers.save_post.remove(save_observer)",
                        "    def load_observer(_dummy): events['load_post'] += 1",
                        "    load_observer = bpy.app.handlers.persistent(load_observer)",
                        "    bpy.app.handlers.load_post.append(load_observer)",
                        "    load_result = bpy.ops.wm.open_mainfile(filepath=target)",
                        "    assert 'FINISHED' in load_result, load_result",
                        "    assert events['save_post'] > 0, events",
                        "    assert events['load_post'] > 0, events",
                        "    cache_path = bpy.fossa_appdata_cache",
                        "    with open(cache_path, encoding='utf-8') as cache_file:",
                        "        cache = json.load(cache_file)",
                        "    result = {'events': events, 'cache': cache, 'active_file': bpy.data.filepath, 'panel_ready': namespace['STATE']['panel_ready'], 'checklist_count': len(bpy.context.scene.fossa_checklist_items)}",
                        "except Exception as error:",
                        "    result = {'error': f'{type(error).__name__}: {error}', 'events': events}",
                        "    raise",
                        "finally:",
                        "    with open(result_path, 'w', encoding='utf-8') as result_file:",
                        "        json.dump(result, result_file)",
                    )
                ),
                encoding="utf-8",
            )
            environment.update(
                {
                    "FOSSA_TEST_BASE": str(base_file),
                    "FOSSA_TEST_TARGET": str(version_three),
                    "FOSSA_TEST_WORKER": str(worker_script),
                    "FOSSA_TEST_RESULT": str(result_path),
                }
            )
            execution = subprocess.run(
                [
                    str(executable),
                    "--background",
                    "--factory-startup",
                    "--python",
                    str(driver_path),
                ],
                capture_output=True,
                text=True,
                timeout=180,
                env=environment,
                check=False,
            )
            self.assertEqual(
                execution.returncode,
                0,
                execution.stdout[-4000:] + execution.stderr[-4000:],
            )
            self.assertTrue(
                result_path.is_file(),
                execution.stdout[-4000:] + execution.stderr[-4000:],
            )
            blender_result = json.loads(
                result_path.read_text(encoding="utf-8")
            )
            self.assertNotIn("error", blender_result, blender_result)
            self.assertGreater(blender_result["events"]["save_post"], 0)
            self.assertGreater(blender_result["events"]["load_post"], 0)
            self.assertTrue(blender_result["panel_ready"])
            self.assertEqual(blender_result["checklist_count"], 18)
            self.assertEqual(
                Path(blender_result["active_file"]).resolve(),
                version_three.resolve(),
            )
            blender_cache = blender_result["cache"]
            self.assertTrue(blender_cache["blender_open"])
            self.assertEqual(
                Path(blender_cache["current_file"]).resolve(),
                version_three.resolve(),
            )
            self.assertEqual(
                Path(blender_cache["increment_from"]).resolve(),
                base_file.resolve(),
            )
            self.assertEqual(
                Path(blender_cache["increment_to"]).resolve(),
                version_three.resolve(),
            )
            self.assertIn(
                str(version_three.resolve()),
                blender_cache["recent_files"],
            )
            post_exit_cache = json.loads(
                cache_path.read_text(encoding="utf-8")
            )
            self.assertFalse(post_exit_cache["blender_open"])
            self.assertEqual(post_exit_cache["current_file"], "")
            self.assertEqual(
                Path(post_exit_cache["closing_file"]).resolve(),
                version_three.resolve(),
            )
            self.assertEqual(
                Path(post_exit_cache["increment_from"]).resolve(),
                base_file.resolve(),
            )
            self.assertEqual(
                Path(post_exit_cache["increment_to"]).resolve(),
                version_three.resolve(),
            )
            blender_log = (app_data_path / "blender-startup.log").read_text(
                encoding="utf-8"
            )
            self.assertIn(
                "Process-exit check-in queued closing_file=",
                blender_log,
            )
            self.assertTrue(self._forward_cache_to_database(
                types.SimpleNamespace(
                    cache_path=cache_path,
                    network_path=network_path,
                    database=database,
                    artist=artist,
                )
            ))

            snapshot = database.GetDatabaseSnapshot()
            self.assertEqual(
                snapshot[artist]["current_file"],
                "",
            )
            self.assertIn(
                str(version_three.resolve()),
                snapshot[artist]["recent_files"],
            )
            self.assertIn(
                str(version_three.resolve()),
                snapshot["__blender_files__"],
            )
            from gui.methods.MainLists import _BuildBlenderFileListRows

            all_file_rows, recent_file_rows = _BuildBlenderFileListRows(
                SimpleNamespace(projects=[]),
                snapshot,
            )
            self.assertIn(
                str(version_three.resolve()),
                {row["filepath"] for row in all_file_rows},
            )
            self.assertIn(
                str(version_three.resolve()),
                {row["filepath"] for row in recent_file_rows},
            )


if __name__ == "__main__":
    unittest.main()
