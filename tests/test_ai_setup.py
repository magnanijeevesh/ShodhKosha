"""The optional AI Setup menu. Nothing is downloaded and no page is opened."""

import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PyQt6.QtWidgets import QApplication, QMessageBox, QWidget  # noqa: E402

from shodhkosha.ai_setup import check_model_name, stream_model_download  # noqa: E402
from shodhkosha.paper_analysis import AiResponseError, AiUnavailableError  # noqa: E402

MENU = "shodhkosha.ai_setup_menu"


class FakeClient:
    def __init__(self, *steps):
        self.steps = steps

    def pull(self, _name, stream):
        for step in self.steps:
            if isinstance(step, Exception):
                raise step
            yield step


class DownloadTests(unittest.TestCase):
    def test_percentage_covers_all_files(self) -> None:
        client = FakeClient(
            {"status": "pulling manifest"},
            {"status": "pulling a", "digest": "a", "total": 90, "completed": 45},
            {"status": "pulling a", "digest": "a", "total": 90, "completed": 90},
            {"status": "pulling b", "digest": "b", "total": 10, "completed": 10},
            {"status": "success"},
        )
        shown = [text for _, text in stream_model_download("m", client)]
        self.assertEqual(shown, ["Starting\u2026", "50%", "100%"])

    def test_failures_are_reported(self) -> None:
        with self.assertRaises(AiUnavailableError):
            list(stream_model_download("m", FakeClient(ConnectionError("refused"))))
        with self.assertRaises(AiResponseError):
            list(stream_model_download("m", FakeClient({"status": "pulling manifest"})))


class MenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from shodhkosha.ai_setup_menu import AiSetupMenu

        self.window = QWidget()
        self.menu = AiSetupMenu(self.window)
        self.addCleanup(self.menu.finish_background_work)

    def _entries(self, menu=None) -> dict:
        return {action.text(): action for action in (menu or self.menu).actions()}

    def test_missing_programs_are_offered_and_open_their_page_only_if_agreed(self) -> None:
        with mock.patch(f"{MENU}.find_ollama_application", return_value=None), mock.patch(
            f"{MENU}.is_ollama_installed", return_value=False
        ), mock.patch(f"{MENU}.find_hermes", return_value=None):
            self.menu.refresh_labels(None)
        entries = self._entries()
        self.assertIn("Install Hermes\u2026", entries)
        for answer, times in (
            (QMessageBox.StandardButton.Cancel, 0), (QMessageBox.StandardButton.Open, 1),
        ):
            with mock.patch.object(QMessageBox, "question", return_value=answer), mock.patch(
                f"{MENU}.QDesktopServices.openUrl"
            ) as open_url:
                entries["Install Ollama\u2026"].trigger()
            self.assertEqual(open_url.call_count, times)

    def test_installed_model_is_ticked(self) -> None:
        self.menu.refresh_labels(["qwen3.5:9b"])
        makers = self._entries(self._entries()["Download AI Model"].menu())
        entries = self._entries(makers["Qwen (Alibaba)"].menu())
        self.assertFalse(entries["\u2713 qwen3.5:9b is installed"].isEnabled())
        self.assertEqual(sum(action.isEnabled() for action in entries.values()), 3)

    def test_model_names_are_checked(self) -> None:
        self.assertEqual(check_model_name(" ollama pull gemma3:12b "), "gemma3:12b")
        self.assertEqual(check_model_name("hf.co/some/Model-GGUF:Q4_K_M"), "hf.co/some/Model-GGUF:Q4_K_M")
        for wrong in ("two words", "-x", "gpt-oss:120b-cloud", "nomic-embed-text", "a;b"):
            with self.subTest(wrong), self.assertRaises(ValueError):
                check_model_name(wrong)

    def test_installed_models_can_be_updated(self) -> None:
        downloaded, added = [], []
        self.menu.model_downloaded.connect(downloaded.append)
        self.menu.model_added.connect(added.append)
        self.menu.refresh_labels(["mine:7b"])
        with mock.patch(f"{MENU}.stream_model_download", lambda _name: iter(())):
            self._entries(self._entries()["Update Installed Model"].menu())["mine:7b"].trigger()
            deadline = time.time() + 5
            while not downloaded and time.time() < deadline:
                self.application.processEvents()
        self.assertEqual((downloaded, added), (["mine:7b"], []))

    def test_download_reports_when_done_and_can_be_stopped(self) -> None:
        done = []
        self.menu.model_downloaded.connect(done.append)
        with mock.patch(
            f"{MENU}.stream_model_download", lambda _name: iter([("status", "40%")])
        ):
            self.menu.download_model("qwen3.5:4b")
            deadline = time.time() + 5
            while not done and time.time() < deadline:
                self.application.processEvents()
                time.sleep(0.005)
        self.assertEqual(done, ["qwen3.5:4b"])

        def endless(_name):
            while True:
                time.sleep(0.01)
                yield "status", "10%"

        with mock.patch(f"{MENU}.stream_model_download", endless):
            self.menu.download_model("qwen3.5:4b")
            worker = self.menu._worker
            self.menu._progress.canceled.emit()
            self.assertIsNone(self.menu._worker)
            self.assertTrue(worker.wait(3000))
        self.assertEqual(done, ["qwen3.5:4b"])


if __name__ == "__main__":
    unittest.main()
