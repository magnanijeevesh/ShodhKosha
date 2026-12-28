"""SQLite persistence layer for the ShodhKosha reference library.

This module owns the database schema and every read/write operation on it.
No other module should execute SQL directly.

Threading: a ``LibraryDatabase`` instance must only be used from the thread
that created it (the GUI thread). Background workers return their results
through Qt signals and the GUI thread performs the writes.

Sharing: the database uses SQLite's rollback journal (not WAL), so between
transactions the library is one self-contained file that OneDrive or Dropbox
can sync whole. A database opened with ``read_only=True`` (because someone
else holds the library lock) refuses every write with ReadOnlyLibraryError.

File paths of PDFs inside the library folder are stored relative to it, so
the same library works wherever each person's sync folder happens to be.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Iterable, Iterator, Mapping, Optional, Sequence, Union

SCHEMA_VERSION = 6

ANNOTATION_TYPES = ("highlight", "note", "text")
READING_STATUSES = ("", "to_read", "reading", "read")
MAXIMUM_RATING = 5
PRIORITIES = (0, 1, 2, 3)  # none, high, medium, low

_EDITABLE_PAPER_FIELDS = frozenset(
    {
        "title",
        "authors",
        "publication_year",
        "journal",
        "volume",
        "issue",
        "pages",
        "publisher",
        "doi",
        "summary",
        "metadata_verified",
        "entry_type",
        "extra_fields",
    }
)

_SCHEMA_SQL = """
CREATE TABLE folders (
    folder_id   INTEGER PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at  TEXT NOT NULL
);

CREATE TABLE papers (
    paper_id           INTEGER PRIMARY KEY,
    title              TEXT NOT NULL DEFAULT '',
    authors_json       TEXT NOT NULL DEFAULT '[]',
    publication_year   INTEGER,
    journal            TEXT NOT NULL DEFAULT '',
    volume             TEXT NOT NULL DEFAULT '',
    issue              TEXT NOT NULL DEFAULT '',
    pages              TEXT NOT NULL DEFAULT '',
    publisher          TEXT NOT NULL DEFAULT '',
    doi                TEXT NOT NULL DEFAULT '',
    summary            TEXT NOT NULL DEFAULT '',
    file_path          TEXT NOT NULL UNIQUE,
    file_hash          TEXT NOT NULL UNIQUE,
    folder_id          INTEGER REFERENCES folders(folder_id) ON DELETE SET NULL,
    metadata_verified  INTEGER NOT NULL DEFAULT 0,
    date_added         TEXT NOT NULL,
    date_modified      TEXT NOT NULL
);
CREATE INDEX index_papers_folder ON papers(folder_id);

CREATE TABLE tags (
    tag_id  INTEGER PRIMARY KEY,
    name    TEXT NOT NULL UNIQUE COLLATE NOCASE
);

CREATE TABLE paper_tags (
    paper_id  INTEGER NOT NULL REFERENCES papers(paper_id) ON DELETE CASCADE,
    tag_id    INTEGER NOT NULL REFERENCES tags(tag_id) ON DELETE CASCADE,
    PRIMARY KEY (paper_id, tag_id)
) WITHOUT ROWID;
CREATE INDEX index_paper_tags_tag ON paper_tags(tag_id);

CREATE TABLE annotations (
    annotation_id    INTEGER PRIMARY KEY,
    paper_id         INTEGER NOT NULL REFERENCES papers(paper_id) ON DELETE CASCADE,
    page_number      INTEGER NOT NULL,
    annotation_type  TEXT NOT NULL
                     CHECK (annotation_type IN ('highlight', 'note', 'text')),
    color            TEXT NOT NULL DEFAULT '',
    selected_text    TEXT NOT NULL DEFAULT '',
    note_text        TEXT NOT NULL DEFAULT '',
    created_at       TEXT NOT NULL
);
CREATE INDEX index_annotations_paper ON annotations(paper_id);

CREATE TABLE settings (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
) WITHOUT ROWID;

-- One row per paper (rowid = paper_id) holding everything the search bar matches.
CREATE VIRTUAL TABLE paper_search USING fts5(
    title, authors, publication_year, folder, tags, summary, annotations,
    tokenize = 'unicode61 remove_diacritics 2'
);
"""


# Version 2: text of every page (for full-text search) and study cards (now unused).
_SCHEMA_V2_SQL = """
ALTER TABLE papers ADD COLUMN text_indexed INTEGER NOT NULL DEFAULT 0;

CREATE VIRTUAL TABLE page_search USING fts5(
    page_text, paper_id UNINDEXED, page_number UNINDEXED, is_ocr UNINDEXED,
    tokenize = 'unicode61 remove_diacritics 2'
);

CREATE TABLE study_cards (
    card_id      INTEGER PRIMARY KEY,
    paper_id     INTEGER NOT NULL REFERENCES papers(paper_id) ON DELETE CASCADE,
    page_number  INTEGER NOT NULL,
    question     TEXT NOT NULL,
    answer       TEXT NOT NULL,
    created_at   TEXT NOT NULL
);
CREATE INDEX index_study_cards_paper ON study_cards(paper_id);
"""

# Version 3: collections, a nestable tree of hand-picked groups of papers
# (for example the references of one manuscript). A paper can be in many.
_SCHEMA_V3_SQL = """
CREATE TABLE collections (
    collection_id  INTEGER PRIMARY KEY,
    name           TEXT NOT NULL,
    parent_id      INTEGER REFERENCES collections(collection_id) ON DELETE CASCADE,
    created_at     TEXT NOT NULL
);
CREATE INDEX index_collections_parent ON collections(parent_id);

CREATE TABLE collection_items (
    collection_id  INTEGER NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    paper_id       INTEGER NOT NULL REFERENCES papers(paper_id) ON DELETE CASCADE,
    added_at       TEXT NOT NULL,
    PRIMARY KEY (collection_id, paper_id)
) WITHOUT ROWID;
CREATE INDEX index_collection_items_paper ON collection_items(paper_id);
"""

# Version 4: permanent citation keys, references without a PDF (file_path and
# file_hash may be NULL, which needs the table rebuilt), and Markdown copies.
# Must run with foreign keys off: dropping the old table would otherwise delete
# every tag, annotation and collection entry that points to it.
_SCHEMA_V4_SQL = """
CREATE TABLE papers_new (
    paper_id           INTEGER PRIMARY KEY,
    title              TEXT NOT NULL DEFAULT '',
    authors_json       TEXT NOT NULL DEFAULT '[]',
    publication_year   INTEGER,
    journal            TEXT NOT NULL DEFAULT '',
    volume             TEXT NOT NULL DEFAULT '',
    issue              TEXT NOT NULL DEFAULT '',
    pages              TEXT NOT NULL DEFAULT '',
    publisher          TEXT NOT NULL DEFAULT '',
    doi                TEXT NOT NULL DEFAULT '',
    summary            TEXT NOT NULL DEFAULT '',
    file_path          TEXT UNIQUE,
    file_hash          TEXT UNIQUE,
    folder_id          INTEGER REFERENCES folders(folder_id) ON DELETE SET NULL,
    metadata_verified  INTEGER NOT NULL DEFAULT 0,
    date_added         TEXT NOT NULL,
    date_modified      TEXT NOT NULL,
    text_indexed       INTEGER NOT NULL DEFAULT 0,
    citation_key       TEXT COLLATE NOCASE UNIQUE
);
INSERT INTO papers_new (
    paper_id, title, authors_json, publication_year, journal, volume, issue, pages,
    publisher, doi, summary, file_path, file_hash, folder_id, metadata_verified,
    date_added, date_modified, text_indexed
) SELECT
    paper_id, title, authors_json, publication_year, journal, volume, issue, pages,
    publisher, doi, summary, file_path, file_hash, folder_id, metadata_verified,
    date_added, date_modified, text_indexed
FROM papers;
DROP TABLE papers;
ALTER TABLE papers_new RENAME TO papers;
CREATE INDEX index_papers_folder ON papers(folder_id);

CREATE TABLE markdown_files (
    paper_id      INTEGER PRIMARY KEY REFERENCES papers(paper_id) ON DELETE CASCADE,
    file_path     TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL CHECK (status IN ('ready', 'needs_ocr', 'failed')),
    content_hash  TEXT NOT NULL DEFAULT '',
    page_count    INTEGER NOT NULL DEFAULT 0,
    message       TEXT NOT NULL DEFAULT ''
);
"""

# Version 5: long summaries, reading status and stars, BibTeX entry types with
# any further BibTeX fields, and smart collections (saved searches). The
# study_cards table of version 2 is no longer used, but its rows are kept.
_SCHEMA_V5_SQL = """
ALTER TABLE papers ADD COLUMN entry_type TEXT NOT NULL DEFAULT '';
ALTER TABLE papers ADD COLUMN extra_fields_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE papers ADD COLUMN reading_status TEXT NOT NULL DEFAULT ''
    CHECK (reading_status IN ('', 'to_read', 'reading', 'read'));
ALTER TABLE papers ADD COLUMN rating INTEGER NOT NULL DEFAULT 0
    CHECK (rating BETWEEN 0 AND 5);
ALTER TABLE papers ADD COLUMN priority INTEGER NOT NULL DEFAULT 0
    CHECK (priority BETWEEN 0 AND 3);

CREATE TABLE deep_summaries (
    paper_id    INTEGER PRIMARY KEY REFERENCES papers(paper_id) ON DELETE CASCADE,
    content     TEXT NOT NULL,
    model_name  TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);

CREATE TABLE smart_collections (
    smart_id       INTEGER PRIMARY KEY,
    name           TEXT NOT NULL UNIQUE COLLATE NOCASE,
    criteria_json  TEXT NOT NULL
);
"""

# One long summary per paper and language.
_SCHEMA_V6_SQL = """
CREATE TABLE deep_summaries_by_language (
    paper_id    INTEGER NOT NULL REFERENCES papers(paper_id) ON DELETE CASCADE,
    language    TEXT NOT NULL DEFAULT 'hinglish',
    content     TEXT NOT NULL,
    model_name  TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    PRIMARY KEY (paper_id, language)
);
INSERT INTO deep_summaries_by_language (paper_id, content, model_name, created_at)
    SELECT paper_id, content, model_name, created_at FROM deep_summaries;
DROP TABLE deep_summaries;
ALTER TABLE deep_summaries_by_language RENAME TO deep_summaries;
"""

# Applied in order; the key is the schema version each script upgrades from.
_MIGRATIONS = {
    0: _SCHEMA_SQL,
    1: _SCHEMA_V2_SQL,
    2: _SCHEMA_V3_SQL,
    3: _SCHEMA_V4_SQL,
    4: _SCHEMA_V5_SQL,
    5: _SCHEMA_V6_SQL,
}
_MINIMUM_TITLE_KEY_LENGTH = 20


class LibraryDatabaseError(Exception):
    """Base class for errors raised by this module."""


class DuplicateNameError(LibraryDatabaseError):
    """A folder or tag with the requested name already exists."""


class DuplicateCitationKeyError(LibraryDatabaseError):
    """Another reference already has this citation key."""


class DuplicatePaperError(LibraryDatabaseError):
    """The PDF being added is already in the library."""

    def __init__(self, existing_paper_id: int) -> None:
        super().__init__(f"Paper already exists in the library (id {existing_paper_id}).")
        self.existing_paper_id = existing_paper_id


class RecordNotFoundError(LibraryDatabaseError):
    """The requested record does not exist."""


class ReadOnlyLibraryError(LibraryDatabaseError):
    """The library is open read-only because someone else is editing it."""


class InvalidCollectionMoveError(LibraryDatabaseError):
    """A collection cannot be moved inside itself or one of its subcollections."""


@dataclass(frozen=True)
class Folder:
    folder_id: int
    name: str
    paper_count: int = 0


@dataclass(frozen=True)
class Collection:
    collection_id: int
    name: str
    parent_id: Optional[int] = None
    paper_count: int = 0  # papers directly in this collection


@dataclass(frozen=True)
class Tag:
    tag_id: int
    name: str
    paper_count: int = 0


@dataclass(frozen=True)
class Paper:
    paper_id: int
    title: str
    authors: list[str]
    publication_year: Optional[int]
    journal: str
    volume: str
    issue: str
    pages: str
    publisher: str
    doi: str
    summary: str
    file_path: str
    file_hash: str
    folder_id: Optional[int]
    folder_name: Optional[str]
    tags: list[str]
    metadata_verified: bool
    date_added: str
    date_modified: str
    citation_key: str = ""  # empty until one has been assigned
    entry_type: str = ""  # BibTeX type such as "inproceedings"; empty: worked out
    extra_fields: Mapping[str, str] = field(default_factory=dict)  # other BibTeX fields
    reading_status: str = ""  # one of READING_STATUSES
    rating: int = 0  # stars, 0 (none) to 5
    priority: int = 0  # one of PRIORITIES

    @property
    def has_pdf(self) -> bool:
        """False for a reference without a PDF; its ``file_path`` is empty."""
        return bool(self.file_path)


@dataclass(frozen=True)
class AnnotationDraft:
    """An annotation read from a PDF, not yet stored."""

    page_number: int
    annotation_type: str
    color: str = ""
    selected_text: str = ""
    note_text: str = ""


@dataclass(frozen=True)
class Annotation:
    annotation_id: int
    paper_id: int
    page_number: int
    annotation_type: str
    color: str
    selected_text: str
    note_text: str
    created_at: str


@dataclass(frozen=True)
class PageText:
    """The text of one page, either from the PDF or read from a scan by OCR."""

    page_number: int
    text: str
    is_ocr: bool = False


@dataclass(frozen=True)
class MarkdownFile:
    """The Markdown copy of a paper. ``content_hash`` is the file as ShodhKosha
    wrote it, so a copy the user has edited since can be recognised."""

    paper_id: int
    file_path: str
    status: str  # "ready", "needs_ocr" or "failed"
    content_hash: str = ""
    page_count: int = 0
    message: str = ""


@dataclass(frozen=True)
class PageHit:
    """One page of a paper that matches a search, with the matching excerpt."""

    page_number: int
    excerpt: str
    is_ocr: bool


@dataclass(frozen=True)
class DeepSummary:
    paper_id: int
    language: str
    content: str  # Markdown with [p. 4] page tags
    model_name: str
    created_at: str


@dataclass(frozen=True)
class PaperFilter:
    """Criteria for :meth:`LibraryDatabase.search_papers`. All are optional."""

    search_text: str = ""
    folder_id: Optional[int] = None
    unfiled_only: bool = False
    tag_id: Optional[int] = None
    collection_id: Optional[int] = None  # papers directly in this collection
    tag_names: tuple[str, ...] = ()  # every one of these tags
    reading_status: Optional[str] = None
    minimum_rating: int = 0
    priority: Optional[int] = None
    author: str = ""
    year_from: Optional[int] = None
    year_to: Optional[int] = None
    has_pdf: Optional[bool] = None
    is_verified: Optional[bool] = None
    added_within_days: Optional[int] = None

    def to_json(self) -> str:
        """Only the criteria that are set, for storing a smart collection."""
        empty = PaperFilter()
        return json.dumps(
            {k: v for k, v in asdict(self).items() if v != getattr(empty, k)}, ensure_ascii=False
        )

    @classmethod
    def from_json(cls, text: str) -> "PaperFilter":
        known = {item.name for item in fields(cls)}
        values = {k: v for k, v in json.loads(text).items() if k in known}
        if "tag_names" in values:
            values["tag_names"] = tuple(values["tag_names"])
        return cls(**values)


@dataclass(frozen=True)
class SmartCollection:
    """A saved search: its papers are whatever matches ``criteria`` right now."""

    smart_id: int
    name: str
    criteria: PaperFilter


def _current_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _normalize_name(name: str) -> str:
    """Trim and collapse whitespace; reject empty names."""
    normalized = " ".join(str(name).split())
    if not normalized:
        raise ValueError("Name must not be empty.")
    return normalized


def _title_key(title: str) -> str:
    """Comparison key for titles that ignores case, spacing and punctuation."""
    return "".join(character for character in title.casefold() if character.isalnum())


def _build_match_expression(search_text: str) -> str:
    """Turn free text into an FTS5 query: every word must match as a prefix."""
    terms = []
    for word in search_text.split():
        cleaned = word.replace('"', "").strip()
        if cleaned:
            terms.append(f'"{cleaned}"*')
    return " ".join(terms)


class LibraryDatabase:
    """Reference library stored in a single SQLite file.

    With ``read_only=True`` the database must already exist and be up to
    date; every method that would change it raises ReadOnlyLibraryError.
    ``library_directory`` is the folder PDF paths are relative to; it defaults
    to the database's own folder and is only needed when reading a copy of
    the database kept elsewhere.
    """

    def __init__(
        self,
        database_path: Union[str, Path],
        *,
        read_only: bool = False,
        library_directory: Optional[Union[str, Path]] = None,
    ) -> None:
        self.database_path = str(database_path)
        self.read_only = read_only
        is_in_memory = self.database_path == ":memory:"
        if library_directory is not None:
            self._library_directory: Optional[str] = os.path.abspath(str(library_directory))
        elif is_in_memory:
            self._library_directory = None
        else:
            self._library_directory = os.path.dirname(os.path.abspath(self.database_path))
        if not is_in_memory:
            if read_only and not Path(self.database_path).is_file():
                raise LibraryDatabaseError(
                    "This library has not been created yet. Open it again once the "
                    "person editing it has finished and their changes have synced."
                )
            Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        # isolation_level=None: transactions are controlled explicitly below.
        self._connection = sqlite3.connect(self.database_path, isolation_level=None)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        if read_only:
            self._connection.execute("PRAGMA query_only = ON")
        else:
            # One self-contained file between writes, which sync services handle safely.
            self._connection.execute("PRAGMA journal_mode = DELETE")
        self._transaction_depth = 0
        try:
            self._initialize_schema()
            if not read_only:
                self._make_stored_paths_relative()
        except BaseException:
            self._connection.close()
            raise

    # ------------------------------------------------------------------ lifecycle

    def close(self) -> None:
        self._connection.close()

    def make_read_only(self) -> None:
        """Stop all writes from now on, for example after losing the library lock."""
        self.read_only = True
        self._connection.execute("PRAGMA query_only = ON")

    def __enter__(self) -> "LibraryDatabase":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _initialize_schema(self) -> None:
        version = self._connection.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise LibraryDatabaseError(
                f"Database schema version {version} is newer than this application "
                f"supports ({SCHEMA_VERSION})."
            )
        if version < SCHEMA_VERSION and self.read_only:
            raise LibraryDatabaseError(
                "This library was made by an older version of ShodhKosha and must be "
                "upgraded first. Open it once while nobody else is editing it."
            )
        # A library made by an older version is upgraded one step at a time.
        if 0 < version < SCHEMA_VERSION:
            self._back_up_before_upgrade(version)
        self._connection.execute("PRAGMA foreign_keys = OFF")
        while version < SCHEMA_VERSION:
            self._connection.executescript(
                f"BEGIN IMMEDIATE;\n{_MIGRATIONS[version]}\nPRAGMA user_version = {version + 1};"
            )
            if self._connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                self._connection.execute("ROLLBACK")
                raise LibraryDatabaseError(
                    "The library could not be upgraded because some of its records do not "
                    "match. Nothing was changed."
                )
            self._connection.execute("COMMIT")
            version += 1
        self._connection.execute("PRAGMA foreign_keys = ON")

    def _back_up_before_upgrade(self, version: int) -> None:
        """Keep a copy of the library in its old format; it is never pruned.

        If the copy cannot be made the upgrade does not go ahead.
        """
        if self._library_directory is None:
            return
        directory = Path(self._library_directory) / "backups"
        destination_path = directory / f"before-upgrade-from-version-{version}.sqlite3"
        counter = 2
        while destination_path.exists():
            destination_path = (
                directory / f"before-upgrade-from-version-{version}-{counter}.sqlite3"
            )
            counter += 1
        try:
            directory.mkdir(parents=True, exist_ok=True)
            destination = sqlite3.connect(destination_path)
            try:
                self._connection.backup(destination)
            finally:
                destination.close()
        except (OSError, sqlite3.Error) as error:
            raise LibraryDatabaseError(
                f"The library must be upgraded, but it could not be backed up first: {error}"
            ) from error

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Group several operations so they all succeed or all roll back.

        Calls may be nested; only the outermost one commits.
        """
        if self.read_only:
            raise ReadOnlyLibraryError(
                "The library is open read-only because someone else is editing it."
            )
        if self._transaction_depth > 0:
            self._transaction_depth += 1
            try:
                yield
            finally:
                self._transaction_depth -= 1
            return

        self._connection.execute("BEGIN IMMEDIATE")
        self._transaction_depth = 1
        try:
            yield
        except BaseException:
            self._connection.execute("ROLLBACK")
            raise
        else:
            self._connection.execute("COMMIT")
        finally:
            self._transaction_depth = 0

    # -------------------------------------------------------------------- folders

    def create_folder(self, name: str) -> Folder:
        folder_name = _normalize_name(name)
        try:
            with self.transaction():
                cursor = self._connection.execute(
                    "INSERT INTO folders (name, created_at) VALUES (?, ?)",
                    (folder_name, _current_timestamp()),
                )
        except sqlite3.IntegrityError as error:
            raise DuplicateNameError(f"Folder '{folder_name}' already exists.") from error
        return Folder(cursor.lastrowid, folder_name)

    def get_or_create_folder(self, name: str) -> Folder:
        """Return the folder with this name (case-insensitive), creating it if needed."""
        folder_name = _normalize_name(name)
        row = self._connection.execute(
            "SELECT folder_id, name FROM folders WHERE name = ?", (folder_name,)
        ).fetchone()
        if row is not None:
            return Folder(row["folder_id"], row["name"])
        return self.create_folder(folder_name)

    def list_folders(self) -> list[Folder]:
        rows = self._connection.execute(
            """
            SELECT f.folder_id, f.name, COUNT(p.paper_id) AS paper_count
            FROM folders f LEFT JOIN papers p ON p.folder_id = f.folder_id
            GROUP BY f.folder_id
            ORDER BY f.name COLLATE NOCASE
            """
        ).fetchall()
        return [Folder(r["folder_id"], r["name"], r["paper_count"]) for r in rows]

    def rename_folder(self, folder_id: int, new_name: str) -> None:
        folder_name = _normalize_name(new_name)
        try:
            with self.transaction():
                cursor = self._connection.execute(
                    "UPDATE folders SET name = ? WHERE folder_id = ?",
                    (folder_name, folder_id),
                )
                if cursor.rowcount == 0:
                    raise RecordNotFoundError(f"Folder {folder_id} does not exist.")
                self._refresh_search_index(self._paper_ids_in_folder(folder_id))
        except sqlite3.IntegrityError as error:
            raise DuplicateNameError(f"Folder '{folder_name}' already exists.") from error

    def delete_folder(self, folder_id: int) -> None:
        """Delete a folder. Its papers stay in the library as unfiled."""
        with self.transaction():
            affected_paper_ids = self._paper_ids_in_folder(folder_id)
            self._connection.execute("DELETE FROM folders WHERE folder_id = ?", (folder_id,))
            self._refresh_search_index(affected_paper_ids)

    def _paper_ids_in_folder(self, folder_id: int) -> list[int]:
        rows = self._connection.execute(
            "SELECT paper_id FROM papers WHERE folder_id = ?", (folder_id,)
        ).fetchall()
        return [r["paper_id"] for r in rows]

    # ---------------------------------------------------------------- collections

    def _sibling_name_taken(
        self, name: str, parent_id: Optional[int], excluding_id: Optional[int] = None
    ) -> bool:
        rows = self._connection.execute(
            "SELECT collection_id, name FROM collections WHERE parent_id IS ?", (parent_id,)
        ).fetchall()
        return any(
            row["name"].casefold() == name.casefold() and row["collection_id"] != excluding_id
            for row in rows
        )

    def _require_collection(self, collection_id: int) -> sqlite3.Row:
        row = self._connection.execute(
            "SELECT collection_id, name, parent_id FROM collections WHERE collection_id = ?",
            (collection_id,),
        ).fetchone()
        if row is None:
            raise RecordNotFoundError(f"Collection {collection_id} does not exist.")
        return row

    def create_collection(self, name: str, parent_id: Optional[int] = None) -> Collection:
        """Create a collection at the top level, or inside ``parent_id``.

        Names must be unique among siblings (ignoring case); the same name may
        be used under different parents.
        """
        collection_name = _normalize_name(name)
        with self.transaction():
            if parent_id is not None:
                self._require_collection(parent_id)
            if self._sibling_name_taken(collection_name, parent_id):
                raise DuplicateNameError(f"Collection '{collection_name}' already exists here.")
            cursor = self._connection.execute(
                "INSERT INTO collections (name, parent_id, created_at) VALUES (?, ?, ?)",
                (collection_name, parent_id, _current_timestamp()),
            )
        return Collection(cursor.lastrowid, collection_name, parent_id)

    def get_collection(self, collection_id: int) -> Collection:
        row = self._require_collection(collection_id)
        count = self._connection.execute(
            "SELECT COUNT(*) FROM collection_items WHERE collection_id = ?", (collection_id,)
        ).fetchone()[0]
        return Collection(row["collection_id"], row["name"], row["parent_id"], count)

    def list_collections(self) -> list[Collection]:
        """Every collection, ordered so each parent comes before its children
        and siblings are sorted by name (a depth-first walk of the tree)."""
        rows = self._connection.execute(
            """
            SELECT c.collection_id, c.name, c.parent_id, COUNT(ci.paper_id) AS paper_count
            FROM collections c
            LEFT JOIN collection_items ci ON ci.collection_id = c.collection_id
            GROUP BY c.collection_id
            """
        ).fetchall()
        children: dict[Optional[int], list[Collection]] = {}
        for row in rows:
            collection = Collection(
                row["collection_id"], row["name"], row["parent_id"], row["paper_count"]
            )
            children.setdefault(collection.parent_id, []).append(collection)
        for siblings in children.values():
            siblings.sort(key=lambda c: (c.name.casefold(), c.collection_id))

        ordered: list[Collection] = []

        def visit(parent_id: Optional[int]) -> None:
            for collection in children.get(parent_id, []):
                ordered.append(collection)
                visit(collection.collection_id)

        visit(None)
        return ordered

    def collection_descendant_ids(self, collection_id: int) -> list[int]:
        """All subcollections of a collection, at any depth (not including itself)."""
        rows = self._connection.execute(
            """
            WITH RECURSIVE descendants(collection_id) AS (
                SELECT collection_id FROM collections WHERE parent_id = ?
                UNION
                SELECT c.collection_id FROM collections c
                JOIN descendants d ON c.parent_id = d.collection_id
            )
            SELECT collection_id FROM descendants
            """,
            (collection_id,),
        ).fetchall()
        return [row["collection_id"] for row in rows]

    def rename_collection(self, collection_id: int, new_name: str) -> None:
        collection_name = _normalize_name(new_name)
        with self.transaction():
            row = self._require_collection(collection_id)
            if self._sibling_name_taken(collection_name, row["parent_id"], collection_id):
                raise DuplicateNameError(f"Collection '{collection_name}' already exists here.")
            self._connection.execute(
                "UPDATE collections SET name = ? WHERE collection_id = ?",
                (collection_name, collection_id),
            )

    def move_collection(self, collection_id: int, new_parent_id: Optional[int]) -> None:
        """Move a collection (with everything inside it) under another one,
        or to the top level with ``None``."""
        with self.transaction():
            row = self._require_collection(collection_id)
            if new_parent_id is not None:
                self._require_collection(new_parent_id)
                if new_parent_id == collection_id or new_parent_id in set(
                    self.collection_descendant_ids(collection_id)
                ):
                    raise InvalidCollectionMoveError(
                        "A collection cannot be moved inside itself."
                    )
            if self._sibling_name_taken(row["name"], new_parent_id, collection_id):
                raise DuplicateNameError(
                    f"A collection named '{row['name']}' already exists there."
                )
            self._connection.execute(
                "UPDATE collections SET parent_id = ? WHERE collection_id = ?",
                (new_parent_id, collection_id),
            )

    def delete_collection(self, collection_id: int) -> None:
        """Delete a collection and its subcollections. The papers stay in the library."""
        with self.transaction():
            self._connection.execute(
                "DELETE FROM collections WHERE collection_id = ?", (collection_id,)
            )

    def add_papers_to_collection(self, collection_id: int, paper_ids: Iterable[int]) -> int:
        """Add papers to a collection. Returns how many were not already in it."""
        timestamp = _current_timestamp()
        added = 0
        with self.transaction():
            self._require_collection(collection_id)
            for paper_id in paper_ids:
                cursor = self._connection.execute(
                    "INSERT OR IGNORE INTO collection_items (collection_id, paper_id, added_at) "
                    "SELECT ?, paper_id, ? FROM papers WHERE paper_id = ?",
                    (collection_id, timestamp, paper_id),
                )
                added += cursor.rowcount
        return added

    def remove_papers_from_collection(self, collection_id: int, paper_ids: Iterable[int]) -> int:
        """Take papers out of a collection (not out of the library)."""
        removed = 0
        with self.transaction():
            for paper_id in paper_ids:
                cursor = self._connection.execute(
                    "DELETE FROM collection_items WHERE collection_id = ? AND paper_id = ?",
                    (collection_id, paper_id),
                )
                removed += cursor.rowcount
        return removed

    def list_paper_collection_ids(self, paper_id: int) -> list[int]:
        rows = self._connection.execute(
            "SELECT collection_id FROM collection_items WHERE paper_id = ? ORDER BY collection_id",
            (paper_id,),
        ).fetchall()
        return [row["collection_id"] for row in rows]

    def list_collection_papers(self, collection_id: int) -> list[Paper]:
        """The papers directly in a collection, newest first."""
        self._require_collection(collection_id)
        return self.search_papers(PaperFilter(collection_id=collection_id))

    # ----------------------------------------------------------------------- tags

    def get_or_create_tag(self, name: str) -> Tag:
        tag_name = _normalize_name(name)
        row = self._connection.execute(
            "SELECT tag_id, name FROM tags WHERE name = ?", (tag_name,)
        ).fetchone()
        if row is not None:
            return Tag(row["tag_id"], row["name"])
        with self.transaction():
            cursor = self._connection.execute("INSERT INTO tags (name) VALUES (?)", (tag_name,))
        return Tag(cursor.lastrowid, tag_name)

    def list_tags(self) -> list[Tag]:
        rows = self._connection.execute(
            """
            SELECT t.tag_id, t.name, COUNT(pt.paper_id) AS paper_count
            FROM tags t LEFT JOIN paper_tags pt ON pt.tag_id = t.tag_id
            GROUP BY t.tag_id
            ORDER BY t.name COLLATE NOCASE
            """
        ).fetchall()
        return [Tag(r["tag_id"], r["name"], r["paper_count"]) for r in rows]

    def rename_tag(self, tag_id: int, new_name: str) -> None:
        tag_name = _normalize_name(new_name)
        try:
            with self.transaction():
                old = self._connection.execute(
                    "SELECT name FROM tags WHERE tag_id = ?", (tag_id,)
                ).fetchone()
                for smart in self.list_smart_collections() if old is not None else ():
                    names = smart.criteria.tag_names
                    if old["name"].casefold() in {name.casefold() for name in names}:
                        renamed = tuple(
                            tag_name if name.casefold() == old["name"].casefold() else name
                            for name in names
                        )
                        self.save_smart_collection(
                            smart.name, replace(smart.criteria, tag_names=renamed), smart.smart_id
                        )
                cursor = self._connection.execute(
                    "UPDATE tags SET name = ? WHERE tag_id = ?", (tag_name, tag_id)
                )
                if cursor.rowcount == 0:
                    raise RecordNotFoundError(f"Tag {tag_id} does not exist.")
                self._refresh_search_index(self._paper_ids_with_tag(tag_id))
        except sqlite3.IntegrityError as error:
            raise DuplicateNameError(f"Tag '{tag_name}' already exists.") from error

    def delete_tag(self, tag_id: int) -> None:
        with self.transaction():
            affected_paper_ids = self._paper_ids_with_tag(tag_id)
            self._connection.execute("DELETE FROM tags WHERE tag_id = ?", (tag_id,))
            self._refresh_search_index(affected_paper_ids)

    def delete_unused_tags(self) -> int:
        """Remove tags attached to no paper. Returns how many were removed."""
        with self.transaction():
            cursor = self._connection.execute(
                "DELETE FROM tags WHERE tag_id NOT IN (SELECT tag_id FROM paper_tags)"
            )
        return cursor.rowcount

    def _paper_ids_with_tag(self, tag_id: int) -> list[int]:
        rows = self._connection.execute(
            "SELECT paper_id FROM paper_tags WHERE tag_id = ?", (tag_id,)
        ).fetchall()
        return [r["paper_id"] for r in rows]

    # --------------------------------------------------------------------- papers

    def add_paper(
        self,
        file_path: Optional[Union[str, Path]],
        file_hash: Optional[str],
        *,
        title: str = "",
        authors: Sequence[str] = (),
        publication_year: Optional[int] = None,
        journal: str = "",
        volume: str = "",
        issue: str = "",
        pages: str = "",
        publisher: str = "",
        doi: str = "",
        summary: str = "",
        folder_id: Optional[int] = None,
        tag_names: Sequence[str] = (),
        metadata_verified: bool = False,
        entry_type: str = "",
        extra_fields: Optional[Mapping[str, str]] = None,
    ) -> Paper:
        """Add a PDF to the library. Raises DuplicatePaperError if already present.

        For a reference without a PDF, pass ``None`` for the file and its hash.
        """
        existing = self.find_paper_by_hash(file_hash) if file_hash else None
        if existing is not None:
            raise DuplicatePaperError(existing.paper_id)

        timestamp = _current_timestamp()
        with self.transaction():
            cursor = self._connection.execute(
                """
                INSERT INTO papers (
                    title, authors_json, publication_year, journal, volume, issue,
                    pages, publisher, doi, summary, file_path, file_hash, folder_id,
                    metadata_verified, date_added, date_modified, entry_type,
                    extra_fields_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    title.strip(),
                    json.dumps(list(authors), ensure_ascii=False),
                    publication_year,
                    journal,
                    volume,
                    issue,
                    pages,
                    publisher,
                    doi,
                    summary,
                    self._stored_file_path(file_path) if file_path else None,
                    file_hash or None,
                    folder_id,
                    int(metadata_verified),
                    timestamp,
                    timestamp,
                    entry_type,
                    json.dumps(dict(extra_fields or {}), ensure_ascii=False),
                ),
            )
            paper_id = cursor.lastrowid
            self._replace_paper_tags(paper_id, tag_names)
            self._refresh_search_index([paper_id])
        return self.get_paper(paper_id)

    def get_paper(self, paper_id: int) -> Paper:
        papers = self._select_papers("p.paper_id = ?", [paper_id])
        if not papers:
            raise RecordNotFoundError(f"Paper {paper_id} does not exist.")
        return papers[0]

    def find_paper_by_hash(self, file_hash: str) -> Optional[Paper]:
        papers = self._select_papers("p.file_hash = ?", [file_hash])
        return papers[0] if papers else None

    def count_papers(self) -> int:
        return self._connection.execute("SELECT COUNT(*) FROM papers").fetchone()[0]

    def count_unfiled_papers(self) -> int:
        return self._connection.execute(
            "SELECT COUNT(*) FROM papers WHERE folder_id IS NULL"
        ).fetchone()[0]

    def search_papers(self, *paper_filters: Optional[PaperFilter]) -> list[Paper]:
        """Return papers matching every given filter, newest first.

        ``search_text`` matches title, authors, year, folder, tags, summary and
        the text of saved highlights and notes, or the text of any single page
        of the PDF. Every word must match; partial words match from their
        beginning, so results update as the user types.
        """
        conditions: list[str] = []
        parameters: list[object] = []
        for paper_filter in paper_filters:
            if paper_filter is not None:
                self._add_conditions(paper_filter, conditions, parameters)
        return self._select_papers(" AND ".join(conditions) or "1 = 1", parameters)

    @staticmethod
    def _add_conditions(
        paper_filter: PaperFilter, conditions: list[str], parameters: list[object]
    ) -> None:
        def add(condition: str, *values: object) -> None:
            conditions.append(condition)
            parameters.extend(values)

        match_expression = _build_match_expression(paper_filter.search_text)
        if match_expression:
            key_text = paper_filter.search_text.strip()
            add(
                "(p.paper_id IN (SELECT rowid FROM paper_search WHERE paper_search MATCH ?)"
                " OR p.paper_id IN (SELECT paper_id FROM page_search WHERE page_search MATCH ?)"
                " OR substr(p.citation_key, 1, length(?)) = ? COLLATE NOCASE)",
                match_expression, match_expression, key_text, key_text,
            )
        if paper_filter.unfiled_only:
            add("p.folder_id IS NULL")
        elif paper_filter.folder_id is not None:
            add("p.folder_id = ?", paper_filter.folder_id)
        if paper_filter.tag_id is not None:
            add(
                "EXISTS (SELECT 1 FROM paper_tags pt "
                "WHERE pt.paper_id = p.paper_id AND pt.tag_id = ?)",
                paper_filter.tag_id,
            )
        for tag_name in paper_filter.tag_names:
            add(
                "EXISTS (SELECT 1 FROM paper_tags pt JOIN tags t ON t.tag_id = pt.tag_id "
                "WHERE pt.paper_id = p.paper_id AND t.name = ?)",
                tag_name,
            )
        if paper_filter.collection_id is not None:
            add(
                "EXISTS (SELECT 1 FROM collection_items ci "
                "WHERE ci.paper_id = p.paper_id AND ci.collection_id = ?)",
                paper_filter.collection_id,
            )
        if paper_filter.reading_status is not None:
            add("p.reading_status = ?", paper_filter.reading_status)
        if paper_filter.minimum_rating:
            add("p.rating >= ?", paper_filter.minimum_rating)
        if paper_filter.priority is not None:
            add("p.priority = ?", paper_filter.priority)
        author_expression = _build_match_expression(paper_filter.author)
        if author_expression:
            add(
                "p.paper_id IN (SELECT rowid FROM paper_search WHERE paper_search MATCH ?)",
                f"authors : ({author_expression})",
            )
        if paper_filter.year_from is not None:
            add("p.publication_year >= ?", paper_filter.year_from)
        if paper_filter.year_to is not None:
            add("p.publication_year <= ?", paper_filter.year_to)
        if paper_filter.has_pdf is not None:
            add(f"p.file_path IS {'NOT ' if paper_filter.has_pdf else ''}NULL")
        if paper_filter.is_verified is not None:
            add("p.metadata_verified = ?", int(paper_filter.is_verified))
        if paper_filter.added_within_days is not None:
            since = datetime.now(timezone.utc) - timedelta(days=paper_filter.added_within_days)
            add("p.date_added >= ?", since.isoformat(timespec="seconds"))

    def update_paper_metadata(self, paper_id: int, **changes: object) -> Paper:
        """Update bibliographic fields, e.g. ``update_paper_metadata(3, title="...")``."""
        unknown_fields = set(changes) - _EDITABLE_PAPER_FIELDS
        if unknown_fields:
            raise ValueError(f"Fields cannot be edited: {sorted(unknown_fields)}")
        if not changes:
            return self.get_paper(paper_id)

        assignments: list[str] = []
        parameters: list[object] = []
        for field_name, value in changes.items():
            if field_name == "authors":
                assignments.append("authors_json = ?")
                parameters.append(json.dumps(list(value), ensure_ascii=False))  # type: ignore[arg-type]
            elif field_name == "extra_fields":
                assignments.append("extra_fields_json = ?")
                parameters.append(json.dumps(dict(value), ensure_ascii=False))  # type: ignore[call-overload]
            elif field_name == "metadata_verified":
                assignments.append("metadata_verified = ?")
                parameters.append(int(bool(value)))
            else:
                assignments.append(f"{field_name} = ?")
                parameters.append(value)
        assignments.append("date_modified = ?")
        parameters.extend([_current_timestamp(), paper_id])

        with self.transaction():
            cursor = self._connection.execute(
                f"UPDATE papers SET {', '.join(assignments)} WHERE paper_id = ?", parameters
            )
            if cursor.rowcount == 0:
                raise RecordNotFoundError(f"Paper {paper_id} does not exist.")
            self._refresh_search_index([paper_id])
        return self.get_paper(paper_id)

    def set_paper_folder(self, paper_id: int, folder_id: Optional[int]) -> None:
        """Move a paper to a folder, or pass ``None`` to make it unfiled."""
        with self.transaction():
            cursor = self._connection.execute(
                "UPDATE papers SET folder_id = ?, date_modified = ? WHERE paper_id = ?",
                (folder_id, _current_timestamp(), paper_id),
            )
            if cursor.rowcount == 0:
                raise RecordNotFoundError(f"Paper {paper_id} does not exist.")
            self._refresh_search_index([paper_id])

    def set_paper_tags(self, paper_id: int, tag_names: Sequence[str]) -> None:
        """Replace all tags on a paper with the given names."""
        with self.transaction():
            self._replace_paper_tags(paper_id, tag_names)
            self._connection.execute(
                "UPDATE papers SET date_modified = ? WHERE paper_id = ?",
                (_current_timestamp(), paper_id),
            )
            self._refresh_search_index([paper_id])

    def set_reading_status(self, paper_ids: Iterable[int], status: str) -> None:
        if status not in READING_STATUSES:
            raise ValueError(f"Unknown reading status: {status}")
        with self.transaction():
            self._connection.executemany(
                "UPDATE papers SET reading_status = ? WHERE paper_id = ?",
                [(status, paper_id) for paper_id in paper_ids],
            )

    def set_rating(self, paper_ids: Iterable[int], rating: int) -> None:
        if not 0 <= rating <= MAXIMUM_RATING:
            raise ValueError("A rating is 0 to 5 stars.")
        with self.transaction():
            self._connection.executemany(
                "UPDATE papers SET rating = ? WHERE paper_id = ?",
                [(rating, paper_id) for paper_id in paper_ids],
            )

    def set_priority(self, paper_ids: Iterable[int], priority: int) -> None:
        if priority not in PRIORITIES:
            raise ValueError(f"Unknown priority: {priority}")
        with self.transaction():
            self._connection.executemany(
                "UPDATE papers SET priority = ? WHERE paper_id = ?",
                [(priority, paper_id) for paper_id in paper_ids],
            )

    def update_paper_file(
        self, paper_id: int, file_path: Union[str, Path], file_hash: Optional[str] = None
    ) -> None:
        """Record a new location (and optionally new content hash) for a paper's PDF."""
        with self.transaction():
            if file_hash is None:
                cursor = self._connection.execute(
                    "UPDATE papers SET file_path = ?, date_modified = ? WHERE paper_id = ?",
                    (self._stored_file_path(file_path), _current_timestamp(), paper_id),
                )
            else:
                cursor = self._connection.execute(
                    "UPDATE papers SET file_path = ?, file_hash = ?, date_modified = ? "
                    "WHERE paper_id = ?",
                    (self._stored_file_path(file_path), file_hash, _current_timestamp(), paper_id),
                )
            if cursor.rowcount == 0:
                raise RecordNotFoundError(f"Paper {paper_id} does not exist.")

    def set_citation_key(self, paper_id: int, key: str) -> None:
        """Store a reference's citation key; an empty key removes it."""
        with self.transaction():
            if key:
                taken = self._connection.execute(
                    "SELECT 1 FROM papers WHERE citation_key = ? AND paper_id != ?",
                    (key, paper_id),
                ).fetchone()
                if taken is not None:
                    raise DuplicateCitationKeyError(
                        f"Another reference already has the citation key \u201c{key}\u201d."
                    )
            cursor = self._connection.execute(
                "UPDATE papers SET citation_key = ?, date_modified = ? WHERE paper_id = ?",
                (key or None, _current_timestamp(), paper_id),
            )
            if cursor.rowcount == 0:
                raise RecordNotFoundError(f"Paper {paper_id} does not exist.")

    def list_citation_keys(self) -> list[str]:
        rows = self._connection.execute(
            "SELECT citation_key FROM papers WHERE citation_key IS NOT NULL"
        ).fetchall()
        return [row["citation_key"] for row in rows]

    def delete_paper(self, paper_id: int) -> None:
        """Remove a paper's record, tags and annotations. The PDF file is not touched."""
        with self.transaction():
            self._connection.execute("DELETE FROM papers WHERE paper_id = ?", (paper_id,))
            self._connection.execute("DELETE FROM paper_search WHERE rowid = ?", (paper_id,))
            self._connection.execute("DELETE FROM page_search WHERE paper_id = ?", (paper_id,))

    def merge_papers(self, kept_id: int, other_ids: Sequence[int], **changes: object) -> Paper:
        """Make several records of the same work one, in ``kept_id``.

        ``changes`` are the details to keep, as for :meth:`update_paper_metadata`,
        plus ``citation_key`` and ``folder_id``. The kept record gets every tag and
        collection of the others, the highest rating, and a long summary if it has
        none. Its PDF, page text and highlights stay its own; those of the others
        are removed from the database (the caller deals with their files).
        """
        citation_key = changes.pop("citation_key", None)
        folder_id = changes.pop("folder_id", None)
        others = [self.get_paper(paper_id) for paper_id in other_ids if paper_id != kept_id]
        kept = self.get_paper(kept_id)
        extra_fields: dict[str, str] = {}
        for paper in reversed([kept, *others]):
            extra_fields.update(paper.extra_fields)
        keys = [paper.citation_key for paper in [kept, *others] if paper.citation_key]
        final_key = kept.citation_key if citation_key is None else str(citation_key)
        old_keys = [key for key in keys if key.casefold() != final_key.casefold()]
        if old_keys:
            # biblatex reads this field, so citing with an old key keeps working there.
            old_keys += [k.strip() for k in extra_fields.get("ids", "").split(",") if k.strip()]
            extra_fields["ids"] = ", ".join(dict.fromkeys(old_keys))
        status = max(
            (paper.reading_status for paper in [kept, *others]), key=READING_STATUSES.index
        )
        with self.transaction():
            for other in others:
                for table, columns in (
                    ("paper_tags", "tag_id"),
                    ("collection_items", "collection_id, added_at"),
                    ("deep_summaries", "language, content, model_name, created_at"),
                ):
                    self._connection.execute(
                        f"INSERT OR IGNORE INTO {table} (paper_id, {columns}) "
                        f"SELECT ?, {columns} FROM {table} WHERE paper_id = ?",
                        (kept_id, other.paper_id),
                    )
                self._connection.execute(
                    "UPDATE study_cards SET paper_id = ? WHERE paper_id = ?",
                    (kept_id, other.paper_id),
                )
                self.delete_paper(other.paper_id)
            self.update_paper_metadata(kept_id, **{"extra_fields": extra_fields, **changes})
            self.set_rating([kept_id], max(paper.rating for paper in [kept, *others]))
            self.set_reading_status([kept_id], status)
            priorities = [paper.priority for paper in [kept, *others] if paper.priority]
            self.set_priority([kept_id], min(priorities, default=0))
            if folder_id is not None:
                self.set_paper_folder(kept_id, folder_id)
            if citation_key is not None:
                self.set_citation_key(kept_id, str(citation_key))
            self._refresh_search_index([kept_id])
        return self.get_paper(kept_id)

    def _replace_paper_tags(self, paper_id: int, tag_names: Iterable[str]) -> None:
        self._connection.execute("DELETE FROM paper_tags WHERE paper_id = ?", (paper_id,))
        for tag_name in tag_names:
            if not str(tag_name).strip():
                continue
            tag = self.get_or_create_tag(tag_name)
            self._connection.execute(
                "INSERT OR IGNORE INTO paper_tags (paper_id, tag_id) VALUES (?, ?)",
                (paper_id, tag.tag_id),
            )

    def _select_papers(self, where_clause: str, parameters: Sequence[object]) -> list[Paper]:
        rows = self._connection.execute(
            f"""
            SELECT p.*, f.name AS folder_name
            FROM papers p LEFT JOIN folders f ON f.folder_id = p.folder_id
            WHERE {where_clause}
            ORDER BY p.date_added DESC, p.paper_id DESC
            """,
            list(parameters),
        ).fetchall()
        if not rows:
            return []

        tags_by_paper: dict[int, list[str]] = {}
        for tag_row in self._connection.execute(
            """
            SELECT pt.paper_id, t.name
            FROM paper_tags pt JOIN tags t ON t.tag_id = pt.tag_id
            ORDER BY t.name COLLATE NOCASE
            """
        ):
            tags_by_paper.setdefault(tag_row["paper_id"], []).append(tag_row["name"])

        return [
            Paper(
                paper_id=row["paper_id"],
                title=row["title"],
                authors=json.loads(row["authors_json"]),
                publication_year=row["publication_year"],
                journal=row["journal"],
                volume=row["volume"],
                issue=row["issue"],
                pages=row["pages"],
                publisher=row["publisher"],
                doi=row["doi"],
                summary=row["summary"],
                file_path=self._resolved_file_path(row["file_path"]) if row["file_path"] else "",
                file_hash=row["file_hash"] or "",
                folder_id=row["folder_id"],
                folder_name=row["folder_name"],
                tags=tags_by_paper.get(row["paper_id"], []),
                metadata_verified=bool(row["metadata_verified"]),
                date_added=row["date_added"],
                date_modified=row["date_modified"],
                citation_key=row["citation_key"] or "",
                entry_type=row["entry_type"],
                extra_fields=json.loads(row["extra_fields_json"]),
                reading_status=row["reading_status"],
                rating=row["rating"],
                priority=row["priority"],
            )
            for row in rows
        ]

    def find_similar_paper(self, doi: str = "", title: str = "") -> Optional[Paper]:
        """A paper already in the library with the same DOI, or the same title
        apart from case and punctuation. Used to catch a second download of a
        paper whose file differs byte for byte."""
        doi_key = doi.strip().casefold()
        if doi_key:
            row = self._connection.execute(
                "SELECT paper_id FROM papers WHERE lower(doi) = ? LIMIT 1", (doi_key,)
            ).fetchone()
            if row is not None:
                return self.get_paper(row["paper_id"])
        title_key = _title_key(title)
        if len(title_key) >= _MINIMUM_TITLE_KEY_LENGTH:
            for row in self._connection.execute("SELECT paper_id, title FROM papers"):
                if _title_key(row["title"]) == title_key:
                    return self.get_paper(row["paper_id"])
        return None

    # ------------------------------------------------------------------ page text

    def replace_page_texts(self, paper_id: int, pages: Sequence[PageText]) -> None:
        """Store the text of every page of a paper and mark it as indexed."""
        with self.transaction():
            self._connection.execute("DELETE FROM page_search WHERE paper_id = ?", (paper_id,))
            self._connection.executemany(
                "INSERT INTO page_search (page_text, paper_id, page_number, is_ocr) "
                "VALUES (?, ?, ?, ?)",
                [(page.text, paper_id, page.page_number, int(page.is_ocr)) for page in pages],
            )
            self._connection.execute(
                "UPDATE papers SET text_indexed = 1 WHERE paper_id = ?", (paper_id,)
            )

    def set_page_text(self, paper_id: int, page: PageText) -> None:
        """Replace the stored text of one page, for example with OCR output."""
        with self.transaction():
            self._connection.execute(
                "DELETE FROM page_search WHERE paper_id = ? AND page_number = ?",
                (paper_id, page.page_number),
            )
            self._connection.execute(
                "INSERT INTO page_search (page_text, paper_id, page_number, is_ocr) "
                "VALUES (?, ?, ?, ?)",
                (page.text, paper_id, page.page_number, int(page.is_ocr)),
            )

    def get_page_texts(
        self, paper_id: int, page_numbers: Optional[Sequence[int]] = None
    ) -> dict[int, str]:
        """Stored text by page number, for all pages or only the ones listed."""
        rows = self._connection.execute(
            "SELECT page_number, page_text FROM page_search WHERE paper_id = ?", (paper_id,)
        ).fetchall()
        wanted = None if page_numbers is None else set(page_numbers)
        return {
            row["page_number"]: row["page_text"]
            for row in rows
            if wanted is None or row["page_number"] in wanted
        }

    def search_pages(self, paper_id: int, search_text: str, limit: int = 200) -> list[PageHit]:
        """Pages of one paper that contain every search word, in page order."""
        match_expression = _build_match_expression(search_text)
        if not match_expression:
            return []
        rows = self._connection.execute(
            """
            SELECT page_number, is_ocr,
                   snippet(page_search, 0, '', '', ' ... ', 18) AS excerpt
            FROM page_search
            WHERE page_search MATCH ? AND paper_id = ?
            ORDER BY page_number
            LIMIT ?
            """,
            (match_expression, paper_id, limit),
        ).fetchall()
        return [
            PageHit(row["page_number"], " ".join(row["excerpt"].split()), bool(row["is_ocr"]))
            for row in rows
        ]

    def rank_pages(
        self, words: Sequence[str], paper_ids: Sequence[int], limit: int
    ) -> list[tuple[int, int]]:
        """(paper_id, page_number) of pages containing any of the words, best first.

        A page with more of the different words comes before one that only
        repeats a single word many times.
        """
        terms = [f'"{cleaned}"*' for word in words if (cleaned := word.replace('"', "").strip())]
        if not terms or not paper_ids:
            return []
        rows = self._connection.execute(
            """
            SELECT paper_id, page_number, page_text FROM page_search
            WHERE page_search MATCH ?
              AND paper_id IN (SELECT value FROM json_each(?))
            ORDER BY bm25(page_search) LIMIT ?
            """,
            (" OR ".join(terms), json.dumps(list(paper_ids)), max(limit, 100)),
        ).fetchall()
        patterns = [re.compile(rf"\b{re.escape(word)}", re.IGNORECASE) for word in words if word]

        def negative_word_count(row: sqlite3.Row) -> int:
            return -sum(1 for pattern in patterns if pattern.search(row["page_text"]))

        ranked = sorted(rows, key=negative_word_count)  # stable: ties stay in order of relevance
        return [(row["paper_id"], row["page_number"]) for row in ranked[:limit]]

    def mark_text_indexed(self, paper_id: int, is_indexed: bool) -> None:
        with self.transaction():
            self._connection.execute(
                "UPDATE papers SET text_indexed = ? WHERE paper_id = ?",
                (int(is_indexed), paper_id),
            )

    def list_unindexed_paper_ids(self) -> list[int]:
        rows = self._connection.execute(
            "SELECT paper_id FROM papers WHERE text_indexed = 0 AND file_path IS NOT NULL "
            "ORDER BY paper_id"
        ).fetchall()
        return [row["paper_id"] for row in rows]

    # ------------------------------------------------------------- Markdown copies

    def get_markdown_file(self, paper_id: int) -> Optional[MarkdownFile]:
        row = self._connection.execute(
            "SELECT * FROM markdown_files WHERE paper_id = ?", (paper_id,)
        ).fetchone()
        if row is None:
            return None
        return MarkdownFile(
            paper_id=row["paper_id"],
            file_path=self._resolved_file_path(row["file_path"]) if row["file_path"] else "",
            status=row["status"],
            content_hash=row["content_hash"],
            page_count=row["page_count"],
            message=row["message"],
        )

    def set_markdown_file(self, record: MarkdownFile) -> None:
        with self.transaction():
            self._connection.execute(
                "INSERT OR REPLACE INTO markdown_files "
                "(paper_id, file_path, status, content_hash, page_count, message) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    record.paper_id,
                    self._stored_file_path(record.file_path) if record.file_path else "",
                    record.status,
                    record.content_hash,
                    record.page_count,
                    record.message,
                ),
            )

    # -------------------------------------------------------------- long summaries

    def get_deep_summary(
        self, paper_id: int, language: str = "hinglish"
    ) -> Optional[DeepSummary]:
        row = self._connection.execute(
            "SELECT * FROM deep_summaries WHERE paper_id = ? AND language = ?",
            (paper_id, language),
        ).fetchone()
        return DeepSummary(**dict(row)) if row is not None else None

    def set_deep_summary(
        self, paper_id: int, content: str, model_name: str = "", language: str = "hinglish"
    ) -> None:
        with self.transaction():
            self._connection.execute(
                "INSERT OR REPLACE INTO deep_summaries "
                "(paper_id, language, content, model_name, created_at) VALUES (?, ?, ?, ?, ?)",
                (paper_id, language, content, model_name, _current_timestamp()),
            )

    # ----------------------------------------------------------- smart collections

    def list_smart_collections(self) -> list[SmartCollection]:
        rows = self._connection.execute(
            "SELECT * FROM smart_collections ORDER BY name COLLATE NOCASE"
        ).fetchall()
        return [
            SmartCollection(r["smart_id"], r["name"], PaperFilter.from_json(r["criteria_json"]))
            for r in rows
        ]

    def save_smart_collection(
        self, name: str, criteria: PaperFilter, smart_id: Optional[int] = None
    ) -> SmartCollection:
        """Create a smart collection, or change the one with ``smart_id``."""
        name = _normalize_name(name)
        with self.transaction():
            taken = self._connection.execute(
                "SELECT 1 FROM smart_collections WHERE name = ? AND smart_id IS NOT ?",
                (name, smart_id),
            ).fetchone()
            if taken is not None:
                raise DuplicateNameError(f"A smart collection named \u201c{name}\u201d already exists.")
            if smart_id is None:
                smart_id = self._connection.execute(
                    "INSERT INTO smart_collections (name, criteria_json) VALUES (?, ?)",
                    (name, criteria.to_json()),
                ).lastrowid
            else:
                self._connection.execute(
                    "UPDATE smart_collections SET name = ?, criteria_json = ? WHERE smart_id = ?",
                    (name, criteria.to_json(), smart_id),
                )
        return SmartCollection(smart_id, name, criteria)

    def delete_smart_collection(self, smart_id: int) -> None:
        with self.transaction():
            self._connection.execute(
                "DELETE FROM smart_collections WHERE smart_id = ?", (smart_id,)
            )

    # ---------------------------------------------------------------- annotations

    def replace_annotations(self, paper_id: int, drafts: Sequence[AnnotationDraft]) -> None:
        """Make the stored annotations match what is in the saved PDF.

        The PDF is the source of truth: after each save the viewer reads every
        annotation back out of the file and passes the full list here.
        """
        for draft in drafts:
            if draft.annotation_type not in ANNOTATION_TYPES:
                raise ValueError(f"Unknown annotation type: {draft.annotation_type!r}")
        timestamp = _current_timestamp()
        with self.transaction():
            self._connection.execute("DELETE FROM annotations WHERE paper_id = ?", (paper_id,))
            self._connection.executemany(
                """
                INSERT INTO annotations (
                    paper_id, page_number, annotation_type, color,
                    selected_text, note_text, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        paper_id,
                        draft.page_number,
                        draft.annotation_type,
                        draft.color,
                        draft.selected_text,
                        draft.note_text,
                        timestamp,
                    )
                    for draft in drafts
                ],
            )
            self._refresh_search_index([paper_id])

    def list_annotations(self, paper_id: int) -> list[Annotation]:
        rows = self._connection.execute(
            "SELECT * FROM annotations WHERE paper_id = ? ORDER BY page_number, annotation_id",
            (paper_id,),
        ).fetchall()
        return [
            Annotation(
                annotation_id=r["annotation_id"],
                paper_id=r["paper_id"],
                page_number=r["page_number"],
                annotation_type=r["annotation_type"],
                color=r["color"],
                selected_text=r["selected_text"],
                note_text=r["note_text"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    # ------------------------------------------------------------------- settings

    def get_setting(self, key: str, default: str = "") -> str:
        row = self._connection.execute(
            "SELECT value FROM settings WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row is not None else default

    def set_setting(self, key: str, value: str) -> None:
        with self.transaction():
            self._connection.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )

    # ------------------------------------------------------------- file locations

    def _stored_file_path(self, file_path: Union[str, Path]) -> str:
        """How a PDF location is written to the database: relative (with '/')
        when the file is inside the library folder, otherwise as given."""
        text = str(file_path)
        if self._library_directory is None or not os.path.isabs(text):
            return text
        absolute_path = os.path.abspath(text)
        root = self._library_directory.rstrip("\\/")
        if os.path.normcase(absolute_path).startswith(os.path.normcase(root) + os.sep):
            return absolute_path[len(root) + 1:].replace(os.sep, "/")
        return text

    def _resolved_file_path(self, stored_path: str) -> str:
        """The absolute location of a stored PDF path on this computer."""
        if self._library_directory is None:
            return stored_path
        if not os.path.isabs(stored_path) and not PureWindowsPath(stored_path).is_absolute():
            return os.path.join(self._library_directory, *stored_path.split("/"))
        if os.path.exists(stored_path):
            return stored_path
        # An absolute path written on another computer: find the same file in
        # this person's copy of the library, by its place under 'papers'.
        pure_path = (
            PureWindowsPath(stored_path) if "\\" in stored_path else PurePosixPath(stored_path)
        )
        parts = pure_path.parts
        folded = [part.casefold() for part in parts]
        if "papers" in folded:
            index = len(folded) - 1 - folded[::-1].index("papers")
            candidate = os.path.join(self._library_directory, *parts[index:])
            if os.path.exists(candidate):
                return candidate
        return stored_path

    def _make_stored_paths_relative(self) -> None:
        """Rewrite absolute paths of files inside the library as relative ones
        (libraries created before paths were stored relative)."""
        if self._library_directory is None:
            return
        rows = self._connection.execute(
            "SELECT paper_id, file_path FROM papers WHERE file_path IS NOT NULL"
        ).fetchall()
        updates = []
        for row in rows:
            stored = row["file_path"]
            if not (os.path.isabs(stored) or PureWindowsPath(stored).is_absolute()):
                continue
            relative = self._stored_file_path(self._resolved_file_path(stored))
            if relative != stored and not os.path.isabs(relative):
                updates.append((relative, row["paper_id"]))
        if updates:
            with self.transaction():
                self._connection.executemany(
                    # OR IGNORE: a path another record already uses stays as it was.
                    "UPDATE OR IGNORE papers SET file_path = ? WHERE paper_id = ?", updates
                )

    # --------------------------------------------------------------- search index

    def _refresh_search_index(self, paper_ids: Iterable[int]) -> None:
        """Rebuild the search rows for the given papers from current data."""
        for paper_id in paper_ids:
            self._connection.execute("DELETE FROM paper_search WHERE rowid = ?", (paper_id,))
            row = self._connection.execute(
                """
                SELECT p.title, p.authors_json, p.publication_year, p.summary, p.extra_fields_json,
                       COALESCE(f.name, '') AS folder_name
                FROM papers p LEFT JOIN folders f ON f.folder_id = p.folder_id
                WHERE p.paper_id = ?
                """,
                (paper_id,),
            ).fetchone()
            if row is None:
                continue
            tag_names = [
                r["name"]
                for r in self._connection.execute(
                    "SELECT t.name FROM paper_tags pt JOIN tags t ON t.tag_id = pt.tag_id "
                    "WHERE pt.paper_id = ?",
                    (paper_id,),
                )
            ]
            annotation_texts = [
                f"{r['selected_text']} {r['note_text']}"
                for r in self._connection.execute(
                    "SELECT selected_text, note_text FROM annotations WHERE paper_id = ?",
                    (paper_id,),
                )
            ]
            self._connection.execute(
                """
                INSERT INTO paper_search (
                    rowid, title, authors, publication_year, folder, tags, summary, annotations
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    paper_id,
                    row["title"],
                    " ".join(json.loads(row["authors_json"])),
                    str(row["publication_year"] or ""),
                    row["folder_name"],
                    f"{' '.join(tag_names)} {json.loads(row['extra_fields_json']).get('keywords', '')}",
                    f"{row['summary']} {json.loads(row['extra_fields_json']).get('abstract', '')}",
                    " ".join(annotation_texts),
                ),
            )
