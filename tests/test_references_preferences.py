import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
