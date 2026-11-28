"""Database behaviour that matters when a library folder is shared."""

import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shodhkosha.library_database import (  # noqa: E402
    AnnotationDraft,
    LibraryDatabase,
    LibraryDatabaseError,
    PageText,
    PaperFilter,
    ReadOnlyLibraryError,
)


def _stored_paths(database_path: Path) -> list[str]:
    connection = sqlite3.connect(database_path)
    try:
        return [row[0] for row in connection.execute("SELECT file_path FROM papers ORDER BY paper_id")]
    finally:
        connection.close()


class ReadOnlyDatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self._directory = tempfile.TemporaryDirectory()
        self.library = Path(self._directory.name)
        self.database_path = self.library / "library.sqlite3"
        with LibraryDatabase(self.database_path) as writer:
            self.paper = writer.add_paper(
                self.library / "papers" / "a.pdf", "hash-a", title="Readable paper", tag_names=["x"]
            )
            self.collection = writer.create_collection("Thesis")
            writer.add_papers_to_collection(self.collection.collection_id, [self.paper.paper_id])
        self.reader = LibraryDatabase(self.database_path, read_only=True)

    def tearDown(self) -> None:
        self.reader.close()
        self._directory.cleanup()

    def test_reading_works(self) -> None:
        self.assertEqual(self.reader.count_papers(), 1)
        self.assertEqual(self.reader.search_papers(PaperFilter("readable"))[0].title, "Readable paper")
        self.assertEqual(self.reader.list_collection_papers(self.collection.collection_id)[0].paper_id,
                         self.paper.paper_id)
        self.assertEqual(self.reader.get_setting("missing", "default"), "default")

    def test_every_kind_of_write_is_refused(self) -> None:
        paper_id = self.paper.paper_id
        writes = [
            lambda: self.reader.add_paper("b.pdf", "hash-b", title="New"),
            lambda: self.reader.update_paper_metadata(paper_id, title="Changed"),
            lambda: self.reader.set_paper_tags(paper_id, ["y"]),
            lambda: self.reader.delete_paper(paper_id),
            lambda: self.reader.create_folder("Folder"),
            lambda: self.reader.set_setting("theme", "dark"),
            lambda: self.reader.replace_annotations(paper_id, [AnnotationDraft(0, "note", note_text="n")]),
            lambda: self.reader.replace_page_texts(paper_id, [PageText(0, "text")]),
            lambda: self.reader.add_study_cards(paper_id, [(0, "Q", "A")]),
            lambda: self.reader.create_collection("Another"),
            lambda: self.reader.add_papers_to_collection(self.collection.collection_id, [paper_id]),
            lambda: self.reader.delete_collection(self.collection.collection_id),
        ]
        for write in writes:
            with self.assertRaises(ReadOnlyLibraryError):
                write()
        self.assertEqual(self.reader.get_paper(paper_id).title, "Readable paper")

    def test_losing_the_lock_makes_an_open_database_read_only(self) -> None:
        with LibraryDatabase(self.database_path) as writer:
            writer.make_read_only()
            with self.assertRaises(ReadOnlyLibraryError):
                writer.set_setting("theme", "dark")

    def test_read_only_needs_an_existing_up_to_date_library(self) -> None:
        with self.assertRaises(LibraryDatabaseError):
            LibraryDatabase(self.library / "nothing-here.sqlite3", read_only=True)
        self.assertFalse((self.library / "nothing-here.sqlite3").exists())

        old_path = self.library / "old.sqlite3"
        connection = sqlite3.connect(old_path)
        connection.execute("PRAGMA user_version = 1")
        connection.close()
        with self.assertRaises(LibraryDatabaseError):
            LibraryDatabase(old_path, read_only=True)


class RelativePathTests(unittest.TestCase):
    def setUp(self) -> None:
        self._directory = tempfile.TemporaryDirectory()
        self.root = Path(self._directory.name)
        self.library = self.root / "Ada's OneDrive" / "Lab Library"
        self.library.mkdir(parents=True)
        self.database_path = self.library / "library.sqlite3"

    def tearDown(self) -> None:
        self._directory.cleanup()

    def test_paths_inside_library_are_stored_relative(self) -> None:
        inside = self.library / "papers" / "Smith_2020_Heat.pdf"
        outside = self.root / "elsewhere.pdf"
        with LibraryDatabase(self.database_path) as database:
            first = database.add_paper(inside, "h1", title="Inside")
            database.add_paper(outside, "h2", title="Outside")
            self.assertEqual(Path(first.file_path), inside)
            moved = self.library / "papers" / "Physics" / "Smith_2020_Heat.pdf"
            database.update_paper_file(first.paper_id, moved)
            self.assertEqual(Path(database.get_paper(first.paper_id).file_path), moved)
        self.assertEqual(
            _stored_paths(self.database_path), ["papers/Physics/Smith_2020_Heat.pdf", str(outside)]
        )

    def test_library_still_works_after_the_folder_moves(self) -> None:
        with LibraryDatabase(self.database_path) as database:
            database.add_paper(self.library / "papers" / "a.pdf", "h1", title="A")
        elsewhere = self.root / "Niels's OneDrive" / "Lab Library"
        shutil.copytree(self.library, elsewhere)
        with LibraryDatabase(elsewhere / "library.sqlite3", read_only=True) as database:
            self.assertEqual(
                Path(database.search_papers()[0].file_path), elsewhere / "papers" / "a.pdf"
            )

    def test_absolute_paths_from_before_are_converted_or_found(self) -> None:
        pdf = self.library / "papers" / "Physics" / "a.pdf"
        pdf.parent.mkdir(parents=True)
        pdf.write_bytes(b"%PDF-1.4")
        with LibraryDatabase(self.database_path) as database:
            database.add_paper(self.library / "papers" / "placeholder.pdf", "h0", title="P")
        connection = sqlite3.connect(self.database_path)
        connection.execute(
            "INSERT INTO papers (title, file_path, file_hash, date_added, date_modified) "
            "VALUES ('Local', ?, 'h1', 't', 't'), ('Other computer', ?, 'h2', 't', 't')",
            (str(pdf), r"C:\Users\someone\OneDrive\Lab Library\papers\Physics\a.pdf"),
        )
        connection.commit()
        connection.close()

        with LibraryDatabase(self.database_path) as database:
            paths = {paper.title: Path(paper.file_path) for paper in database.search_papers()}
        self.assertEqual(paths["Local"], pdf)
        self.assertEqual(paths["Other computer"], pdf)
        self.assertEqual(
            _stored_paths(self.database_path),
            [
                "papers/placeholder.pdf",
                "papers/Physics/a.pdf",
                # The same file as the record above, so it keeps its old form (and still resolves).
                r"C:\Users\someone\OneDrive\Lab Library\papers\Physics\a.pdf",
            ],
        )


if __name__ == "__main__":
    unittest.main()
