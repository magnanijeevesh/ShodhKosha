"""The packaged application uses its own Tesseract."""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from shodhkosha.library_database import LibraryDatabase  # noqa: E402
from shodhkosha.text_index_queue import (  # noqa: E402
    TextIndexQueue,
    find_tesseract,
    ocr_arguments,
)


class BundledOcrTests(unittest.TestCase):
    def test_bundled_copy_is_preferred_and_brings_its_language(self) -> None:
        for platform, program, ocr in (
            ("darwin", "A.app/Contents/MacOS/A", "A.app/Contents/Resources/ocr"),
            ("win32", "A/A.exe", "A/ocr"),
        ):
            with self.subTest(platform), tempfile.TemporaryDirectory() as directory:
                tesseract = Path(directory) / ocr / "bin" / "tesseract"
                data = Path(directory) / ocr / "tessdata" / "eng.traineddata"
                for path in (tesseract, data):
                    path.parent.mkdir(parents=True)
                    path.touch()
                with mock.patch.multiple(
                    sys, create=True, frozen=True, platform=platform,
                    executable=str(Path(directory) / program),
                ):
                    self.assertEqual(find_tesseract(), str(tesseract))
                self.assertEqual(ocr_arguments(str(tesseract), "x.png")[-1], str(data.parent))

    def test_installed_copy_uses_its_own_language_folder(self) -> None:
        self.assertNotIn("--tessdata-dir", ocr_arguments("/nowhere/bin/tesseract", "x.png"))

    def test_scan_is_read_again_if_the_window_closes_during_ocr(self) -> None:
        application = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as directory, LibraryDatabase(":memory:") as database:
            pdf_path = Path(directory) / "scan.pdf"
            document = pymupdf.open()
            document.new_page()
            document.save(pdf_path)
            document.close()
            paper = database.add_paper(str(pdf_path), "hash", title="Scan")
            # Python itself stands in for Tesseract; what it does is not used.
            with mock.patch(
                "shodhkosha.text_index_queue.find_tesseract", return_value=sys.executable
            ), mock.patch("shodhkosha.text_index_queue.QProcess.start"):
                queue = TextIndexQueue(database)
                queue.enqueue([paper.paper_id])
                deadline = time.time() + 5
                while queue._ocr_process is None and time.time() < deadline:
                    application.processEvents()
                self.assertEqual(database.list_unindexed_paper_ids(), [])
                queue.finish_background_work()
            self.assertEqual(database.list_unindexed_paper_ids(), [paper.paper_id])


if __name__ == "__main__":
    unittest.main()
