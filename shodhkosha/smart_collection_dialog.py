"""Form for the rules of a smart collection."""

from __future__ import annotations

from typing import Callable, Optional, Sequence

from PyQt6.QtGui import QIntValidator
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from shodhkosha.library_database import PaperFilter

STATUS_LABELS = {"": "Not set", "to_read": "To read", "reading": "Reading", "read": "Read"}
PRIORITY_LABELS = {0: "Not set", 1: "High", 2: "Medium", 3: "Low"}


class SmartCollectionDialog(QDialog):
    """``count`` tells how many references match, shown while the rules are edited."""

    def __init__(
        self,
        count: Callable[[PaperFilter], int],
        tag_names: Sequence[str],
        name: str = "",
        criteria: PaperFilter = PaperFilter(),
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Smart Collection")
        self.setMinimumWidth(460)
        self._count = count

        self._name_field = QLineEdit(name, self)
        self._words_field = QLineEdit(criteria.search_text, self)
        self._words_field.setPlaceholderText("Every word must occur, in the details or the PDF")
        self._author_field = QLineEdit(criteria.author, self)
        self._tags_field = QLineEdit(", ".join(criteria.tag_names), self)
        self._tags_field.setPlaceholderText("Separate with commas; all of them must be there")
        self._tags_field.setToolTip(", ".join(tag_names))
        year_validator = QIntValidator(1000, 2999, self)
        self._year_from_field = QLineEdit(str(criteria.year_from or ""), self)
        self._year_to_field = QLineEdit(str(criteria.year_to or ""), self)
        for field in (self._year_from_field, self._year_to_field):
            field.setValidator(year_validator)
        years = QHBoxLayout()
        years.addWidget(self._year_from_field)
        years.addWidget(QLabel("to", self))
        years.addWidget(self._year_to_field)

        def choice(options, current) -> QComboBox:
            box = QComboBox(self)
            box.addItem("Any", None)
            for value, label in options:
                box.addItem(label, value)
            box.setCurrentIndex(max(box.findData(current), 0) if current is not None else 0)
            box.currentIndexChanged.connect(lambda _index: self._update_count())
            return box

        self._status_box = choice(STATUS_LABELS.items(), criteria.reading_status)
        self._priority_box = choice(PRIORITY_LABELS.items(), criteria.priority)
        self._rating_box = choice(
            [(n, f"{'\u2605' * n}{' or more' if n < 5 else ''}") for n in range(1, 6)],
            criteria.minimum_rating or None,
        )
        self._pdf_box = choice([(True, "With a PDF"), (False, "Without a PDF")], criteria.has_pdf)
        self._verified_box = choice(
            [(True, "Verified"), (False, "Not verified yet")], criteria.is_verified
        )
        self._added_box = choice(
            [(7, "In the last week"), (30, "In the last month"), (365, "In the last year")],
            criteria.added_within_days,
        )
        # Rules this form does not show are kept as they are.
        self._other_rules = {
            "folder_id": criteria.folder_id,
            "unfiled_only": criteria.unfiled_only,
            "tag_id": criteria.tag_id,
            "collection_id": criteria.collection_id,
        }

        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        for label, widget in (
            ("Name", self._name_field), ("Contains", self._words_field),
            ("Author", self._author_field), ("Tags", self._tags_field), ("Year", years),
            ("Reading status", self._status_box), ("Priority", self._priority_box),
            ("Stars", self._rating_box), ("PDF", self._pdf_box),
            ("Details", self._verified_box), ("Added", self._added_box),
        ):
            form.addRow(label, widget)
        self._count_label = QLabel(self)
        self._count_label.setObjectName("mutedLabel")
        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel, self
        )
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self._count_label)
        layout.addWidget(self._buttons)
        for field in (
            self._name_field, self._words_field, self._author_field, self._tags_field,
            self._year_from_field, self._year_to_field,
        ):
            field.textChanged.connect(lambda _text: self._update_count())
        self._update_count()

    @property
    def name(self) -> str:
        return " ".join(self._name_field.text().split())

    def criteria(self) -> PaperFilter:
        def year(field: QLineEdit) -> Optional[int]:
            return int(field.text()) if len(field.text()) == 4 else None

        return PaperFilter(
            search_text=self._words_field.text().strip(),
            author=self._author_field.text().strip(),
            tag_names=tuple(
                " ".join(part.split()) for part in self._tags_field.text().split(",") if part.strip()
            ),
            year_from=year(self._year_from_field),
            year_to=year(self._year_to_field),
            reading_status=self._status_box.currentData(),
            priority=self._priority_box.currentData(),
            minimum_rating=self._rating_box.currentData() or 0,
            has_pdf=self._pdf_box.currentData(),
            is_verified=self._verified_box.currentData(),
            added_within_days=self._added_box.currentData(),
            **self._other_rules,
        )

    def _update_count(self) -> None:
        criteria = self.criteria()
        has_rules = criteria != PaperFilter()
        if has_rules:
            count = self._count(criteria)
            self._count_label.setText(
                f"{count} reference{' matches' if count == 1 else 's match'} now."
            )
        else:
            self._count_label.setText("Set at least one rule.")
        self._buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(
            has_rules and bool(self.name)
        )
