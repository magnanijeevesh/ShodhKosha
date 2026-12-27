"""Window that shows references in a citation style, ready to copy."""

from __future__ import annotations

from typing import Optional, Sequence

from PyQt6.QtCore import QMimeData, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from shodhkosha.citation_styles import (
    STYLES,
    bibliography_html,
    bibliography_text,
    in_text_citation,
    style_named,
)
from shodhkosha.library_database import Paper


class CitationDialog(QDialog):
    style_chosen = pyqtSignal(str)

    def __init__(
        self, papers: Sequence[Paper], style_name: str = "", parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Formatted Citations")
        self.resize(720, 460)
        self._papers = list(papers)
        self._style_box = QComboBox(self)
        self._style_box.addItems([style.name for style in STYLES])
        self._style_box.setCurrentText(style_named(style_name).name)
        self._style_box.currentTextChanged.connect(self._on_style_changed)
        self._view = QTextBrowser(self)
        self._view.setOpenLinks(False)
        self._note = QLabel(self)
        self._note.setObjectName("mutedLabel")
        self._note.setWordWrap(True)
        self._in_text_button = QPushButton("Copy In-Text Citation", self)
        self._in_text_button.clicked.connect(lambda _checked=False: self.copy_in_text())
        copy_button = QPushButton("Copy References", self)
        copy_button.setObjectName("primaryButton")
        copy_button.clicked.connect(lambda _checked=False: self.copy_references())
        top = QHBoxLayout()
        top.addWidget(QLabel("Style", self))
        top.addWidget(self._style_box)
        top.addStretch(1)
        bottom = QHBoxLayout()
        bottom.addWidget(self._note, 1)
        bottom.addWidget(self._in_text_button)
        bottom.addWidget(copy_button)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self._view, 1)
        layout.addLayout(bottom)
        self._show()

    def _style(self):
        return style_named(self._style_box.currentText())

    def _on_style_changed(self, name: str) -> None:
        self.style_chosen.emit(name)
        self._show()

    def _show(self) -> None:
        style = self._style()
        self._view.setHtml(bibliography_html(self._papers, style))
        in_text = in_text_citation(self._papers, style)
        self._in_text_button.setEnabled(bool(in_text))
        self._in_text_button.setToolTip(in_text or "This style cites by number")
        unverified = sum(1 for paper in self._papers if not paper.metadata_verified)
        self._note.setText(
            "Check capitals and journal abbreviations against your journal's rules."
            + (
                f" {unverified} of these {'has' if unverified == 1 else 'have'} details not "
                "marked as verified." if unverified else ""
            )
        )

    def copy_references(self) -> None:
        data = QMimeData()
        data.setText(bibliography_text(self._papers, self._style()))
        data.setHtml(bibliography_html(self._papers, self._style()))
        QApplication.clipboard().setMimeData(data)
        self._note.setText("Copied. Paste into Word, an e-mail or any editor.")

    def copy_in_text(self) -> None:
        QApplication.clipboard().setText(in_text_citation(self._papers, self._style()))
        self._note.setText("In-text citation copied.")
