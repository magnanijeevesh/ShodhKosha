"""Panel that writes and shows the long summary of the open paper, in the chosen language."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Callable, Mapping, Optional

from PyQt6.QtCore import QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QTextCursor, QTextDocument
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from shodhkosha.ai_analysis_worker import MODEL_SETTING_KEY
from shodhkosha.chat_widget import ChatWorker, ConversationView
from shodhkosha.deep_summary import (
    DeepSummaryRequest,
    link_pages,
    numbers_not_in_paper,
    stream_deep_summary,
    tidy_summary,
)
from shodhkosha.library_database import LibraryDatabase, Paper, RecordNotFoundError
from shodhkosha.library_storage import sanitize_file_name
from shodhkosha.local_models import AUTOMATIC_MODEL
from shodhkosha.summary_languages import HINGLISH, SUMMARY_LANGUAGES

_EMPTY_TEXT = (
    "The local AI can read the whole paper and write a long, detailed summary in {language}: "
    "background, method, results with their numbers, the science behind them, limitations and "
    "key terms, with links to the pages. It takes several minutes and nothing leaves this computer."
)
_MAXIMUM_NUMBERS_SHOWN = 12


class DeepSummaryWidget(QWidget):
    """``page_text_provider`` returns every readable page of a paper by its id."""

    page_requested = pyqtSignal(int, int)  # paper_id, zero-based page
    status_message = pyqtSignal(str)
    language_changed = pyqtSignal(str)

    def __init__(
        self,
        database: LibraryDatabase,
        page_text_provider: Callable[[int], Mapping[int, str]],
        parent: Optional[QWidget] = None,
        language: str = HINGLISH,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("inspectorPanel")
        self._database = database
        self._page_text_provider = page_text_provider
        self._paper: Optional[Paper] = None
        self._worker: Optional[ChatWorker] = None
        self._language = language if language in SUMMARY_LANGUAGES else HINGLISH
        self._writing_paper_id: Optional[int] = None
        self._writing_language = self._language
        self._writing_pages: Mapping[int, str] = {}
        self._written = ""
        self._redraw_timer = QTimer(self)
        self._redraw_timer.setSingleShot(True)
        self._redraw_timer.setInterval(300)
        self._redraw_timer.timeout.connect(self._redraw)
        self._build_interface()
        self.set_paper(None)

    def _build_interface(self) -> None:
        self._language_field = QComboBox(self)
        self._language_field.setToolTip("Language of the summary. A paper can have one in each language.")
        for key, language in SUMMARY_LANGUAGES.items():
            self._language_field.addItem(language.name, key)
        self._language_field.setMaxVisibleItems(len(SUMMARY_LANGUAGES))
        self._language_field.setCurrentIndex(self._language_field.findData(self._language))
        self._language_field.currentIndexChanged.connect(self._on_language_chosen)
        self._write_button = QPushButton(self)
        self._write_button.setObjectName("primaryButton")
        self._write_button.clicked.connect(lambda _checked=False: self.write_or_stop())
        self._copy_button = QPushButton("Copy", self)
        self._copy_button.clicked.connect(lambda _checked=False: self._copy())
        self._save_button = QPushButton("Save as Markdown\u2026", self)
        self._save_button.clicked.connect(lambda _checked=False: self._save_as())
        self._status_label = QLabel(self)
        self._status_label.setObjectName("mutedLabel")
        row = QHBoxLayout()
        row.addWidget(self._language_field)
        row.addWidget(self._status_label, 1)
        row.addWidget(self._copy_button)
        row.addWidget(self._save_button)
        row.addWidget(self._write_button)
        self._view = ConversationView(self)
        self._view.setOpenLinks(False)
        self._view.anchorClicked.connect(self._on_link_clicked)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        layout.addWidget(self._view, 1)
        layout.addLayout(row)

    # -------------------------------------------------------------------- state

    @property
    def is_writing(self) -> bool:
        return self._worker is not None

    @property
    def _shows_writing(self) -> bool:
        return (
            self._paper is not None
            and self._paper.paper_id == self._writing_paper_id
            and self._language == self._writing_language
        )

    def set_paper(self, paper: Optional[Paper]) -> None:
        previous_id = self._paper.paper_id if self._paper else None
        self._paper = paper
        self._status_label.clear()
        if self._shows_writing:
            self._status_label.setText("Writing\u2026")
        if (paper.paper_id if paper else None) != previous_id:
            self._show_from_start()
        else:
            self._redraw()
        self._update_buttons()

    def _show_from_start(self) -> None:
        self._view.clear()
        self._redraw()
        # Inserting text moves the view to the end of it, also once it is laid out.
        self._view.moveCursor(QTextCursor.MoveOperation.Start)
        self._view.verticalScrollBar().setValue(0)

    def _on_language_chosen(self) -> None:
        self._language = self._language_field.currentData()
        self._status_label.setText("Writing\u2026" if self._shows_writing else "")
        self._show_from_start()
        self._update_buttons()
        self.language_changed.emit(self._language)

    def _stored_text(self) -> str:
        if self._paper is None:
            return ""
        summary = self._database.get_deep_summary(self._paper.paper_id, self._language)
        return summary.content if summary is not None else ""

    def _update_buttons(self) -> None:
        has_text = bool(self._stored_text())
        self._copy_button.setEnabled(has_text)
        self._save_button.setEnabled(has_text)
        if self.is_writing:
            self._write_button.setText("Stop")
            self._write_button.setEnabled(True)
        else:
            self._write_button.setText("Write Again" if has_text else "Write Summary")
            self._write_button.setEnabled(self._paper is not None and not self._database.read_only)

    def _redraw(self) -> None:
        scroll_bar = self._view.verticalScrollBar()
        position = scroll_bar.value()
        document = self._view.document()
        document.clear()
        cursor = QTextCursor(document)
        is_partial = self._shows_writing and bool(self._written)
        text = self._written if is_partial else self._stored_text()
        if not text:
            hint = (
                _EMPTY_TEXT.format(language=SUMMARY_LANGUAGES[self._language].name)
                if self._paper is not None
                else "Select a reference first."
            )
            cursor.insertHtml(f'<p><span style="color: gray">{html.escape(hint)}</span></p>')
            return
        if not is_partial:
            pages = self._page_text_provider(self._paper.paper_id)
            unknown = numbers_not_in_paper(text, pages) if pages else []
            if unknown:
                more = len(unknown) - _MAXIMUM_NUMBERS_SHOWN
                shown = ", ".join(unknown[:_MAXIMUM_NUMBERS_SHOWN]) + (
                    f" and {more} more" if more > 0 else ""
                )
                text = (
                    f"*Check these numbers, which were not found in the paper's text: {shown}. "
                    f"They may be rounded, calculated or wrong.*\n\n{text}"
                )
        else:
            text = tidy_summary(text, len(self._writing_pages) and max(self._writing_pages) + 1)
        cursor.insertMarkdown(
            link_pages(text, self._paper.paper_id),
            QTextDocument.MarkdownFeature.MarkdownNoHTML
            | QTextDocument.MarkdownFeature.MarkdownDialectGitHub,
        )
        scroll_bar.setValue(position)

    # ------------------------------------------------------------------ writing

    def write_or_stop(self) -> None:
        if self._worker is not None:
            self._release_worker().stop()
            self._finish("Stopped. Nothing was saved.")
            return
        if self._paper is None or self._database.read_only:
            return
        if self._stored_text():
            answer = QMessageBox.question(
                self,
                "Write Again",
                f"Write a new {SUMMARY_LANGUAGES[self._language].name} summary? It replaces the present one once "
                "it is complete.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        pages = dict(self._page_text_provider(self._paper.paper_id))
        if not pages:
            self._status_label.setText("This reference has no readable text yet.")
            return
        request = DeepSummaryRequest(
            self._paper.title,
            pages,
            self._database.get_setting(MODEL_SETTING_KEY, AUTOMATIC_MODEL),
            self._language,
        )
        self._writing_language = self._language
        self._writing_paper_id = self._paper.paper_id
        self._writing_pages = pages
        self._written = ""
        worker = ChatWorker(lambda: stream_deep_summary(request), parent=self)
        worker.text_received.connect(self._on_text)
        worker.status_changed.connect(self._on_status)
        worker.answer_finished.connect(self._on_finished)
        worker.answer_failed.connect(self._finish)
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        self._on_status("Reading the paper\u2026")
        self._update_buttons()
        worker.start()

    def _release_worker(self) -> ChatWorker:
        worker = self._worker
        for signal in (
            worker.text_received, worker.status_changed, worker.answer_finished,
            worker.answer_failed,
        ):
            signal.disconnect()
        self._worker = None
        return worker

    def _on_text(self, piece: str) -> None:
        self._written += piece
        if self._shows_writing and not self._redraw_timer.isActive():
            self._redraw_timer.start()

    def _on_status(self, text: str) -> None:
        if self._shows_writing:
            self._status_label.setText(text)

    def _on_finished(self) -> None:
        paper_id = self._writing_paper_id
        text = tidy_summary(self._written, max(self._writing_pages) + 1)
        try:
            self._database.get_paper(paper_id)
            self._database.set_deep_summary(paper_id, text, language=self._writing_language)
        except RecordNotFoundError:
            self._finish("That paper is no longer in the library.")
        except Exception as error:  # for example, the library became read-only meanwhile
            self._finish(f"The summary could not be saved: {error}")
        else:
            self._finish("Summary saved.")

    def _finish(self, message: str) -> None:
        self._redraw_timer.stop()
        if self._worker is not None:
            self._release_worker()
        self._writing_paper_id = None
        self._writing_pages = {}
        self._written = ""
        self._redraw()
        self._status_label.setText(message)
        self.status_message.emit(message)
        self._update_buttons()

    def finish_background_work(self) -> None:
        """Call before the window closes."""
        self._redraw_timer.stop()
        if self._worker is None:
            return
        worker = self._release_worker()
        worker.stop()
        if not worker.wait(1500):
            worker.terminate()
            worker.wait(1500)

    # ------------------------------------------------------------------ actions

    def _copy(self) -> None:
        QApplication.clipboard().setText(self._stored_text())
        self.status_message.emit("Summary copied.")

    def _save_as(self) -> None:
        name = sanitize_file_name(
            f"{self._paper.title} - {self._language.capitalize()} summary", "summary"
        )
        name += ".md"
        file_path, _selected_filter = QFileDialog.getSaveFileName(
            self, "Save Summary", name, "Markdown files (*.md)"
        )
        if not file_path:
            return
        try:
            Path(file_path).write_text(
                f"# {self._paper.title}\n\n{self._stored_text()}\n", encoding="utf-8"
            )
        except OSError as error:
            QMessageBox.warning(self, "Save Summary", f"Could not write the file:\n\n{error}")
            return
        self.status_message.emit(f"Summary saved as {Path(file_path).name}.")

    def _on_link_clicked(self, url: QUrl) -> None:
        paper_id, _, page_number = url.path().partition("/")
        if url.scheme() == "cite" and paper_id.isdigit() and page_number.isdigit():
            self.page_requested.emit(int(paper_id), int(page_number))
