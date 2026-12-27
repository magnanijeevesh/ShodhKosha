"""Tests for permanent citation keys, references without a PDF, and the upgrade to them."""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shodhkosha import library_database  # noqa: E402
from shodhkosha.bibtex_formatter import export_bibtex  # noqa: E402
from shodhkosha.citation_keys import assign_citation_keys, normalize_citation_key  # noqa: E402
from shodhkosha.library_database import (  # noqa: E402
    DuplicateCitationKeyError,
    LibraryDatabase,
    LibraryDatabaseError,
    PaperFilter,
)
from shodhkosha.library_storage import LibraryStorage, LibraryStorageError  # noqa: E402
from shodhkosha.local_models import choose_model, list_local_chat_models  # noqa: E402

DETAILS = {"title": "Photothermal Imaging", "authors": ["Ada Lovelace"], "publication_year": 2023}


class CitationKeyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database = LibraryDatabase(":memory:")
        self.addCleanup(self.database.close)
        self.first = self.database.add_paper("a.pdf", "a", **DETAILS)
        self.second = self.database.add_paper("b.pdf", "b", **DETAILS)

    def test_keys_do_not_depend_on_what_is_exported_or_edited_later(self) -> None:
        first, second = assign_citation_keys(self.database, [self.first, self.second])
        self.assertEqual(first.citation_key, "lovelace2023photothermal")
        self.assertEqual(second.citation_key, "lovelace2023photothermal-b")
        # Exported alone, the second paper used to become the unsuffixed key.
        self.assertIn("@misc{lovelace2023photothermal-b,", export_bibtex([second]))
        self.database.update_paper_metadata(second.paper_id, title="Renamed", publication_year=1999)
        [again] = assign_citation_keys(self.database, [self.database.get_paper(second.paper_id)])
        self.assertEqual(again.citation_key, "lovelace2023photothermal-b")

    def test_unassigned_paper_never_takes_an_assigned_key_in_an_export(self) -> None:
        self.database.set_citation_key(self.second.paper_id, "Lovelace2023photothermal")
        exported = export_bibtex([self.first, self.database.get_paper(self.second.paper_id)])
        self.assertIn("{lovelace2023photothermal-b,", exported)
        self.assertIn("{Lovelace2023photothermal,", exported)

    def test_duplicate_and_invalid_keys_are_refused(self) -> None:
        self.database.set_citation_key(self.first.paper_id, "mykey")
        with self.assertRaises(DuplicateCitationKeyError):
            self.database.set_citation_key(self.second.paper_id, "MyKey")
        self.assertEqual(normalize_citation_key(" smith:2020+a_b "), "smith:2020+a_b")
        for bad in ("two words", "a,b", "a{b", "50%"):
            with self.assertRaises(ValueError):
                normalize_citation_key(bad)

    def test_search_finds_keys(self) -> None:
        self.database.set_citation_key(self.first.paper_id, "Zeta_99%x")
        found = self.database.search_papers(PaperFilter(search_text="zeta_9"))
        self.assertEqual([paper.paper_id for paper in found], [self.first.paper_id])
        self.assertEqual(self.database.search_papers(PaperFilter(search_text="zetaq")), [])


class ReferenceWithoutPdfTests(unittest.TestCase):
    def test_storage_leaves_references_without_a_pdf_alone(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            storage = LibraryStorage(directory)
            with LibraryDatabase(storage.database_path) as database:
                folder = database.create_folder("Optics")
                papers = [
                    database.add_paper(None, None, folder_id=folder.folder_id, **DETAILS)
                    for _ in range(2)
                ]
                self.assertFalse(papers[0].has_pdf)
                self.assertEqual(storage.mirror_folders(database).moved_files, {})
                self.assertEqual(storage.tidy_file_names(database), {})
                self.assertEqual(database.list_unindexed_paper_ids(), [])
                storage.remove_paper(papers[0], database)
                self.assertEqual(database.count_papers(), 1)
                self.assertTrue(Path(directory).is_dir())

    def test_attach_pdf(self) -> None:
        import pymupdf

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "download.pdf"
            document = pymupdf.open()
            document.new_page().insert_text((72, 72), "hello")
            document.save(source)
            document.close()
            storage = LibraryStorage(Path(directory) / "library")
            with LibraryDatabase(storage.database_path) as database:
                paper = database.add_paper(None, None, **DETAILS)
                attached = storage.attach_pdf(paper, source, database)
                self.assertEqual(
                    Path(attached.file_path).name, "Lovelace_2023_Photothermal Imaging.pdf"
                )
                self.assertEqual(database.list_unindexed_paper_ids(), [paper.paper_id])
                other = database.add_paper(None, None, title="Other")
                with self.assertRaises(LibraryStorageError):
                    storage.attach_pdf(other, source, database)


class UpgradeTests(unittest.TestCase):
    def _make_version_three(self, path: Path) -> None:
        connection = sqlite3.connect(path)
        connection.executescript(
            library_database._SCHEMA_SQL
            + library_database._SCHEMA_V2_SQL
            + library_database._SCHEMA_V3_SQL
            + """
            INSERT INTO folders VALUES (5, 'Optics', 't');
            INSERT INTO papers (paper_id, title, file_path, file_hash, folder_id, date_added,
                                date_modified, text_indexed)
                VALUES (7, 'Old Paper', 'papers/old.pdf', 'h', 5, 't', 't', 1);
            INSERT INTO tags VALUES (1, 'gold');
            INSERT INTO paper_tags VALUES (7, 1);
            INSERT INTO annotations VALUES (1, 7, 0, 'note', '', '', 'my note', 't');
            INSERT INTO study_cards VALUES (1, 7, 0, 'Q', 'A', 't');
            INSERT INTO collections VALUES (1, 'Thesis', NULL, 't');
            INSERT INTO collection_items VALUES (1, 7, 't');
            PRAGMA user_version = 3;
            """
        )
        connection.close()

    def test_version_three_library_keeps_everything(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "library.sqlite3"
            self._make_version_three(path)
            with LibraryDatabase(path) as database:
                paper = database.get_paper(7)
                self.assertEqual((paper.title, paper.folder_name), ("Old Paper", "Optics"))
                self.assertEqual(paper.tags, ["gold"])
                self.assertEqual(paper.citation_key, "")
                self.assertEqual(database.list_annotations(7)[0].note_text, "my note")
                cards = database._connection.execute("SELECT question FROM study_cards").fetchall()
                self.assertEqual([card["question"] for card in cards], ["Q"])
                self.assertEqual(database.list_paper_collection_ids(7), [1])
                self.assertEqual(database.list_unindexed_paper_ids(), [])
                database.delete_paper(7)  # links still cascade in the rebuilt table
                self.assertEqual(database.list_annotations(7), [])
                self.assertEqual(database.list_paper_collection_ids(7), [])
            backup = Path(directory) / "backups" / "before-upgrade-from-version-3.sqlite3"
            connection = sqlite3.connect(backup)
            self.assertEqual(connection.execute("SELECT title FROM papers").fetchone()[0], "Old Paper")
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 3)
            connection.close()

    def test_no_upgrade_without_a_backup(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "library.sqlite3"
            self._make_version_three(path)
            (Path(directory) / "backups").write_text("a file is in the way")
            with self.assertRaises(LibraryDatabaseError):
                LibraryDatabase(path)
            connection = sqlite3.connect(path)
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 3)
            connection.close()


class LocalModelTests(unittest.TestCase):
    def test_automatic_choice_stays_on_this_computer(self) -> None:
        class Client:
            def list(self):
                names = ["nomic-embed-text:latest", "gpt-oss:120b-cloud", "x:cloud", "qwen3.5:9b"]
                return {"models": [{"model": name} for name in names]}

        self.assertEqual(list_local_chat_models(Client()), ["qwen3.5:9b"])
        self.assertEqual(choose_model("", ["qwen3.5:9b"]), "qwen3.5:9b")
        self.assertEqual(choose_model("", ["a:1b", "llama3.2:latest"]), "llama3.2:latest")
        self.assertEqual(choose_model("mine", ["a:1b"]), "mine")
        self.assertEqual(choose_model("", []), "llama3.2")


if __name__ == "__main__":
    unittest.main()
