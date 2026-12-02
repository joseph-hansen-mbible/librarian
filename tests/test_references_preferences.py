import json
from datetime import datetime, time
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from zoneinfo import ZoneInfo

from gui.objects.References import References


class _Value:
    def __init__(self, value=""):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class ReferencesPreferenceTests(unittest.TestCase):
    def _references(self, preferences_path):
        references = References()
        references._preferences_path = lambda: preferences_path
        references.network_base_path_variable = _Value(
            "/Volumes/KidsExperience"
        )
        references.blender_file_path_variable = _Value()
        references.show_checklist_percentages_var = _Value(False)
        references.check_pending_approval_time_var = _Value("08:00")
        references.timezone_name_var = _Value()
        references.who = SimpleNamespace(options=["Joseph Hansen"])
        return references

    def test_load_persistence_saves_default_network_path_for_blender(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            preferences_path = Path(temporary_directory) / "prefs.json"
            preferences_path.write_text(
                json.dumps(
                    {
                        "fontsize": 0,
                        "who_am_i": "Joseph Hansen",
                    }
                ),
                encoding="utf-8",
            )
            references = self._references(preferences_path)

            references.load_persistence()

            saved_preferences = json.loads(
                preferences_path.read_text(encoding="utf-8")
            )
            self.assertEqual(
                saved_preferences["network_base_path"],
                "/Volumes/KidsExperience",
            )
            self.assertEqual(
                references.network_base_path_variable.get(),
                "/Volumes/KidsExperience",
            )

    def test_load_persistence_preserves_explicit_empty_network_path(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            preferences_path = Path(temporary_directory) / "prefs.json"
            preferences_path.write_text(
                json.dumps(
                    {
                        "fontsize": 0,
                        "network_base_path": "",
                    }
                ),
                encoding="utf-8",
            )
            references = self._references(preferences_path)

            references.load_persistence()

            saved_preferences = json.loads(
                preferences_path.read_text(encoding="utf-8")
            )
            self.assertEqual(saved_preferences["network_base_path"], "")
            self.assertEqual(
                references.network_base_path_variable.get(),
                "",
            )

    def test_pending_approval_schedule_is_persisted_and_only_due_once_daily(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            preferences_path = Path(temporary_directory) / "prefs.json"
            preferences_path.write_text(
                json.dumps(
                    {
                        "fontsize": 0,
                        "network_base_path": "",
                    }
                ),
                encoding="utf-8",
            )
            references = self._references(preferences_path)
            references.load_persistence()

            references.save_pending_approval_schedule(
                "08:30",
                "America/Chicago",
            )
            timezone = ZoneInfo("America/Chicago")
            before_time = datetime(2026, 12, 2, 8, 29, tzinfo=timezone)
            due_time = datetime(2026, 12, 2, 8, 30, tzinfo=timezone)
            self.assertEqual(references.check_pending_approval_time, time(8, 30))
            self.assertFalse(references.pending_approval_is_due(before_time))
            self.assertTrue(references.pending_approval_is_due(due_time))

            references.mark_pending_approval_opened(due_time)
            self.assertFalse(references.pending_approval_is_due(due_time))
            saved_preferences = json.loads(
                preferences_path.read_text(encoding="utf-8")
            )
            self.assertEqual(
                saved_preferences["check_pending_approval_time"],
                "08:30",
            )
            self.assertEqual(saved_preferences["timezone_name"], "America/Chicago")
            self.assertEqual(
                saved_preferences["last_pending_approval_check"],
                "2026-12-02",
            )

            reloaded_references = self._references(preferences_path)
            reloaded_references.load_persistence()
            self.assertFalse(
                reloaded_references.pending_approval_is_due(due_time)
            )


if __name__ == "__main__":
    unittest.main()
