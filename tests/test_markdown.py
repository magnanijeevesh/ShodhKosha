"""Tests for Markdown copies of papers. The last one converts a real PDF."""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf  # noqa: E402

from shodhkosha.library_database import LibraryDatabase, PageText  # noqa: E402
from shodhkosha.library_storage import LibraryStorage  # noqa: E402
from shodhkosha.markdown_converter import (  # noqa: E402
    build_markdown,
    extract_markdown_pages,
    split_pages,
)
from shodhkosha.markdown_library import MarkdownLibrary  # noqa: E402

PAGES = ["# Heading\n\nEnough readable text on the first page.", "The second page has text as well."]


def make_pdf(path: Path, pages: int = 2) -> Path:
    document = pymupdf.open()
    for number in range(pages):
        page = document.new_page()
        page.insert_text((72, 80), f"Section {number + 1}", fontsize=20, fontname="hebo")
        page.insert_textbox(
            (72, 110, 520, 300), f"Gold nanoparticles absorb light, part {number + 1}. " * 8
        )
    document.save(path)
    document.close()
    return path


class MarkdownLibraryTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.database = LibraryDatabase(self.directory / "library.sqlite3")
        self.addCleanup(self.database.close)
        self.library = MarkdownLibrary(self.directory, self.database)
        self.paper = self.database.add_paper(
            "papers/x.pdf", "h", title='On "Light": a study', authors=["Ada Lovelace"],
            publication_year=2023, tag_names=["gold nanoparticles"],
        )

    def test_pages_and_details_round_trip(self) -> None:
        text = build_markdown(self.paper, PAGES)
        self.assertIn('title: "On \\"Light\\": a study"', text)
        self.assertIn('  - "gold-nanoparticles"', text)
        self.assertEqual(split_pages(text), dict(enumerate(PAGES)))

    def test_file_follows_the_details_until_the_user_edits_it(self) -> None:
        paper_id = self.paper.paper_id
        self.library.save(self.paper, PAGES)
        first_path = self.library.path_for(paper_id)
        self.assertEqual(first_path.name, "Lovelace_2023_On Light a study.md")
        self.database.update_paper_metadata(paper_id, title="Light")
        self.library.refresh_details([paper_id])
        path = self.library.path_for(paper_id)
        self.assertEqual(path.name, "Lovelace_2023_Light.md")
        self.assertFalse(first_path.exists())
        self.assertIn('title: "Light"', path.read_text(encoding="utf-8"))
        self.assertFalse(self.library.is_edited(paper_id))

        path.write_text(path.read_text(encoding="utf-8") + "\nmy own note\n", encoding="utf-8")
        self.assertTrue(self.library.is_edited(paper_id))
        self.database.update_paper_metadata(paper_id, title="Other")
        self.library.refresh_details([paper_id])
        self.assertIn('title: "Light"', path.read_text(encoding="utf-8"))
        self.assertEqual(self.library.remove(paper_id), path)
        self.assertTrue(path.exists())

    def test_scans_wait_for_ocr(self) -> None:
        paper_id = self.paper.paper_id
        blank = ["", "**==> picture [1 x 2] intentionally omitted <==**"]
        self.assertEqual(self.library.save(self.paper, blank).status, "needs_ocr")
        self.assertIsNone(self.library.path_for(paper_id))
        self.assertFalse(self.library.needs_conversion(self.paper))
        self.database.replace_page_texts(
            paper_id, [PageText(n, f"Words read from the scan of page {n}", True) for n in (0, 1)]
        )
        self.assertTrue(self.library.needs_conversion(self.paper))
        self.assertEqual(self.library.save(self.paper, blank).status, "ready")
        self.assertIn("scan of page 1", self.library.read_pages(paper_id)[1])

    def test_deleted_file_is_converted_again(self) -> None:
        self.library.save(self.paper, PAGES)
        self.assertFalse(self.library.needs_conversion(self.paper))
        self.library.path_for(self.paper.paper_id).unlink()
        self.assertTrue(self.library.needs_conversion(self.paper))
        self.assertEqual(self.library.read_pages(self.paper.paper_id), {})


class ConversionTests(unittest.TestCase):
    def test_extracts_every_page(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            pages = extract_markdown_pages(make_pdf(Path(directory) / "a.pdf"))
        self.assertEqual(len(pages), 2)
        self.assertIn("#", pages[0])
        self.assertIn("part 2", pages[1])

    def test_queue_converts_in_a_separate_process_and_reports_bad_files(self) -> None:
        from PyQt6.QtWidgets import QApplication

        from shodhkosha.markdown_queue import MarkdownQueue

        application = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as directory:
            storage = LibraryStorage(Path(directory) / "library")
            with LibraryDatabase(storage.database_path) as database:
                good = storage.import_pdf(make_pdf(Path(directory) / "a.pdf"), database).paper
                broken_path = Path(directory) / "broken.pdf"
                broken_path.write_bytes(b"not a pdf")
                broken = database.add_paper(broken_path, "x", title="Broken")
                library = MarkdownLibrary(storage.library_directory, database)
                queue = MarkdownQueue(database, library)
                messages = []
                queue.message_reported.connect(messages.append)
                queue.enqueue([good.paper_id, broken.paper_id])
                deadline = time.monotonic() + 60
                while queue.is_busy and time.monotonic() < deadline:
                    application.processEvents()
                    time.sleep(0.01)
                queue.finish_background_work()
                self.assertEqual(
                    messages, ["1 paper converted to Markdown \u00b7 1 could not be converted"]
                )
                self.assertIn("part 2", library.read_pages(good.paper_id)[1])
                self.assertEqual(database.get_markdown_file(broken.paper_id).status, "failed")
                self.assertTrue(library.needs_conversion(broken))


if __name__ == "__main__":
    unittest.main()
