"""Windows for merging duplicate references and for reviewing incomplete ones."""

from __future__ import annotations

from typing import Callable, Optional, Sequence

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shodhkosha.library_check import Problem
from shodhkosha.library_database import Paper

# (row label, Paper attribute); the PDF row decides which record is kept.
_ROWS = (
    ("PDF", ""), ("Title", "title"), ("Authors", "authors"), ("Year", "publication_year"),
    ("Journal", "journal"), ("Volume", "volume"), ("Issue", "issue"), ("Pages", "pages"),
    ("Publisher", "publisher"), ("DOI", "doi"), ("Cite key", "citation_key"),
    ("Type", "entry_type"), ("Folder", "folder_id"), ("Summary", "summary"),
)


class MergeDuplicatesDialog(QDialog):
    """Goes through groups of likely duplicates one by one.

    ``merge`` is called with (kept paper id, other ids, chosen details) and returns
    whether it was done; ``keep_apart`` with the ids of a group that are different works.
    """

    def __init__(
        self,
        groups: Sequence[Sequence[Paper]],
        count_highlights: Callable[[int], int],
        merge: Callable[[int, list[int], dict], bool],
        keep_apart: Callable[[list[int]], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Merge Duplicates")
        self.resize(1000, 620)
        self._groups = [list(group) for group in groups]
        self._count_highlights = count_highlights
        self._merge = merge
        self._keep_apart = keep_apart
        self._chosen: list[int] = []  # the chosen column of each row

        self._list = QListWidget(self)
        self._list.setWordWrap(True)
        for group in self._groups:
            self._list.addItem(f"{group[0].title or 'Untitled'} ({len(group)})")
        self._table = QTableWidget(self)
        self._table.setRowCount(len(_ROWS))
        self._table.setVerticalHeaderLabels([label for label, _ in _ROWS])
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._table.cellClicked.connect(self._choose)
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(self._list)
        splitter.addWidget(self._table)
        splitter.setSizes([260, 740])

        hint = QLabel(
            "Click the value to keep in each row. Tags, collections and other fields of all of "
            "them are kept. The PDF row decides which PDF, with its highlights, stays; the other "
            "PDFs go to the computer's trash.",
            self,
        )
        hint.setWordWrap(True)
        self._apart_button = QPushButton("Not Duplicates", self)
        self._apart_button.clicked.connect(lambda _checked=False: self._on_keep_apart())
        self._merge_button = QPushButton("Merge", self)
        self._merge_button.setObjectName("primaryButton")
        self._merge_button.clicked.connect(lambda _checked=False: self._on_merge())
        close_button = QPushButton("Close", self)
        close_button.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        buttons.addWidget(close_button)
        buttons.addStretch(1)
        buttons.addWidget(self._apart_button)
        buttons.addWidget(self._merge_button)
        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addWidget(splitter, 1)
        layout.addLayout(buttons)

        self._list.currentRowChanged.connect(lambda _row: self._show_group())
        self._list.setCurrentRow(0)

    def _group(self) -> list[Paper]:
        row = self._list.currentRow()
        return self._groups[row] if 0 <= row < len(self._groups) else []

    def _cell_text(self, paper: Paper, attribute: str) -> str:
        if not attribute:
            if not paper.has_pdf:
                return "No PDF"
            count = self._count_highlights(paper.paper_id)
            return f"PDF, {count} highlight{'' if count == 1 else 's'} or notes"
        if attribute == "folder_id":
            return paper.folder_name or ""
        value = getattr(paper, attribute)
        return "; ".join(value) if attribute == "authors" else str(value or "")

    def _show_group(self) -> None:
        group = self._group()
        self._merge_button.setEnabled(bool(group))
        self._apart_button.setEnabled(bool(group))
        self._table.setColumnCount(len(group))
        self._table.setHorizontalHeaderLabels(
            [f"Added {p.date_added[:10]}" + (" \u2713" if p.metadata_verified else "") for p in group]
        )
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._chosen = []
        if not group:
            return
        details = [attribute for _, attribute in _ROWS if attribute]
        # Best first: the record whose highlights would be missed, then the most complete.
        order = sorted(
            range(len(group)),
            key=lambda column: (
                group[column].has_pdf,
                self._count_highlights(group[column].paper_id),
                group[column].metadata_verified,
                sum(1 for attribute in details if getattr(group[column], attribute)),
            ),
            reverse=True,
        )
        by_details = sorted(order, key=lambda column: not group[column].metadata_verified)
        for row, (_label, attribute) in enumerate(_ROWS):
            for column, paper in enumerate(group):
                item = QTableWidgetItem(self._cell_text(paper, attribute))
                item.setToolTip(item.text())
                self._table.setItem(row, column, item)
            candidates = by_details if attribute else order
            self._chosen.append(
                next(
                    (c for c in candidates if not attribute or getattr(group[c], attribute)),
                    candidates[0],
                )
            )
        self._mark_chosen()

    def _choose(self, row: int, column: int) -> None:
        self._chosen[row] = column
        self._mark_chosen()

    def _mark_chosen(self) -> None:
        for row, chosen in enumerate(self._chosen):
            for column in range(self._table.columnCount()):
                item = self._table.item(row, column)
                is_chosen = column == chosen
                item.setBackground(
                    self.palette().highlight() if is_chosen else self.palette().base()
                )
                item.setForeground(
                    self.palette().highlightedText() if is_chosen else self.palette().text()
                )

    def _on_merge(self) -> None:
        group = self._group()
        if not group:
            return
        kept = group[self._chosen[0]]
        changes = {
            attribute: getattr(group[column], attribute)
            for (_label, attribute), column in zip(_ROWS, self._chosen)
            if attribute
        }
        changes["metadata_verified"] = group[self._chosen[1]].metadata_verified
        others = [paper.paper_id for paper in group if paper is not kept]
        if self._merge(kept.paper_id, others, changes):
            self._remove_current_group()

    def _on_keep_apart(self) -> None:
        self._keep_apart([paper.paper_id for paper in self._group()])
        self._remove_current_group()

    def _remove_current_group(self) -> None:
        row = self._list.currentRow()
        self._list.blockSignals(True)
        del self._groups[row]
        self._list.takeItem(row)
        self._list.blockSignals(False)
        if self._groups:
            self._show_group()
        else:
            self.accept()


class ReferenceProblemsDialog(QDialog):
    """Lists what is missing or odd; double-clicking opens the reference."""

    paper_requested = pyqtSignal(int)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Check References")
        self.resize(760, 520)
        self._label = QLabel(self)
        self._table = QTableWidget(0, 2, self)
        self._table.setHorizontalHeaderLabels(["Reference", "To check"])
        self._table.verticalHeader().setVisible(False)
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.cellDoubleClicked.connect(lambda row, _column: self._open(row))
        close_button = QPushButton("Close", self)
        close_button.clicked.connect(self.close)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(close_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self._label)
        layout.addWidget(self._table, 1)
        layout.addLayout(buttons)

    def set_problems(self, problems: Sequence[Problem]) -> None:
        references = len({problem.paper_id for problem in problems})
        self._label.setText(
            f"{references} reference{'' if references == 1 else 's'} to look at. Double-click one "
            "to open it."
            if problems else "No problems found."
        )
        self._table.setRowCount(len(problems))
        for row, problem in enumerate(problems):
            for column, text in enumerate((problem.title or "Untitled", problem.message)):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                item.setData(Qt.ItemDataRole.UserRole, problem.paper_id)
                self._table.setItem(row, column, item)

    def _open(self, row: int) -> None:
        self.paper_requested.emit(self._table.item(row, 0).data(Qt.ItemDataRole.UserRole))
