"""Smoke tests that drive the real window off screen. No network, no Ollama."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PyQt6.QtCore import QSettings  # noqa: E402
from PyQt6.QtWidgets import QApplication, QInputDialog  # noqa: E402

from shodhkosha.library_database import LibraryDatabase  # noqa: E402
from shodhkosha.library_storage import LibraryStorage  # noqa: E402


class MainWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        # Keep the user's own window settings out of it.
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(
            QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(self.directory / "settings")
        )
        from shodhkosha.main_window import MainWindow

        self.storage = LibraryStorage(self.directory / "library")
        self.database = LibraryDatabase(self.storage.database_path)
        self.addCleanup(self.database.close)
        self.window = MainWindow(self.database, self.storage)
        self.addCleanup(self.window.close)

    def test_reference_without_pdf_can_be_created_edited_and_cited(self) -> None:
        with mock.patch.object(QInputDialog, "getText", return_value=("A New Theory", True)):
            self.window._create_reference()
        paper = self.window._selected_paper()
        self.assertEqual(paper.title, "A New Theory")
        inspector = self.window._inspector
        self.assertTrue(inspector.isEnabled())
        inspector._authors_field.setText("Ada Lovelace")
        inspector._year_field.setText("1843")
        inspector._verified_checkbox.setChecked(True)
        inspector.save_details()
        saved = self.database.get_paper(paper.paper_id)
        self.assertEqual(saved.citation_key, "lovelace1843new")
        self.assertEqual(inspector._citation_key_field.text(), "lovelace1843new")
        self.window._copy_bibtex()
        self.assertIn("{lovelace1843new,", QApplication.clipboard().text())

        inspector._citation_key_field.setText("bad key")
        inspector._title_field.setText("Changed")
        inspector.save_details()  # refused as a whole, not half saved
        self.assertEqual(self.database.get_paper(paper.paper_id).title, "A New Theory")


if __name__ == "__main__":
    unittest.main()
