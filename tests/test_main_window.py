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

    def _add_pdf(self, name: str, text: str) -> int:
        import pymupdf

        path = self.directory / name
        document = pymupdf.open()
        document.new_page().insert_text((72, 72), text)
        document.save(path)
        document.close()
        return self.storage.import_pdf(path, self.database, allow_similar=True).paper.paper_id

    def test_bibliography_import_makes_a_collection(self) -> None:
        path = self.directory / "refs.bib"
        path.write_text(
            "@article{a1, title={First of the two}, year={2001}}\n"
            "@article{a2, title={Second of the two}, year={2002}}\n",
            encoding="utf-8",
        )
        self.window.import_bibliography(path)
        self.assertEqual(sorted(self.database.list_citation_keys()), ["a1", "a2"])
        [collection] = self.database.list_collections()
        self.assertEqual((collection.name, collection.paper_count), ("Imported from refs", 2))

    def test_merging_trashes_only_the_other_pdf(self) -> None:
        from PyQt6.QtCore import QFile

        from shodhkosha.library_check_dialogs import MergeDuplicatesDialog

        first = self._add_pdf("one.pdf", "one")
        second = self._add_pdf("two.pdf", "two")
        for paper_id in (first, second):
            self.database.update_paper_metadata(paper_id, title="The very same title of a paper")
        self.database.update_paper_metadata(second, journal="Nature")
        self.window._refresh_paper_list(select_paper_id=second)
        kept_path = self.database.get_paper(first).file_path
        other_path = self.database.get_paper(second).file_path

        def drive(dialog) -> int:
            dialog._choose(0, [p.paper_id for p in dialog._group()].index(first))
            dialog._on_merge()
            return 0

        with mock.patch.object(MergeDuplicatesDialog, "exec", drive), mock.patch.object(
            QFile, "moveToTrash", return_value=(True, "")
        ) as trash:
            self.window._merge_duplicates()
        trash.assert_called_once_with(other_path)
        [paper] = self.database.search_papers()
        self.assertEqual((paper.paper_id, paper.journal, paper.file_path), (first, "Nature", kept_path))

    def test_check_window_opens_the_reference(self) -> None:
        paper = self.database.add_paper(None, None, title="Incomplete")
        self.window._check_references()
        dialog = self.window._problems_dialog
        self.assertGreaterEqual(dialog._table.rowCount(), 2)
        dialog._open(0)
        self.assertEqual(self.window._selected_paper().paper_id, paper.paper_id)

    def test_smart_collection_follows_the_reading_marks(self) -> None:
        from shodhkosha.smart_collection_dialog import SmartCollectionDialog

        paper = self.database.add_paper(None, None, title="Gold", authors=["Ada Lovelace"])
        self.database.add_paper(None, None, title="Silver")

        def fill_in(dialog) -> bool:
            self.assertFalse(dialog._buttons.buttons()[0].isEnabled())
            dialog._name_field.setText("To read")
            dialog._author_field.setText("love")
            dialog._status_box.setCurrentIndex(dialog._status_box.findData("to_read"))
            self.assertIn("0 references", dialog._count_label.text())
            return True

        with mock.patch.object(SmartCollectionDialog, "exec", fill_in):
            self.window._edit_smart_collection()
        self.assertEqual(self.window._paper_model.rowCount(), 0)
        self.window._mark_papers(self.database.set_reading_status, [paper.paper_id], "to_read")
        self.window._mark_papers(self.database.set_rating, [paper.paper_id], 3)
        self.window._mark_papers(self.database.set_priority, [paper.paper_id], 1)
        model = self.window._paper_model
        self.assertEqual([p.title for p in model.all_papers()], ["Gold"])
        self.assertEqual(model.data(model.index(0, model.STARS_COLUMN)), "\u2605\u2605\u2605")
        self.assertEqual(model.data(model.index(0, model.READ_COLUMN)), "\u25cb !!!")
        self.window._search_field.setText("silver")
        self.window._refresh_paper_list()  # the search looks inside the smart collection
        self.assertEqual(model.rowCount(), 0)

        # Opening the rules again shows them, and saving unchanged keeps them.
        [saved] = self.database.list_smart_collections()
        dialog = SmartCollectionDialog(lambda _c: 0, [], saved.name, saved.criteria)
        self.assertEqual(dialog.criteria(), saved.criteria)

    def test_hidden_columns_are_remembered(self) -> None:
        column = self.window._paper_model.TAGS_COLUMN
        self.window._set_column_shown(column, False)
        from shodhkosha.main_window import MainWindow

        other = MainWindow(self.database, self.storage)
        self.addCleanup(other.close)
        self.assertTrue(other._paper_table.isColumnHidden(column))
        self.assertFalse(other._paper_table.isColumnHidden(0))

    def test_linked_bib_file_follows_its_collection(self) -> None:
        from PyQt6.QtWidgets import QFileDialog

        paper = self.database.add_paper(None, None, title="Gold", authors=["Ada Lovelace"])
        collection = self.database.create_collection("Thesis")
        self.database.add_papers_to_collection(collection.collection_id, [paper.paper_id])
        path = self.directory / "refs.bib"
        path.write_text("my old file", encoding="utf-8")
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            self.window._link_bib_file(collection.collection_id)
        self.assertEqual(
            (self.directory / "refs (before ShodhKosha).bib").read_text(encoding="utf-8"), "my old file"
        )
        self.assertIn("@misc{lovelacegold,", path.read_text(encoding="utf-8"))
        self.assertEqual(self.database.get_paper(paper.paper_id).citation_key, "lovelacegold")

        self.database.update_paper_metadata(paper.paper_id, title="Silver")
        self.window._refresh_paper_list()
        self.assertTrue(self.window._bib_timer.isActive())
        self.window._update_linked_bib_files()
        self.assertIn("Silver", path.read_text(encoding="utf-8"))
        unchanged = path.stat().st_mtime_ns
        self.window._update_linked_bib_files()
        self.assertEqual(path.stat().st_mtime_ns, unchanged)

        path.write_text("@misc{mine, title={By hand}}", encoding="utf-8")
        self.window._update_linked_bib_files()  # no longer ours: left alone
        self.assertIn("By hand", path.read_text(encoding="utf-8"))
        self.window._unlink_bib_file(collection.collection_id)
        self.assertEqual(self.window._bib_links.all(), {})

    def test_cite_command_is_copied_and_dragged(self) -> None:
        first = self.database.add_paper(None, None, title="Gold", authors=["Ada Lovelace"])
        second = self.database.add_paper(None, None, title="Gold", authors=["Ada Lovelace"])
        ids = [first.paper_id, second.paper_id]
        # Looking at what a drag would insert does not fix the keys yet...
        self.assertEqual(self.window._cite_text(ids), r"\cite{lovelacegold,lovelacegold-b}")
        self.assertEqual(self.database.list_citation_keys(), [])
        self.window._fix_cited_keys(ids)  # ...dropping it in an editor does, the same ones
        self.assertEqual(sorted(self.database.list_citation_keys()), ["lovelacegold", "lovelacegold-b"])
        self.window._set_cite_command("[@{}]")
        self.window._copy_cite([first, second])
        self.assertEqual(QApplication.clipboard().text(), "[@lovelacegold; @lovelacegold-b]")


if __name__ == "__main__":
    unittest.main()
