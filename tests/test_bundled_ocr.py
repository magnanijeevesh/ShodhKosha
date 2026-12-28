"""The packaged application uses its own Tesseract."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shodhkosha.text_index_queue import find_tesseract, ocr_arguments  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
