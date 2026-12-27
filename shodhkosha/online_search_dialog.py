"""Window for finding papers online and adding them to the library."""

from __future__ import annotations

import html
import tempfile
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from PyQt6.QtCore import QObject, Qt, QThread, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from shodhkosha.bibliography_import import latex_to_text
from shodhkosha.doi_lookup import BibliographicRecord, DoiLookupError
from shodhkosha.online_lookup import (
    SEARCH_SERVICES,
    complete_record,
    download_pdf,
    search_online,
)


class OnlineWorker(QThread):
    """Runs one function in the background and hands over what it returns."""

    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, function: Callable[[], Any], parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._function = function

    def run(self) -> None:
        try:
            result = self._function()
        except DoiLookupError as error:
            self.failed.emit(str(error))
        except Exception as error:  # never let a worker thread crash the application
            self.failed.emit(f"That did not work: {error}")
        else:
            self.succeeded.emit(result)


def prepare_records(
    records: Sequence[BibliographicRecord], with_pdf: bool, directory: Path
) -> tuple[list[tuple[BibliographicRecord, str]], list[str]]:
    """Complete each record and download its PDF. Returns (record, PDF path) pairs and
    what went wrong; a reference is still added when its PDF cannot be had."""
    prepared, problems = [], []
    for number, record in enumerate(records):
        pdf_path = ""
        if with_pdf and record.pdf_url:
            try:
                content = download_pdf(record)
                path = directory / f"{number}.pdf"
                path.write_bytes(content)
                pdf_path = str(path)
            except (DoiLookupError, OSError) as error:
                problems.append(f"{record.title}: {error}")
        prepared.append((complete_record(record), pdf_path))
    return prepared, problems


class OnlineSearchDialog(QDialog):
    """``is_in_library`` tells which results the user has already; ``add`` gets
    (record, PDF path or '') pairs and puts them in the library."""

    def __init__(
        self,
        is_in_library: Callable[[BibliographicRecord], bool],
        add: Callable[[list[tuple[BibliographicRecord, str]]], str],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Find Papers Online")
        self.resize(980, 640)
        self._is_in_library = is_in_library
        self._add = add
        self._records: list[BibliographicRecord] = []
        self._worker: Optional[OnlineWorker] = None
        self._temporary: Optional[tempfile.TemporaryDirectory] = None
        self.can_add = True

        self._query_field = QLineEdit(self)
        self._query_field.setPlaceholderText(
            "Words, an author, a title \u2013 or a DOI, arXiv number, PMID or ISBN"
        )
        self._query_field.returnPressed.connect(self.search)
        self._search_button = QPushButton("Search", self)
        self._search_button.setObjectName("primaryButton")
        self._search_button.setAutoDefault(False)
        self._search_button.clicked.connect(lambda _checked=False: self.search())
        top = QHBoxLayout()
        top.addWidget(self._query_field, 1)
        self._service_boxes = {}
        for name in SEARCH_SERVICES:
            box = QCheckBox(name, self)
            box.setChecked(True)
            self._service_boxes[name] = box
            top.addWidget(box)
        top.addWidget(self._search_button)

        self._table = QTableWidget(0, 5, self)
        self._table.setHorizontalHeaderLabels(["Title", "Authors", "Year", "Journal", "Found in"])
        self._table.verticalHeader().setVisible(False)
        self._table.setAlternatingRowColors(True)
        self._table.setWordWrap(False)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 170), (2, 64), (3, 170), (4, 130)):
            self._table.setColumnWidth(column, width)
        self._table.itemSelectionChanged.connect(self._on_selection_changed)
        self._details = QTextBrowser(self)
        self._details.setOpenLinks(False)
        splitter = QSplitter(Qt.Orientation.Vertical, self)
        splitter.addWidget(self._table)
        splitter.addWidget(self._details)
        splitter.setSizes([380, 180])

        self._status = QLabel(
            "The words you search for are sent to the services ticked above; nothing else is.", self
        )
        self._status.setWordWrap(True)
        self._web_button = QPushButton("Open Web Page", self)
        self._web_button.clicked.connect(lambda _checked=False: self._open_web_page())
        self._add_button = QPushButton("Add to Library", self)
        self._add_button.clicked.connect(lambda _checked=False: self.add_selected(False))
        self._add_pdf_button = QPushButton("Add with PDF", self)
        self._add_pdf_button.setToolTip("Also downloads the free PDF, which arXiv papers have")
        self._add_pdf_button.clicked.connect(lambda _checked=False: self.add_selected(True))
        for button in (self._web_button, self._add_button, self._add_pdf_button):
            button.setAutoDefault(False)
        bottom = QHBoxLayout()
        bottom.addWidget(self._status, 1)
        for button in (self._web_button, self._add_button, self._add_pdf_button):
            bottom.addWidget(button)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(splitter, 1)
        layout.addLayout(bottom)
        self._update_buttons()

    # ------------------------------------------------------------------- search

    @property
    def is_busy(self) -> bool:
        return self._worker is not None

    def _start(self, function: Callable[[], Any], on_success: Callable[[Any], None]) -> None:
        self._worker = OnlineWorker(function, self)
        self._worker.succeeded.connect(on_success)
        self._worker.failed.connect(self._status.setText)
        self._worker.finished.connect(self._on_worker_finished)
        self._update_buttons()
        self._worker.start()

    def _on_worker_finished(self) -> None:
        self._worker.deleteLater()
        self._worker = None
        self._update_buttons()

    def search(self) -> None:
        query = self._query_field.text().strip()
        services = [name for name, box in self._service_boxes.items() if box.isChecked()]
        if not query or self.is_busy:
            return
        if not services:
            self._status.setText("Tick at least one service.")
            return
        self._status.setText("Searching\u2026")
        self._start(lambda: search_online(query, services), self._show_results)

    def _show_results(self, outcome: tuple[list[BibliographicRecord], list[str]]) -> None:
        self._records, problems = outcome
        self._refresh_table()
        count = len(self._records)
        text = f"{count} result{'' if count == 1 else 's'}." if count else "Nothing was found."
        self._status.setText(" ".join([text, *problems]))
        if self._records:
            self._table.selectRow(0)

    def _refresh_table(self) -> None:
        self._table.setRowCount(len(self._records))
        for row, record in enumerate(self._records):
            source = record.source + (" \u00b7 PDF" if record.pdf_url else "")
            if self._is_in_library(record):
                source = "\u2713 in library"
            authors = ", ".join(name.strip("{}") for name in record.authors[:3])
            if len(record.authors) > 3:
                authors = f"{record.authors[0].strip('{}')} et al."
            texts = (record.title, authors, str(record.publication_year or ""), record.journal, source)
            for column, text in enumerate(texts):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self._table.setItem(row, column, item)

    def _selected_records(self) -> list[BibliographicRecord]:
        rows = sorted({index.row() for index in self._table.selectionModel().selectedRows()})
        return [self._records[row] for row in rows if row < len(self._records)]

    def _on_selection_changed(self) -> None:
        records = self._selected_records()
        self._details.clear()
        if records:
            record = records[0]
            where = " ".join(
                part for part in (record.journal, record.volume, str(record.publication_year or ""))
                if part
            )
            authors = ", ".join(name.strip("{}") for name in record.authors)
            abstract = latex_to_text(record.extra_fields.get("abstract", ""))
            self._details.setHtml(
                f"<p><b>{html.escape(record.title)}</b><br>{html.escape(authors)}<br>"
                f"{html.escape(where)} {html.escape(record.doi)}</p>"
                f"<p>{html.escape(abstract or 'No abstract is available here.')}</p>"
            )
        self._update_buttons()

    def _update_buttons(self) -> None:
        records = self._selected_records()
        self._search_button.setEnabled(not self.is_busy)
        self._web_button.setEnabled(bool(records))
        can_add = bool(records) and not self.is_busy and self.can_add
        self._add_button.setEnabled(can_add)
        self._add_pdf_button.setEnabled(can_add and any(record.pdf_url for record in records))

    # ------------------------------------------------------------------ actions

    def _open_web_page(self) -> None:
        for record in self._selected_records()[:1]:
            address = f"https://doi.org/{record.doi}" if record.doi else record.extra_fields.get("url", "")
            if address.startswith("https://"):
                QDesktopServices.openUrl(QUrl(address))

    def add_selected(self, with_pdf: bool) -> None:
        records = self._selected_records()
        if not records or self.is_busy or not self.can_add:
            return
        self._temporary = tempfile.TemporaryDirectory(prefix="shodhkosha-")
        directory = Path(self._temporary.name)
        self._status.setText("Downloading the PDF\u2026" if with_pdf else "Fetching the details\u2026")
        self._start(lambda: prepare_records(records, with_pdf, directory), self._on_prepared)

    def _on_prepared(self, outcome: tuple[list, list[str]]) -> None:
        prepared, problems = outcome
        try:
            message = self._add(prepared)
        finally:
            self._temporary.cleanup()
            self._temporary = None
        self._status.setText(" ".join([message, *problems]))
        self._refresh_table()

    def finish_background_work(self) -> None:
        """Call before the main window closes."""
        worker = self._worker
        if worker is not None:
            for signal in (worker.succeeded, worker.failed, worker.finished):
                signal.disconnect()
            if not worker.wait(1500):
                worker.terminate()
                worker.wait(1500)
            self._worker = None
        if self._temporary is not None:
            self._temporary.cleanup()
            self._temporary = None
