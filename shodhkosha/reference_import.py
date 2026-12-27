"""Put references read from a .bib or .ris file into the library.

A reference already in the library is not added twice: its empty fields are filled
in instead, and nothing the user has is replaced.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Sequence

from shodhkosha.bibliography_import import ImportedReference
from shodhkosha.bibtex_formatter import bibtex_key, make_unique_key
from shodhkosha.citation_keys import normalize_citation_key
from shodhkosha.doi_lookup import BibliographicRecord
from shodhkosha.library_check import title_key
from shodhkosha.library_database import LibraryDatabase, Paper
from shodhkosha.library_storage import LibraryStorage, LibraryStorageError

_MINIMUM_TITLE_KEY_LENGTH = 20
_DETAIL_FIELDS = (
    "title", "authors", "publication_year", "journal", "volume", "issue", "pages",
    "publisher", "doi", "entry_type",
)


@dataclass
class ImportReport:
    added_ids: list[int] = field(default_factory=list)
    completed_ids: list[int] = field(default_factory=list)  # had fields filled in
    unchanged_ids: list[int] = field(default_factory=list)
    attached_ids: list[int] = field(default_factory=list)  # got a PDF
    changed_keys: list[tuple[str, str]] = field(default_factory=list)  # wanted, given
    file_problems: list[str] = field(default_factory=list)

    @property
    def paper_ids(self) -> list[int]:
        return list(dict.fromkeys(self.added_ids + self.completed_ids + self.unchanged_ids))


def reference_from_record(record: BibliographicRecord, pdf_path: str = "") -> ImportedReference:
    """A search result in the form :func:`import_references` takes."""
    return ImportedReference(
        entry_type=record.entry_type,
        title=record.title,
        authors=list(record.authors),
        publication_year=record.publication_year,
        journal=record.journal,
        volume=record.volume,
        issue=record.issue,
        pages=record.pages,
        publisher=record.publisher,
        doi=record.doi,
        extra_fields=dict(record.extra_fields),
        file_names=[pdf_path] if pdf_path else [],
    )


class LibraryIndex:
    """Finds a reference in the library without reading the library each time."""

    def __init__(self, papers: Sequence[Paper]) -> None:
        self._by_doi: dict[str, Paper] = {}
        self._by_title: dict[str, Paper] = {}
        self._by_key: dict[str, Paper] = {}
        for paper in reversed(papers):
            self.add(paper)

    def add(self, paper: Paper) -> None:
        if paper.doi.strip():
            self._by_doi[paper.doi.strip().casefold()] = paper
        if len(title_key(paper.title)) >= _MINIMUM_TITLE_KEY_LENGTH:
            self._by_title[title_key(paper.title)] = paper
        if paper.citation_key:
            self._by_key[paper.citation_key.casefold()] = paper

    def find(self, reference: ImportedReference) -> Optional[Paper]:
        doi = reference.doi.strip().casefold()
        if doi and doi in self._by_doi:
            return self._by_doi[doi]
        key = title_key(reference.title)
        for paper in (
            self._by_title.get(key),
            # Short titles, such as "Editorial", only count together with the same key.
            self._by_key.get(reference.citation_key.casefold()),
        ):
            if paper is None or not key or title_key(paper.title) != key:
                continue
            # A preprint and its published version have different DOIs: two references.
            if doi and paper.doi.strip() and paper.doi.strip().casefold() != doi:
                continue
            return paper
        return None


def import_references(
    database: LibraryDatabase,
    storage: LibraryStorage,
    references: Sequence[ImportedReference],
    on_progress: Callable[[int], bool] = lambda _number: True,
) -> ImportReport:
    """``on_progress`` gets the number of references done; return False to stop."""
    report = ImportReport()
    index = LibraryIndex(database.search_papers())
    used_keys = {key.casefold() for key in database.list_citation_keys()}

    def give_key(paper: Paper, wanted: str) -> Paper:
        try:
            wanted = normalize_citation_key(wanted)
        except ValueError:
            pass  # LaTeX could not use it; a new one is made below
        else:
            if not wanted:
                return paper
            if wanted.casefold() not in used_keys:
                used_keys.add(wanted.casefold())
                database.set_citation_key(paper.paper_id, wanted)
                return database.get_paper(paper.paper_id)
        key = make_unique_key(bibtex_key(paper), used_keys)
        used_keys.add(key.casefold())
        database.set_citation_key(paper.paper_id, key)
        report.changed_keys.append((wanted, key))
        return database.get_paper(paper.paper_id)

    for number, reference in enumerate(references):
        if not on_progress(number):
            break
        details = {name: getattr(reference, name) for name in _DETAIL_FIELDS}
        paper = index.find(reference)
        if paper is None:
            with database.transaction():
                paper = database.add_paper(
                    None, None, **details, extra_fields=reference.extra_fields
                )
                paper = give_key(paper, reference.citation_key)
                if reference.rating:
                    database.set_rating([paper.paper_id], reference.rating)
                if reference.priority:
                    database.set_priority([paper.paper_id], reference.priority)
                if reference.reading_status:
                    database.set_reading_status([paper.paper_id], reference.reading_status)
            report.added_ids.append(paper.paper_id)
        else:
            changes = {
                name: value for name, value in details.items() if value and not getattr(paper, name)
            }
            extras = {**reference.extra_fields, **paper.extra_fields}
            if extras != dict(paper.extra_fields):
                changes["extra_fields"] = extras
            with database.transaction():
                if changes:
                    paper = database.update_paper_metadata(paper.paper_id, **changes)
                if not paper.citation_key and reference.citation_key:
                    paper = give_key(paper, reference.citation_key)
                    changes["citation_key"] = paper.citation_key
            (report.completed_ids if changes else report.unchanged_ids).append(paper.paper_id)
        if reference.file_names and not paper.has_pdf:
            paper = _attach_first_file(database, storage, paper, reference.file_names, report)
        index.add(paper)
    return report


def _attach_first_file(
    database: LibraryDatabase,
    storage: LibraryStorage,
    paper: Paper,
    file_names: Sequence[str],
    report: ImportReport,
) -> Paper:
    existing = [name for name in file_names if Path(name).is_file()]
    if not existing:
        report.file_problems.append(f"Not found: {Path(file_names[0]).name}")
        return paper
    try:
        paper = storage.attach_pdf(paper, existing[0], database)
    except LibraryStorageError as error:
        report.file_problems.append(f"{Path(existing[0]).name}: {error}")
    else:
        report.attached_ids.append(paper.paper_id)
    return paper
