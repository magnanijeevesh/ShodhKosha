"""The Chat tab: ask the local AI about a paper, a collection or the library."""

from __future__ import annotations

import html
from typing import Any, Callable, Iterator, Optional, Sequence

from PyQt6.QtCore import QObject, Qt, QThread, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QTextCharFormat, QTextCursor, QTextDocument
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from shodhkosha.chat_history import Chat, ChatHistory, ChatMessage
from shodhkosha.hermes_assistant import (
    HERMES_CHOICE,
    HERMES_LABEL,
    HermesAssistant,
    find_hermes,
)
from shodhkosha.library_chat import (
    ChatRequest,
    ChatTurn,
    cites_a_page,
    link_citations,
    page_tags_to_citations,
    stream_answer,
)
from shodhkosha.library_database import Collection, Paper, RecordNotFoundError
from shodhkosha.library_retrieval import (
    CONTEXT_CHARACTERS,
    HERMES_CONTEXT_CHARACTERS,
    SCOPE_COLLECTION,
    SCOPE_LIBRARY,
    SCOPE_PAPER,
    ChatScope,
    LibraryRetriever,
    Source,
    search_words,
)
from shodhkosha.local_models import AUTOMATIC_MODEL, list_local_chat_models
from shodhkosha.paper_analysis import AiError, create_local_client

_REDRAW_INTERVAL_MILLISECONDS = 120
_STOPPED_NOTE = "stopped"
_UNCITED_NOTE = "cites no page, so check it yourself"


class ChatWorker(QThread):
    """Runs one answer. ``stop`` returns at once; the thread ends when it next can."""

    text_received = pyqtSignal(str)
    status_changed = pyqtSignal(str)
    answer_restarted = pyqtSignal()  # what was written so far was not the answer
    sources_found = pyqtSignal(object)
    answer_finished = pyqtSignal()
    answer_failed = pyqtSignal(str)

    def __init__(
        self,
        answer: Callable[[], Iterator[tuple[str, Any]]],
        on_stop: Callable[[], None] = lambda: None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._answer = answer
        self._on_stop = on_stop
        self._is_stopped = False

    def stop(self) -> None:
        self._is_stopped = True
        self._on_stop()

    def run(self) -> None:
        try:
            pieces = self._answer()
            for kind, text in pieces:
                if self._is_stopped:
                    pieces.close()  # closes the connection, so the model stops too
                    return
                if kind == "text":
                    self.text_received.emit(text)
                elif kind == "restart":
                    self.answer_restarted.emit()
                elif kind == "sources":
                    self.sources_found.emit(text)
                else:
                    self.status_changed.emit("Thinking\u2026" if kind == "thinking" else text)
        except AiError as error:
            if not self._is_stopped:
                self.answer_failed.emit(str(error))
        except Exception as error:  # never let a worker thread crash the application
            self.answer_failed.emit(f"The chat failed: {error}")
        else:
            self.answer_finished.emit()


class ModelListWorker(QThread):
    """Asks Ollama which chat models are installed."""

    models_listed = pyqtSignal(object)

    def run(self) -> None:
        try:
            models = list_local_chat_models(create_local_client(timeout_seconds=5))
        except Exception:  # not running, or not installed
            models = []
        self.models_listed.emit(models)


class ConversationView(QTextBrowser):
    """Shows text and links only; nothing in an answer is ever fetched."""

    def loadResource(self, _kind: int, _url: QUrl):  # noqa: N802
        return None


class _QuestionField(QPlainTextEdit):
    submitted = pyqtSignal()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        is_enter = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if is_enter and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.submitted.emit()
        else:
            super().keyPressEvent(event)


class ChatWidget(QWidget):
    """``page_requested`` carries (paper_id, zero-based page) of a clicked citation."""

    page_requested = pyqtSignal(int, int)
    status_message = pyqtSignal(str)
    model_changed = pyqtSignal(str)

    def __init__(
        self,
        retriever: LibraryRetriever,
        history: ChatHistory,
        model_name: str = AUTOMATIC_MODEL,
        hermes: Optional[HermesAssistant] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("inspectorPanel")
        self._retriever = retriever
        self._history = history
        self._preferred_model = model_name
        self._offered_hermes = hermes
        self._hermes = hermes if hermes is not None and find_hermes() else None
        self._paper: Optional[Paper] = None
        self._chat: Optional[Chat] = None
        self._messages: list[ChatMessage] = []
        self._answer = ""
        self._answer_sources: Sequence[Source] = ()
        self._answer_note = ""
        self._status = ""
        self._worker: Optional[ChatWorker] = None
        self._abandoned_workers: set[ChatWorker] = set()
        self._model_worker: Optional[ModelListWorker] = None
        self._redraw_timer = QTimer(self)
        self._redraw_timer.setSingleShot(True)
        self._redraw_timer.setInterval(_REDRAW_INTERVAL_MILLISECONDS)
        self._redraw_timer.timeout.connect(self._redraw)
        self._build_interface()
        self._reload_chat_list()
        self._redraw()

    def _build_interface(self) -> None:
        self._scope_field = QComboBox(self)
        self._scope_field.setToolTip("What the question is about")
        self._chat_field = QComboBox(self)
        self._chat_field.setToolTip("Earlier chats. They stay on this computer.")
        self._chat_field.activated.connect(lambda _index: self._open_selected_chat())
        self._model_field = QComboBox(self)
        self._model_field.setToolTip("The local AI that answers")
        self._model_field.activated.connect(lambda _index: self._on_model_chosen())
        for field in (self._scope_field, self._chat_field, self._model_field):
            field.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            field.setMinimumContentsLength(10)
            field.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._new_button = QPushButton("New Chat", self)
        self._new_button.clicked.connect(lambda _checked=False: self.start_new_chat())
        self._delete_button = QPushButton("Delete", self)
        self._delete_button.setToolTip("Delete this chat")
        self._delete_button.clicked.connect(lambda _checked=False: self._delete_chat())

        self._view = ConversationView(self)
        self._view.setOpenLinks(False)
        self._view.anchorClicked.connect(self._on_link_clicked)

        self._question_field = _QuestionField(self)
        self._question_field.setPlaceholderText("Ask about your papers (Shift+Enter for a new line)")
        self._question_field.setFixedHeight(54)
        self._question_field.submitted.connect(self.send_question)
        self._think_checkbox = QCheckBox("Think longer", self)
        self._think_checkbox.setToolTip("Slower, sometimes better for hard questions")
        self._send_button = QPushButton("Send", self)
        self._send_button.setObjectName("primaryButton")
        self._send_button.clicked.connect(lambda _checked=False: self._on_send_clicked())

        top_row = QHBoxLayout()
        top_row.addWidget(self._scope_field, 3)
        top_row.addWidget(self._chat_field, 3)
        top_row.addWidget(self._new_button)
        top_row.addWidget(self._delete_button)
        bottom_row = QHBoxLayout()
        bottom_row.addWidget(self._model_field, 1)
        bottom_row.addWidget(self._think_checkbox)
        bottom_row.addStretch(1)
        bottom_row.addWidget(self._send_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        layout.addLayout(top_row)
        layout.addWidget(self._view, 1)
        layout.addWidget(self._question_field)
        layout.addLayout(bottom_row)

        self._scope_field.addItem("This paper", (SCOPE_PAPER, None))
        self._scope_field.addItem("Whole library", (SCOPE_LIBRARY, None))
        self._scope_field.setCurrentIndex(1)
        self._fill_model_field([])

    # -------------------------------------------------------------- what to ask about

    def set_paper(self, paper: Optional[Paper]) -> None:
        """The paper "This paper" stands for: the one open in the viewer."""
        self._paper = paper
        self._scope_field.setItemText(
            0, f"This paper: {paper.title or 'Untitled'}" if paper else "This paper (none open)"
        )

    def set_collections(self, collections: Sequence[Collection]) -> None:
        current = self._scope_field.currentData()
        while self._scope_field.count() > 2:
            self._scope_field.removeItem(2)
        for collection in collections:
            self._scope_field.addItem(
                f"Collection: {collection.name}", (SCOPE_COLLECTION, collection.collection_id)
            )
        for index in range(self._scope_field.count()):
            if self._scope_field.itemData(index) == current:
                self._scope_field.setCurrentIndex(index)
                return
        self._scope_field.setCurrentIndex(1)  # the chosen collection was deleted

    def _current_scope(self) -> Optional[ChatScope]:
        kind, item_id = self._scope_field.currentData()
        if kind == SCOPE_PAPER:
            if self._paper is None:
                return None
            item_id = self._paper.paper_id
        return ChatScope(kind, item_id)

    # --------------------------------------------------------------------- models

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh_models()

    def refresh_models(self) -> None:
        if self._model_worker is not None:
            return
        self._model_worker = ModelListWorker(self)
        self._model_worker.models_listed.connect(self._fill_model_field)
        self._model_worker.finished.connect(self._on_model_worker_finished)
        self._model_worker.start()

    def _on_model_worker_finished(self) -> None:
        if self._model_worker is not None:
            self._model_worker.deleteLater()
            self._model_worker = None

    def _fill_model_field(self, models: Sequence[str]) -> None:
        self._model_field.clear()
        self._model_field.addItem("Automatic model", AUTOMATIC_MODEL)
        for name in models:
            self._model_field.addItem(name, name)
        if self._hermes is None and self._offered_hermes is not None and find_hermes():
            self._hermes = self._offered_hermes  # installed since the window opened
        if self._hermes is not None:
            self._model_field.addItem(HERMES_LABEL, HERMES_CHOICE)
        index = self._model_field.findData(self._preferred_model)
        self._model_field.setCurrentIndex(max(index, 0))

    def _on_model_chosen(self) -> None:
        if self._model_field.currentData() == HERMES_CHOICE and not self._confirm_hermes_setup():
            self._model_field.setCurrentIndex(
                max(self._model_field.findData(self._preferred_model), 0)
            )
            return
        self._preferred_model = self._model_field.currentData()
        self.model_changed.emit(self._preferred_model)

    def _confirm_hermes_setup(self) -> bool:
        if self._hermes is None or self._hermes.is_set_up:
            return True
        answer = QMessageBox.question(
            self,
            "Set Up Hermes",
            "Hermes will get its own private folder for ShodhKosha, separate from your normal "
            "Hermes, which is not changed. This downloads Hermes's components once and takes "
            "about 750 MB.\n\nHere it can only search and read your library: no terminal, "
            "files or web. It is slower than chatting with the model directly.\n\nSet it up "
            "with your first question?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Yes,
        )
        return answer == QMessageBox.StandardButton.Yes

    # ---------------------------------------------------------------------- chats

    def _reload_chat_list(self) -> None:
        self._chat_field.clear()
        self._chat_field.addItem("New chat", None)
        for chat in self._history.list_chats():
            self._chat_field.addItem(chat.title, chat)
            if self._chat is not None and chat.chat_id == self._chat.chat_id:
                self._chat_field.setCurrentIndex(self._chat_field.count() - 1)
        self._delete_button.setEnabled(self._chat is not None)

    def start_new_chat(self) -> None:
        self.stop_answer()
        self._chat = None
        self._messages = []
        self._reload_chat_list()
        self._redraw()
        self._question_field.setFocus()

    def _open_selected_chat(self) -> None:
        chat = self._chat_field.currentData()
        if chat is None:
            self.start_new_chat()
            return
        self.stop_answer()
        self._chat = chat
        self._messages = self._history.list_messages(chat.chat_id)
        self._reload_chat_list()
        self._redraw()

    def _delete_chat(self) -> None:
        if self._chat is None:
            return
        answer = QMessageBox.question(
            self, "Delete Chat", f"Delete the chat \u201c{self._chat.title}\u201d?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Yes:
            chat_id = self._chat.chat_id
            self.start_new_chat()  # stops, and stores, an answer still being written
            self._history.delete_chat(chat_id)
            self._reload_chat_list()

    # ----------------------------------------------------------- asking and answering

    @property
    def is_answering(self) -> bool:
        return self._worker is not None

    def _on_send_clicked(self) -> None:
        if self.is_answering:
            self.stop_answer()
        else:
            self.send_question()

    def send_question(self) -> None:
        question = self._question_field.toPlainText().strip()
        if not question or self.is_answering:
            return
        scope = self._current_scope()
        if scope is None:
            self.status_message.emit("Open a paper first, or ask about the whole library.")
            return
        previous = next((m.content for m in reversed(self._messages) if m.role == "user"), "")
        words = search_words(question, previous)
        uses_hermes = self._model_field.currentData() == HERMES_CHOICE and self._hermes is not None
        try:
            sources = self._retriever.find_sources(
                scope, words, HERMES_CONTEXT_CHARACTERS if uses_hermes else CONTEXT_CHARACTERS
            )
            overview = self._retriever.overview(scope, words, with_ids=uses_hermes)
        except RecordNotFoundError:
            self.status_message.emit("That paper is no longer in the library.")
            return
        if scope.kind == SCOPE_PAPER and not sources:
            self.status_message.emit(
                "This paper has no readable text yet. A scanned PDF needs Tesseract OCR first."
            )
            return

        request = ChatRequest(
            question=question,
            sources=sources,
            overview=overview,
            history=[ChatTurn(message.role, message.content) for message in self._messages],
            model_name=self._model_field.currentData() or AUTOMATIC_MODEL,
            think=self._think_checkbox.isChecked(),
        )
        if self._chat is None:
            self._chat = self._history.create_chat(question)
            self._messages = []
        self._add_message(ChatMessage("user", question, self._scope_field.currentText()))
        self._reload_chat_list()
        self._question_field.clear()

        self._answer = ""
        self._answer_sources = sources
        self._answer_note = self._model_field.currentText()
        count = len(sources)
        self._status = f"Reading {count} page{'' if count == 1 else 's'}\u2026"
        if uses_hermes:
            hermes = self._hermes
            self._status = "Starting Hermes\u2026"
            self._start_worker(lambda: hermes.stream(request, scope), hermes.cancel)
        else:
            self._start_worker(lambda: stream_answer(request))

    def _start_worker(
        self,
        answer: Callable[[], Iterator[tuple[str, Any]]],
        on_stop: Callable[[], None] = lambda: None,
    ) -> None:
        worker = ChatWorker(answer, on_stop, self)
        worker.answer_restarted.connect(self._on_answer_restarted)
        worker.sources_found.connect(self._on_sources_found)
        worker.text_received.connect(self._on_text_received)
        worker.status_changed.connect(self._on_status_changed)
        worker.answer_finished.connect(self._on_answer_finished)
        worker.answer_failed.connect(self._on_answer_failed)
        self._worker = worker
        self._send_button.setText("Stop")
        self._redraw()
        worker.start()

    def _add_message(self, message: ChatMessage) -> None:
        self._messages.append(message)
        if self._chat is not None:
            self._history.add_message(self._chat.chat_id, message)

    def _on_text_received(self, text: str) -> None:
        if self.sender() is not self._worker:
            return  # from an answer that was stopped
        self._answer += text
        self._status = ""
        self._schedule_redraw()

    def _on_answer_restarted(self) -> None:
        if self.sender() is self._worker:
            self._answer = ""

    def _on_sources_found(self, sources: Sequence[Source]) -> None:
        if self.sender() is self._worker:
            self._answer_sources = sources

    def _on_status_changed(self, text: str) -> None:
        if self.sender() is not self._worker:
            return  # from an answer that was stopped
        if text != self._status:
            self._status = text
            self._schedule_redraw()

    def _on_answer_finished(self) -> None:
        if self.sender() is not self._worker:
            return  # from an answer that was stopped
        if not self._answer.strip():
            self._on_answer_failed("The AI gave an empty answer. Try asking again.")
            return
        self._finish_answer(self._answer_note)

    def _on_answer_failed(self, message: str) -> None:
        if self.sender() is not self._worker:
            return  # from an answer that was stopped
        self._finish_answer(f"{self._answer_note} \u00b7 incomplete")
        self._status = message
        self._redraw()
        self.status_message.emit(message)

    def _finish_answer(self, note: str) -> None:
        """Keep what was written, if anything, and get ready for the next question."""
        worker, self._worker = self._worker, None
        if worker is not None:
            for signal in (
                worker.text_received, worker.status_changed,
                worker.answer_finished, worker.answer_failed,
                worker.answer_restarted, worker.sources_found,
            ):
                signal.disconnect()
            # The thread may still be waiting for the model; keep it until it ends.
            self._abandoned_workers.add(worker)
            worker.finished.connect(lambda: self._release_worker(worker))
            if worker.isFinished():
                self._release_worker(worker)
        answer = page_tags_to_citations(self._answer, self._answer_sources).strip()
        if answer:
            if not cites_a_page(answer, self._answer_sources):
                note += f" \u00b7 {_UNCITED_NOTE}"
            self._add_message(ChatMessage("assistant", answer, note, tuple(self._answer_sources)))
        self._answer = ""
        self._status = ""
        self._send_button.setText("Send")
        self._redraw()

    def _release_worker(self, worker: ChatWorker) -> None:
        if worker in self._abandoned_workers:
            self._abandoned_workers.discard(worker)
            worker.deleteLater()

    def stop_answer(self) -> None:
        if self._worker is not None:
            self._worker.stop()
            self._finish_answer(f"{self._answer_note} \u00b7 {_STOPPED_NOTE}")

    def finish_background_work(self) -> None:
        """Call before the window closes."""
        self.stop_answer()
        self._redraw_timer.stop()
        threads: list[QThread] = list(self._abandoned_workers)
        if self._model_worker is not None:
            threads.append(self._model_worker)
        for thread in threads:
            if thread.isRunning() and not thread.wait(1500):
                thread.terminate()
                thread.wait(1500)
        if self._hermes is not None:
            self._hermes.close()
        self._history.close()

    # -------------------------------------------------------------------- display

    def _schedule_redraw(self) -> None:
        if not self._redraw_timer.isActive():
            self._redraw_timer.start()

    def _redraw(self) -> None:
        scroll_bar = self._view.verticalScrollBar()
        position = scroll_bar.value()
        is_at_end = position >= scroll_bar.maximum() - 4
        document = self._view.document()
        document.clear()
        cursor = QTextCursor(document)
        messages = list(self._messages)
        if self._answer:
            messages.append(
                ChatMessage(
                    "assistant",
                    page_tags_to_citations(self._answer, self._answer_sources),
                    self._answer_note,
                    self._answer_sources,
                )
            )
        for message in messages:
            self._insert_message(cursor, message)
        if self._status:
            self._insert_block(cursor, html.escape(self._status), "color: gray; font-style: italic")
        elif not messages:
            self._insert_block(
                cursor,
                "Ask a question about the open paper, a collection or your whole library. "
                "Answers link to the pages they come from. Nothing leaves this computer.",
                "color: gray",
            )
        scroll_bar.setValue(scroll_bar.maximum() if is_at_end or self._status else position)

    @staticmethod
    def _insert_block(cursor: QTextCursor, escaped_html: str, style: str) -> None:
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertHtml(f'<p><span style="{style}">{escaped_html}</span></p>')
        cursor.insertBlock()

    def _insert_message(self, cursor: QTextCursor, message: ChatMessage) -> None:
        speaker = "You" if message.role == "user" else "AI"
        note = f" \u00b7 {message.note}" if message.note else ""
        self._insert_block(cursor, html.escape(speaker + note), "color: gray; font-weight: 600")
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.setCharFormat(QTextCharFormat())
        if message.role == "user":
            cursor.insertText(message.content)
        else:
            cursor.insertMarkdown(
                link_citations(message.content, message.sources),
                QTextDocument.MarkdownFeature.MarkdownNoHTML
                | QTextDocument.MarkdownFeature.MarkdownDialectGitHub,
            )
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertBlock()
        cursor.insertBlock()

    def _on_link_clicked(self, url: QUrl) -> None:
        if url.scheme() == "cite":
            paper_id, _, page_number = url.path().partition("/")
            if paper_id.isdigit() and page_number.isdigit():
                self.page_requested.emit(int(paper_id), int(page_number))
                return
        self.status_message.emit("Links in answers are not opened.")
