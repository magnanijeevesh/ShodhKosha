"""Tools > AI Setup (Optional): get Ollama, a Qwen model or Hermes."""

from __future__ import annotations

import sys
from typing import Optional

from PyQt6.QtCore import Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QMenu, QMessageBox, QProgressDialog, QWidget

from shodhkosha.ai_setup import (
    HERMES_DOWNLOAD_URL,
    OLLAMA_DOWNLOAD_URL,
    QWEN_MODELS,
    find_ollama_application,
    is_ollama_installed,
    stream_model_download,
)
from shodhkosha.chat_widget import ChatWorker
from shodhkosha.hermes_assistant import find_hermes
from shodhkosha.local_models import list_local_chat_models
from shodhkosha.paper_analysis import create_local_client


class AiSetupMenu(QMenu):
    model_downloaded = pyqtSignal(str)
    status_message = pyqtSignal(str)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__("AI Setup (Optional)", parent)
        self._window = parent
        self._worker: Optional[ChatWorker] = None
        self._progress: Optional[QProgressDialog] = None
        self.aboutToShow.connect(self.refresh)
        self.refresh_labels(None)

    def refresh(self) -> None:
        """Look again at what is installed, each time the menu opens."""
        try:
            installed = list_local_chat_models(create_local_client(timeout_seconds=2))
        except Exception:  # not running, or not installed
            installed = None
        self.refresh_labels(installed)

    def refresh_labels(self, installed_models: Optional[list[str]]) -> None:
        """``installed_models`` is None if Ollama does not answer."""
        for submenu in self.findChildren(QMenu):
            submenu.deleteLater()
        self.clear()
        self.addAction("Everything except the AI works without these").setEnabled(False)
        self.addSeparator()
        if installed_models is not None:
            self.addAction("\u2713 Ollama is running").setEnabled(False)
        elif find_ollama_application() is not None:
            self.addAction("Start Ollama", self._start_ollama)
        elif is_ollama_installed():
            self.addAction("Ollama is installed but not running").setEnabled(False)
        else:
            self.addAction("Install Ollama\u2026", self._install_ollama)

        models_menu = QMenu("Download Qwen Model", self)
        for name, description in QWEN_MODELS:
            is_installed = name in (installed_models or ())
            action = models_menu.addAction(
                f"\u2713 {name} is installed" if is_installed else f"{name}  \u2013  {description}"
            )
            action.setEnabled(not is_installed and self._worker is None)
            action.triggered.connect(lambda _checked=False, name=name: self.download_model(name))
        self.addMenu(models_menu)

        if sys.platform == "win32" and getattr(sys, "frozen", False):
            self.addAction("Hermes is not available in the Windows application").setEnabled(False)
        elif find_hermes():
            self.addAction("\u2713 Hermes is installed").setEnabled(False)
        else:
            self.addAction("Install Hermes\u2026", self._install_hermes)

    # ----------------------------------------------------------------- programs

    def _start_ollama(self) -> None:
        application = find_ollama_application()
        if application is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(application)))
            self.status_message.emit("Starting Ollama\u2026")

    def _install_ollama(self) -> None:
        self._offer_download_page(
            "Install Ollama",
            "Ollama runs the AI on this computer. ShodhKosha uses it for tags, summaries and chat.\n\n"
            "Open its download page? Install it from there, start it once, then come back to "
            "this menu to download a Qwen model.",
            OLLAMA_DOWNLOAD_URL,
        )

    def _install_hermes(self) -> None:
        self._offer_download_page(
            "Install Hermes",
            "Hermes is a separate assistant that searches your library in several steps. It needs "
            "Ollama and a model, and is slower than the normal chat.\n\n"
            "Open its installation page? Once it is installed, choose Hermes in the Chat tab.",
            HERMES_DOWNLOAD_URL,
        )

    def _offer_download_page(self, title: str, text: str, url: str) -> None:
        answer = QMessageBox.question(
            self._window, title, text,
            QMessageBox.StandardButton.Open | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Open,
        )
        if answer == QMessageBox.StandardButton.Open:
            QDesktopServices.openUrl(QUrl(url))

    # ------------------------------------------------------------------- models

    def download_model(self, model_name: str) -> None:
        if self._worker is not None:
            return
        progress = QProgressDialog(
            f"Downloading {model_name}. You can keep working meanwhile.", "Stop", 0, 100, self._window
        )
        progress.setWindowTitle("Download Qwen Model")
        progress.setWindowModality(Qt.WindowModality.NonModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.setValue(0)
        progress.canceled.connect(self._stop_download)
        worker = ChatWorker(lambda: stream_model_download(model_name), parent=self)
        worker.status_changed.connect(self._on_progress)
        worker.answer_finished.connect(lambda: self._on_downloaded(model_name))
        worker.answer_failed.connect(self._on_failed)
        worker.finished.connect(worker.deleteLater)
        self._progress, self._worker = progress, worker
        worker.start()

    def _on_progress(self, text: str) -> None:
        if self._progress is not None and text.endswith("%"):
            self._progress.setValue(int(text[:-1]))

    def _on_downloaded(self, model_name: str) -> None:
        self._release()
        self.status_message.emit(f"{model_name} is ready to use.")
        self.model_downloaded.emit(model_name)

    def _on_failed(self, message: str) -> None:
        self._release()
        QMessageBox.warning(self._window, "Download Qwen Model", message)

    def _stop_download(self) -> None:
        if self._worker is None:
            return
        self._release().stop()
        self.status_message.emit("Download stopped. Start it again to continue from there.")

    def _release(self) -> ChatWorker:
        worker, self._worker = self._worker, None
        for signal in (worker.status_changed, worker.answer_finished, worker.answer_failed):
            signal.disconnect()
        progress, self._progress = self._progress, None
        progress.canceled.disconnect()
        progress.close()
        progress.deleteLater()
        return worker

    def finish_background_work(self) -> None:
        """Call before the window closes."""
        if self._worker is None:
            return
        worker = self._release()
        worker.stop()
        if not worker.wait(1500):
            worker.terminate()
            worker.wait(1500)
