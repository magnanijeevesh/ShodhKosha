"""Tests for per-user settings kept outside the library."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shodhkosha.app_settings import (  # noqa: E402
    AppSettings,
    AppSettingsStore,
    default_display_name,
    normalize_display_name,
)


class AppSettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._directory = tempfile.TemporaryDirectory()
        self.settings_path = Path(self._directory.name) / "profile" / "settings.json"
        self.store = AppSettingsStore(self.settings_path)

    def tearDown(self) -> None:
        self._directory.cleanup()

    def test_missing_file_gives_defaults(self) -> None:
        settings = self.store.load()
        self.assertEqual(settings, AppSettings())
        self.assertFalse(settings.has_library_directory)
        self.assertFalse(settings.has_display_name)

    def test_round_trip(self) -> None:
        original = AppSettings(
            library_directory=r"C:\Users\ada\OneDrive\Lab Library",
            display_name="Ada Lovelace",
            theme="dark",
        )
        self.store.save(original)
        self.assertEqual(self.store.load(), original)
        self.assertFalse(self.settings_path.with_name("settings.json.tmp").exists())

    def test_corrupt_or_unexpected_content_falls_back_to_defaults(self) -> None:
        self.settings_path.parent.mkdir(parents=True)
        self.settings_path.write_text("{not json", encoding="utf-8")
        self.assertEqual(self.store.load(), AppSettings())
        self.settings_path.write_text('["a list"]', encoding="utf-8")
        self.assertEqual(self.store.load(), AppSettings())

    def test_unknown_and_mistyped_keys_are_ignored(self) -> None:
        self.settings_path.parent.mkdir(parents=True)
        self.settings_path.write_text(
            '{"display_name": "Niels", "theme": 3, "future_option": "x"}', encoding="utf-8"
        )
        settings = self.store.load()
        self.assertEqual(settings.display_name, "Niels")
        self.assertEqual(settings.theme, "")

    def test_display_names(self) -> None:
        self.assertEqual(normalize_display_name("  Ada   Lovelace "), "Ada Lovelace")
        with self.assertRaises(ValueError):
            normalize_display_name("   ")
        self.assertTrue(default_display_name().strip())


if __name__ == "__main__":
    unittest.main()
