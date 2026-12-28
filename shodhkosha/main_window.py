"""The ShodhKosha main window: sidebar, reference list, PDF viewer and inspector."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Sequence

from PyQt6.QtCore import (
    QAbstractTableModel,
    QByteArray,
    QEvent,
    QFile,
    QMimeData,
    QModelIndex,
    QSettings,
    QSortFilterProxyModel,
    Qt,
    QTimer,
    QUrl,
)
from PyQt6.QtGui import QAction, QActionGroup, QDesktopServices, QDrag, QKeySequence
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileDialog,
    QFrame,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTableView,
    QTabWidget,
    QToolBar,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shodhkosha.ai_analysis_worker import MODEL_SETTING_KEY, AiAnalysisQueue
from shodhkosha.ai_setup_menu import AiSetupMenu
from shodhkosha.app_settings import AppSettings, AppSettingsStore, normalize_display_name
from shodhkosha.bib_file_links import BibFileLinks, NotOurFileError, write_linked_file
from shodhkosha.bibliography_import import read_bibliography
from shodhkosha.bibtex_formatter import export_bibtex, format_bibtex_entry
from shodhkosha.chat_history import CHAT_HISTORY_FILE_NAME, ChatHistory
from shodhkosha.chat_widget import ChatWidget
from shodhkosha.citation_dialog import CitationDialog
from shodhkosha.citation_keys import (
    CITE_COMMANDS,
    assign_citation_keys,
    format_cite_command,
    suggest_citation_keys,
)
from shodhkosha.deep_summary_widget import DeepSummaryWidget
from shodhkosha.document_panels import AnnotationsPanel, PageHitsPanel
from shodhkosha.doi_lookup import title_matches_text
from shodhkosha.doi_lookup_worker import DoiLookupQueue
from shodhkosha.hermes_assistant import HermesAssistant
from shodhkosha.library_check import check_references, find_duplicate_groups, pair_key
from shodhkosha.library_check_dialogs import MergeDuplicatesDialog, ReferenceProblemsDialog
from shodhkosha.library_database import (
    Collection,
    DuplicateNameError,
    InvalidCollectionMoveError,
    LibraryDatabase,
    Paper,
    PaperFilter,
    RecordNotFoundError,
)
from shodhkosha.library_lock import HEARTBEAT_INTERVAL_SECONDS, create_backup, list_backups
from shodhkosha.library_session import LibrarySession
from shodhkosha.library_retrieval import LibraryRetriever
from shodhkosha.library_storage import (
    LibraryStorage,
    LibraryStorageError,
    collect_pdf_paths,
    sanitize_file_name,
    tidy_file_stem,
    unique_file_path,
)
from shodhkosha.markdown_library import MarkdownLibrary
from shodhkosha.markdown_queue import MarkdownQueue
from shodhkosha.metadata_inspector_widget import MetadataInspectorWidget
from shodhkosha.local_models import AUTOMATIC_MODEL, list_local_chat_models
from shodhkosha.online_lookup import find_arxiv_number
from shodhkosha.online_search_dialog import OnlineSearchDialog
from shodhkosha.paper_analysis import create_local_client
from shodhkosha.pdf_document_service import PdfDocumentError, PdfDocumentService
from shodhkosha.pdf_viewer_widget import PdfViewerWidget
from shodhkosha.reference_import import (
    LibraryIndex,
    import_references,
    reference_from_record,
)
from shodhkosha.smart_collection_dialog import (
    PRIORITY_LABELS,
    STATUS_LABELS,
    SmartCollectionDialog,
)
from shodhkosha.text_index_queue import TextIndexQueue
from shodhkosha.theme import DARK_THEME, LIGHT_THEME, apply_theme, normalize_theme_name

APPLICATION_NAME = "ShodhKosha"

_FILTER_ALL = "all"
_FILTER_UNFILED = "unfiled"
_FILTER_FOLDER = "folder"
_FILTER_TAG = "tag"
_FILTER_COLLECTION = "collection"
_FILTER_SMART = "smart"
_SIDEBAR_HEADING = "heading"
_COLLECTIONS_HEADING_ID = -1  # item id that marks the Collections heading
_SMART_HEADING_ID = -2
_STATUS_SYMBOLS = {"": "", "to_read": "\u25cb", "reading": "\u25d0", "read": "\u2713"}
_PRIORITY_SYMBOLS = {0: "", 1: "!!!", 2: "!!", 3: "!"}
PAPER_IDS_MIME_TYPE = "application/x-shodhkosha-paper-ids"

_FILTER_ROLE = Qt.ItemDataRole.UserRole
_SORT_ROLE = Qt.ItemDataRole.UserRole
_MIRROR_SETTING_KEY = "mirror_folders_on_disk"
_AUTOMATIC_LOOKUP_SETTING_KEY = "automatic_doi_lookup"
_AUTOMATIC_MARKDOWN_SETTING_KEY = "automatic_markdown"
_NOT_DUPLICATES_SETTING_KEY = "not_duplicates"
_BIBLIOGRAPHY_SUFFIXES = (".bib", ".ris")
_DETAILS_TAB, _HIGHLIGHTS_TAB, _SEARCH_HITS_TAB, _SUMMARY_TAB, _CHAT_TAB = range(5)
_SEARCH_DELAY_MILLISECONDS = 150
_BIB_UPDATE_DELAY_MILLISECONDS = 1500
_MAXIMUM_AUTHORS_SHOWN = 3


@dataclass(frozen=True)
class ReopenRequest:
    """Set on the window when it closes so the library is opened again,
    for example in another folder or after restoring a backup."""

    restore_from: Optional[Path] = None


def encode_paper_ids(paper_ids: Sequence[int]) -> bytes:
    return ",".join(str(paper_id) for paper_id in paper_ids).encode("ascii")


def decode_paper_ids(data: bytes) -> list[int]:
    paper_ids = []
    for part in bytes(data).decode("ascii", "ignore").split(","):
        if part.strip().isdigit():
            paper_ids.append(int(part))
    return paper_ids


@dataclass
class _ImportTally:
    """Running totals for one import, which may take two passes."""

    new_papers: list = field(default_factory=list)
    similar_paths: list = field(default_factory=list)
    failures: list = field(default_factory=list)
    duplicate_count: int = 0
    last_paper_id: Optional[int] = None


def _format_authors(authors: Sequence[str]) -> str:
    if len(authors) > _MAXIMUM_AUTHORS_SHOWN:
        return f"{authors[0].strip('{}')} et al."
    return ", ".join(author.strip("{}") for author in authors)


class PaperTableModel(QAbstractTableModel):
    """Read-only table of papers for the reference list."""

    COLUMN_TITLES = ("Title", "Authors", "Year", "Folder", "Tags", "Read", "Stars")
    (TITLE_COLUMN, AUTHORS_COLUMN, YEAR_COLUMN, FOLDER_COLUMN, TAGS_COLUMN, READ_COLUMN,
     STARS_COLUMN) = range(7)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._papers: list[Paper] = []

    def set_papers(self, papers: Sequence[Paper]) -> None:
        self.beginResetModel()
        self._papers = list(papers)
        self.endResetModel()

    def paper_at(self, row: int) -> Optional[Paper]:
        return self._papers[row] if 0 <= row < len(self._papers) else None

    def all_papers(self) -> list[Paper]:
        return list(self._papers)

    def row_of_paper(self, paper_id: int) -> int:
        for row, paper in enumerate(self._papers):
            if paper.paper_id == paper_id:
                return row
        return -1

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._papers)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.COLUMN_TITLES)

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        base_flags = super().flags(index)
        return base_flags | Qt.ItemFlag.ItemIsDragEnabled if index.isValid() else base_flags

    def mimeTypes(self) -> list[str]:  # noqa: N802
        return [PAPER_IDS_MIME_TYPE]

    def mimeData(self, indexes) -> QMimeData:  # noqa: N802
        """Dragged papers, for dropping onto a collection in the sidebar."""
        paper_ids: list[int] = []
        for index in indexes:
            paper = self.paper_at(index.row())
            if paper is not None and paper.paper_id not in paper_ids:
                paper_ids.append(paper.paper_id)
        mime_data = QMimeData()
        mime_data.setData(PAPER_IDS_MIME_TYPE, QByteArray(encode_paper_ids(paper_ids)))
        return mime_data

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.COLUMN_TITLES[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        paper = self._papers[index.row()]
        column = index.column()

        if role == Qt.ItemDataRole.DisplayRole:
            if column == self.TITLE_COLUMN:
                return paper.title or Path(paper.file_path).stem or "Untitled"
            if column == self.AUTHORS_COLUMN:
                return _format_authors(paper.authors)
            if column == self.YEAR_COLUMN:
                return str(paper.publication_year) if paper.publication_year else ""
            if column == self.FOLDER_COLUMN:
                return paper.folder_name or ""
            if column == self.TAGS_COLUMN:
                return ", ".join(paper.tags)
            if column == self.READ_COLUMN:
                symbols = (_STATUS_SYMBOLS[paper.reading_status], _PRIORITY_SYMBOLS[paper.priority])
                return " ".join(symbol for symbol in symbols if symbol)
            if column == self.STARS_COLUMN:
                return "\u2605" * paper.rating
        elif role == _SORT_ROLE:
            if column == self.YEAR_COLUMN:
                return paper.publication_year or 0
            if column == self.STARS_COLUMN:
                return paper.rating
            if column == self.READ_COLUMN:  # what to read next first
                order = ("reading", "to_read", "", "read").index(paper.reading_status)
                return order * 10 + (paper.priority or 4)
            return str(self.data(index, Qt.ItemDataRole.DisplayRole) or "").casefold()
        elif role == Qt.ItemDataRole.ToolTipRole:
            if column == self.TITLE_COLUMN:
                return paper.summary or paper.title
            if column == self.AUTHORS_COLUMN:
                return "; ".join(paper.authors)
            if column == self.READ_COLUMN and (paper.reading_status or paper.priority):
                return (
                    f"Reading status: {STATUS_LABELS[paper.reading_status]}\n"
                    f"Priority: {PRIORITY_LABELS[paper.priority]}"
                )
        elif role == Qt.ItemDataRole.TextAlignmentRole and column == self.YEAR_COLUMN:
            return Qt.AlignmentFlag.AlignCenter
        return None


class PaperTableView(QTableView):
    """The reference list. Dragging references out of the window into an editor
    drops \\cite{key} there; dragging them onto a collection adds them to it."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.cite_text: Callable[[Sequence[int]], str] = lambda _paper_ids: ""
        self.cited_outside: Callable[[Sequence[int]], None] = lambda _paper_ids: None

    def startDrag(self, _supported_actions) -> None:  # noqa: N802
        mime_data = self.model().mimeData(self.selectionModel().selectedRows())
        paper_ids = decode_paper_ids(mime_data.data(PAPER_IDS_MIME_TYPE).data())
        if not paper_ids:
            return
        mime_data.setText(self.cite_text(paper_ids))
        drag = QDrag(self)
        drag.setMimeData(mime_data)
        action = drag.exec(Qt.DropAction.CopyAction)
        if action != Qt.DropAction.IgnoreAction and drag.target() is None:
            self.cited_outside(paper_ids)


class MainWindow(QMainWindow):
    """``session`` describes the open library (lock, read-only state, backups);
    without one the window edits ``database`` freely, as before sharing existed.
    When the window closes, ``reopen_request`` says whether to open a library
    again rather than quit."""

    def __init__(
        self,
        database: LibraryDatabase,
        storage: LibraryStorage,
        *,
        session: Optional[LibrarySession] = None,
        settings_store: Optional[AppSettingsStore] = None,
        app_settings: Optional[AppSettings] = None,
    ) -> None:
        super().__init__()
        self._database = database
        self._storage = storage
        self._session = session
        self._settings_store = settings_store
        self._app_settings = app_settings or AppSettings()
        self.reopen_request: Optional[ReopenRequest] = None
        self._markdown_library = MarkdownLibrary(storage.library_directory, database)
        self._active_filter: tuple[str, Optional[int]] = (_FILTER_ALL, None)
        self._displayed_paper_id: Optional[int] = None
        self._is_refreshing_list = False
        self._database_seen_modified_time = (
            session.database_modified_time() if session is not None else None
        )
        self._library_free_reported = False
        self._record_index: Optional[tuple[int, LibraryIndex]] = None

        self.setWindowTitle(APPLICATION_NAME)
        self.setAcceptDrops(True)
        self.resize(1500, 900)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(_SEARCH_DELAY_MILLISECONDS)
        self._search_timer.timeout.connect(self._refresh_paper_list)

        self._bib_links = BibFileLinks(
            self._app_settings.bib_links, self._storage.library_directory
        )
        self._bib_problems: set[int] = set()  # links already reported as not working
        self._bib_timer = QTimer(self)
        self._bib_timer.setSingleShot(True)
        self._bib_timer.setInterval(_BIB_UPDATE_DELAY_MILLISECONDS)
        self._bib_timer.timeout.connect(self._update_linked_bib_files)

        self._build_actions()
        self._build_toolbar()
        self._build_central_panes()
        self._build_status_bar()
        self._restore_window_state()

        self._ai_queue = AiAnalysisQueue(self._database, self)
        self._ai_queue.indicator_changed.connect(self._ai_indicator_label.setText)
        self._ai_queue.message_reported.connect(self._show_status)
        self._ai_queue.paper_analyzed.connect(self._on_paper_analyzed)

        self._text_index_queue = TextIndexQueue(self._database, self)
        self._text_index_queue.indicator_changed.connect(self._index_indicator_label.setText)
        self._text_index_queue.message_reported.connect(self._show_status)
        self._text_index_queue.paper_indexed.connect(self._on_paper_indexed)

        self._markdown_queue = MarkdownQueue(self._database, self._markdown_library, self)
        self._markdown_queue.indicator_changed.connect(self._on_markdown_indicator_changed)
        self._markdown_queue.message_reported.connect(self._show_status)

        self._doi_queue = DoiLookupQueue(self)
        self._doi_queue.lookup_succeeded.connect(self._on_automatic_lookup_succeeded)
        self._doi_queue.message_reported.connect(self._show_status)

        self._heartbeat_timer = QTimer(self)
        self._heartbeat_timer.setInterval(HEARTBEAT_INTERVAL_SECONDS * 1000)
        self._heartbeat_timer.timeout.connect(self._on_heartbeat)
        if self._session is not None:
            self._heartbeat_timer.start()

        self._apply_read_only_state()
        self._refresh_sidebar()
        self._refresh_paper_list()
        self._update_document_panels()
        if not self._is_read_only:
            # Papers added before full-text search existed are indexed now.
            self._text_index_queue.enqueue(self._database.list_unindexed_paper_ids())

    # ------------------------------------------------------------- construction

    def _build_actions(self) -> None:
        self._import_action = QAction("Import PDFs…", self)
        self._import_action.setShortcut(QKeySequence.StandardKey.Open)
        self._import_action.setToolTip("Add PDF files to the library (Ctrl+O)")
        self._import_action.triggered.connect(self._choose_files_to_import)

        self._import_folder_action = QAction("Import Folder\u2026", self)
        self._import_folder_action.setToolTip(
            "Add every PDF in a folder and its subfolders to the library"
        )
        self._import_folder_action.triggered.connect(
            lambda _checked=False: self._choose_folder_to_import()
        )

        self._import_bibliography_action = QAction("Import .bib or RIS File\u2026", self)
        self._import_bibliography_action.setToolTip(
            "Add the references of a BibTeX or RIS file, for example from JabRef or Zotero"
        )
        self._import_bibliography_action.triggered.connect(
            lambda _checked=False: self._choose_bibliography_to_import()
        )
        self._find_online_action = QAction("Find Papers Online\u2026", self)
        self._find_online_action.setToolTip(
            "Search Crossref, arXiv and PubMed, or add a paper by DOI, arXiv number, PMID or ISBN"
        )
        self._find_online_action.triggered.connect(lambda _checked=False: self._find_online())
        self._online_dialog: Optional[OnlineSearchDialog] = None
        self._merge_duplicates_action = QAction("Find and Merge Duplicates\u2026", self)
        self._merge_duplicates_action.triggered.connect(
            lambda _checked=False: self._merge_duplicates()
        )
        self._check_references_action = QAction("Check References\u2026", self)
        self._check_references_action.setToolTip("List references with missing or odd details")
        self._check_references_action.triggered.connect(
            lambda _checked=False: self._check_references()
        )
        self._problems_dialog: Optional[ReferenceProblemsDialog] = None

        self._new_reference_action = QAction("New Reference Without PDF\u2026", self)
        self._new_reference_action.triggered.connect(
            lambda _checked=False: self._create_reference()
        )

        self._tidy_names_action = QAction("Rename Files to Author_Year_Title", self)
        self._tidy_names_action.triggered.connect(lambda _checked=False: self._tidy_file_names())

        self._automatic_lookup_action = QAction("Look Up New Papers Automatically (Uses Internet)", self)
        self._automatic_lookup_action.setCheckable(True)
        self._automatic_lookup_action.setChecked(self._is_automatic_lookup_enabled())
        self._automatic_lookup_action.toggled.connect(self._set_automatic_lookup_enabled)

        self._new_folder_action = QAction("New Folder", self)
        self._new_folder_action.triggered.connect(self._create_folder)

        self._new_collection_action = QAction("New Collection", self)
        self._new_collection_action.setToolTip(
            "Make a collection, for example the references of one manuscript"
        )
        self._new_collection_action.triggered.connect(
            lambda _checked=False: self._create_collection()
        )

        self._new_smart_action = QAction("New Smart Collection\u2026", self)
        self._new_smart_action.setToolTip("A collection that fills itself by rules you set")
        self._new_smart_action.triggered.connect(
            lambda _checked=False: self._edit_smart_collection()
        )

        self._choose_library_action = QAction("Choose Library Folder\u2026", self)
        self._choose_library_action.setToolTip(
            "Open a library in another folder, for example one shared on OneDrive"
        )
        self._choose_library_action.triggered.connect(
            lambda _checked=False: self._choose_library_folder()
        )
        self._reopen_library_action = QAction("Reopen Library", self)
        self._reopen_library_action.setToolTip(
            "Open the library again: start editing if nobody else is, or load the latest changes"
        )
        self._reopen_library_action.triggered.connect(
            lambda _checked=False: self._request_reopen(ReopenRequest())
        )
        self._open_library_folder_action = QAction("Show Library Folder", self)
        self._open_library_folder_action.triggered.connect(
            lambda _checked=False: QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(self._storage.library_directory))
            )
        )
        self._back_up_now_action = QAction("Back Up Now", self)
        self._back_up_now_action.triggered.connect(lambda _checked=False: self._back_up_now())
        self._restore_backup_action = QAction("Restore from Backup\u2026", self)
        self._restore_backup_action.triggered.connect(
            lambda _checked=False: self._restore_from_backup()
        )
        self._change_name_action = QAction("Change Your Name\u2026", self)
        self._change_name_action.triggered.connect(lambda _checked=False: self._change_display_name())

        self._focus_search_action = QAction("Search", self)
        self._focus_search_action.setShortcut(QKeySequence.StandardKey.Find)
        self._focus_search_action.triggered.connect(self._focus_search_field)
        self.addAction(self._focus_search_action)

        self._analyze_selected_action = QAction("Re-analyze Selected with AI", self)
        self._analyze_selected_action.triggered.connect(
            lambda _checked=False: self._analyze_selected_paper()
        )
        self._analyze_missing_action = QAction("Analyze All Papers Without a Summary", self)
        self._analyze_missing_action.triggered.connect(
            lambda _checked=False: self._analyze_papers_without_summary()
        )
        self._choose_model_action = QAction("Choose AI Model…", self)
        self._choose_model_action.triggered.connect(lambda _checked=False: self._choose_ai_model())

        self._convert_all_action = QAction("Convert All PDFs to Markdown", self)
        self._convert_all_action.triggered.connect(
            lambda _checked=False: self._convert_all_to_markdown()
        )
        self._stop_converting_action = QAction("Stop Converting", self)
        self._stop_converting_action.setEnabled(False)
        self._stop_converting_action.triggered.connect(
            lambda _checked=False: self._stop_converting()
        )
        self._automatic_markdown_action = QAction("Convert New PDFs to Markdown", self)
        self._automatic_markdown_action.setCheckable(True)
        self._automatic_markdown_action.setChecked(self._is_automatic_markdown_enabled())
        self._automatic_markdown_action.toggled.connect(self._set_automatic_markdown_enabled)

        self._export_bibtex_action = QAction("Export Listed References to BibTeX…", self)
        self._export_bibtex_action.triggered.connect(lambda _checked=False: self._export_bibtex())

        self._copy_bibtex_action = QAction("Copy BibTeX", self)
        self._copy_bibtex_action.setShortcut(QKeySequence("Ctrl+Shift+C"))
        self._copy_bibtex_action.setToolTip(
            "Copy the selected reference as a BibTeX entry (Ctrl+Shift+C)"
        )
        self._copy_bibtex_action.triggered.connect(lambda _checked=False: self._copy_bibtex())

        self._copy_cite_action = QAction("Copy \\cite", self)
        self._copy_cite_action.setShortcut(QKeySequence("Ctrl+Shift+K"))
        self._copy_cite_action.setToolTip(
            "Copy the citation command for the selected references (Ctrl+Shift+K).\n"
            "You can also drag references straight into your editor."
        )
        self._copy_cite_action.triggered.connect(lambda _checked=False: self._copy_cite())
        self._formatted_citation_action = QAction("Formatted Citations\u2026", self)
        self._formatted_citation_action.setToolTip("APA, IEEE, Nature, ACS and other styles")
        self._formatted_citation_action.triggered.connect(
            lambda _checked=False: self._show_formatted_citations()
        )

        self._mirror_action = QAction("Mirror Folders on Disk", self)
        self._mirror_action.setCheckable(True)
        self._mirror_action.setChecked(self._is_mirroring_enabled())
        self._mirror_action.toggled.connect(self._set_mirroring_enabled)

        self._dark_mode_action = QAction("Dark Mode", self)
        self._dark_mode_action.setCheckable(True)
        self._dark_mode_action.setChecked(
            normalize_theme_name(
                self._app_settings.theme or self._database.get_setting("theme", LIGHT_THEME)
            )
            == DARK_THEME
        )
        self._dark_mode_action.toggled.connect(self._set_dark_mode)

    def _build_toolbar(self) -> None:
        toolbar = QToolBar("Main Toolbar", self)
        toolbar.setObjectName("mainToolbar")
        toolbar.setMovable(False)
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        library_button = QToolButton(toolbar)
        library_button.setText("Library")
        library_button.setToolTip("Choose, reopen, back up or restore the library")
        library_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        library_menu = QMenu(library_button)
        library_menu.addAction(self._choose_library_action)
        library_menu.addAction(self._reopen_library_action)
        library_menu.addAction(self._open_library_folder_action)
        library_menu.addSeparator()
        library_menu.addAction(self._back_up_now_action)
        library_menu.addAction(self._restore_backup_action)
        library_menu.addSeparator()
        library_menu.addAction(self._change_name_action)
        library_button.setMenu(library_menu)
        toolbar.addWidget(library_button)

        toolbar.addAction(self._import_action)
        toolbar.addAction(self._import_folder_action)
        toolbar.addAction(self._find_online_action)
        toolbar.addAction(self._new_folder_action)
        toolbar.addAction(self._new_collection_action)

        cite_button = QToolButton(toolbar)
        cite_button.setText("Cite")
        cite_button.setToolTip("Copy the selected references for a manuscript")
        cite_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        cite_menu = QMenu(cite_button)
        cite_menu.setToolTipsVisible(True)
        cite_menu.addAction(self._copy_cite_action)
        cite_menu.addMenu(self._build_cite_command_menu(cite_menu))
        cite_menu.addAction(self._copy_bibtex_action)
        cite_menu.addSeparator()
        cite_menu.addAction(self._formatted_citation_action)
        cite_menu.addSeparator()
        cite_menu.addAction(self._export_bibtex_action)
        cite_button.setMenu(cite_menu)
        toolbar.addWidget(cite_button)
        # Shortcuts of actions that are only in a menu need the window itself.
        self.addAction(self._copy_cite_action)
        self.addAction(self._copy_bibtex_action)

        share_button = QToolButton(toolbar)
        share_button.setText("Share PDF")
        share_button.setToolTip("Copy the selected reference's PDF, or save a copy of it")
        share_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        share_menu = QMenu(share_button)
        self._add_share_actions(share_menu)
        share_button.setMenu(share_menu)
        toolbar.addWidget(share_button)

        tools_button = QToolButton(toolbar)
        tools_button.setText("Tools")
        tools_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        tools_menu = QMenu(tools_button)
        tools_menu.addAction(self._import_bibliography_action)
        tools_menu.addAction(self._new_reference_action)
        tools_menu.addAction(self._merge_duplicates_action)
        tools_menu.addAction(self._check_references_action)
        tools_menu.addSeparator()
        tools_menu.addAction(self._analyze_selected_action)
        tools_menu.addAction(self._analyze_missing_action)
        tools_menu.addAction(self._choose_model_action)
        self._ai_setup_menu = AiSetupMenu(self)
        self._ai_setup_menu.status_message.connect(self._show_status)
        self._ai_setup_menu.model_downloaded.connect(
            lambda _name: self._chat_panel.refresh_models()
        )
        self._ai_setup_menu.model_added.connect(self._offer_new_model)
        tools_menu.addMenu(self._ai_setup_menu)
        tools_menu.addSeparator()
        tools_menu.addAction(self._convert_all_action)
        tools_menu.addAction(self._stop_converting_action)
        tools_menu.addAction(self._automatic_markdown_action)
        tools_menu.addSeparator()
        tools_menu.addAction(self._automatic_lookup_action)
        tools_menu.addAction(self._tidy_names_action)
        tools_menu.addAction(self._mirror_action)
        tools_button.setMenu(tools_menu)
        toolbar.addWidget(tools_button)

        spacer = QWidget(toolbar)
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        toolbar.addWidget(spacer)
        toolbar.addAction(self._dark_mode_action)
        self.addToolBar(toolbar)

    def _build_cite_command_menu(self, parent: QMenu) -> QMenu:
        menu = QMenu("Citation Command", parent)
        group = QActionGroup(menu)
        current = self._app_settings.cite_command or CITE_COMMANDS[0]
        for command in CITE_COMMANDS:
            action = menu.addAction(command.format("key"))
            action.setCheckable(True)
            action.setChecked(command == current)
            group.addAction(action)
            action.triggered.connect(
                lambda _checked=False, command=command: self._set_cite_command(command)
            )
        return menu

    def _build_central_panes(self) -> None:
        self._main_splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self._main_splitter.setObjectName("mainSplitter")
        self._main_splitter.setHandleWidth(1)
        self._main_splitter.setChildrenCollapsible(False)
        self._main_splitter.addWidget(self._build_sidebar_pane())
        self._main_splitter.addWidget(self._build_reference_pane())
        self._main_splitter.addWidget(self._build_document_pane())
        self._main_splitter.setStretchFactor(0, 0)
        self._main_splitter.setStretchFactor(1, 2)
        self._main_splitter.setStretchFactor(2, 3)
        self._main_splitter.setSizes([220, 640, 640])
        self.setCentralWidget(self._main_splitter)

    def _build_sidebar_pane(self) -> QWidget:
        self._sidebar = QTreeWidget(self)
        self._sidebar.setColumnCount(2)
        self._sidebar.setHeaderHidden(True)
        self._sidebar.setRootIsDecorated(False)
        self._sidebar.setIndentation(14)
        self._sidebar.setMinimumWidth(180)
        self._sidebar.header().setStretchLastSection(False)
        self._sidebar.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._sidebar.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self._sidebar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._sidebar.customContextMenuRequested.connect(self._show_sidebar_menu)
        self._sidebar.currentItemChanged.connect(self._on_sidebar_selection_changed)
        # Papers dragged from the list can be dropped on a collection.
        self._sidebar.setAcceptDrops(True)
        self._sidebar.viewport().setAcceptDrops(True)
        self._sidebar.viewport().installEventFilter(self)
        return self._sidebar

    def _build_reference_pane(self) -> QWidget:
        self._search_field = QLineEdit(self)
        self._search_field.setObjectName("searchField")
        self._search_field.setPlaceholderText(
            "Search title, author, year, folder, tag or highlighted text"
        )
        self._search_field.setClearButtonEnabled(True)
        self._search_field.textChanged.connect(lambda _text: self._search_timer.start())

        self._paper_model = PaperTableModel(self)
        self._paper_proxy = QSortFilterProxyModel(self)
        self._paper_proxy.setSourceModel(self._paper_model)
        self._paper_proxy.setSortRole(_SORT_ROLE)

        self._paper_table = PaperTableView(self)
        self._paper_table.cite_text = self._cite_text
        self._paper_table.cited_outside = self._fix_cited_keys
        self._paper_table.setModel(self._paper_proxy)
        self._paper_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._paper_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._paper_table.setDragEnabled(True)
        self._paper_table.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self._paper_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._paper_table.setAlternatingRowColors(True)
        self._paper_table.setShowGrid(False)
        self._paper_table.setWordWrap(False)
        self._paper_table.verticalHeader().setVisible(False)
        self._paper_table.verticalHeader().setDefaultSectionSize(30)
        self._paper_table.setSortingEnabled(True)
        self._paper_table.sortByColumn(-1, Qt.SortOrder.AscendingOrder)  # newest first
        header = self._paper_table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(PaperTableModel.TITLE_COLUMN, QHeaderView.ResizeMode.Stretch)
        self._paper_table.setColumnWidth(PaperTableModel.AUTHORS_COLUMN, 115)
        self._paper_table.setColumnWidth(PaperTableModel.YEAR_COLUMN, 52)
        self._paper_table.setColumnWidth(PaperTableModel.FOLDER_COLUMN, 68)
        self._paper_table.setColumnWidth(PaperTableModel.TAGS_COLUMN, 68)
        self._paper_table.setColumnWidth(PaperTableModel.READ_COLUMN, 58)
        self._paper_table.setColumnWidth(PaperTableModel.STARS_COLUMN, 88)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._show_column_menu)
        self._paper_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._paper_table.customContextMenuRequested.connect(self._show_paper_menu)
        self._paper_table.selectionModel().selectionChanged.connect(
            self._on_paper_selection_changed
        )

        self._empty_list_label = QLabel(self)
        self._empty_list_label.setObjectName("emptyStateLabel")
        self._empty_list_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_list_label.setWordWrap(True)

        self._list_stack = QStackedWidget(self)
        self._list_stack.addWidget(self._paper_table)
        self._list_stack.addWidget(self._empty_list_label)

        pane = QWidget(self)
        pane.setMinimumWidth(460)
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(10, 10, 10, 0)
        layout.setSpacing(8)
        layout.addWidget(self._search_field)
        layout.addWidget(self._list_stack, 1)
        return pane

    def _build_document_pane(self) -> QWidget:
        self._viewer = PdfViewerWidget(self)
        self._viewer.status_message.connect(self._show_status)
        self._viewer.document_saved.connect(self._on_document_saved)
        self._viewer.annotations_changed.connect(self._update_annotations_panel)
        self._viewer.page_text_fallback = self._stored_page_text
        self._viewer.set_dark_pages(self._dark_mode_action.isChecked())
        self._inspector = MetadataInspectorWidget(self._database, self)
        self._inspector.paper_saved.connect(self._on_paper_details_saved)
        self._inspector.status_message.connect(self._show_status)

        inspector_scroll_area = QScrollArea(self)
        inspector_scroll_area.setWidgetResizable(True)
        inspector_scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        inspector_scroll_area.setWidget(self._inspector)

        self._annotations_panel = AnnotationsPanel(self)
        self._annotations_panel.page_requested.connect(self._viewer.go_to_page)
        self._annotations_panel.status_message.connect(self._show_status)
        self._page_hits_panel = PageHitsPanel(self)
        self._page_hits_panel.hit_requested.connect(self._show_page_hit)
        retriever = LibraryRetriever(self._database, self._markdown_library.read_pages)
        self._summary_panel = DeepSummaryWidget(
            self._database, retriever.page_texts, self, self._app_settings.summary_language
        )
        self._summary_panel.page_requested.connect(self._show_cited_page)
        self._summary_panel.status_message.connect(self._show_status)
        self._summary_panel.language_changed.connect(self._save_summary_language)

        # Chats are personal: they are kept with the user's settings, not in the library.
        history_path = (
            self._settings_store.settings_path.with_name(CHAT_HISTORY_FILE_NAME)
            if self._settings_store is not None
            else ":memory:"
        )
        hermes = (
            HermesAssistant(
                self._settings_store.settings_path.with_name("hermes"),
                self._storage.library_directory,
                self._database.database_path,
            )
            if self._settings_store is not None
            else None
        )
        self._chat_panel = ChatWidget(
            retriever,
            ChatHistory(history_path, self._storage.library_directory),
            self._app_settings.chat_model,
            hermes,
            self,
        )
        self._chat_panel.page_requested.connect(self._show_cited_page)
        self._chat_panel.status_message.connect(self._show_status)
        self._chat_panel.model_changed.connect(self._save_chat_model)

        self._document_tabs = QTabWidget(self)
        self._document_tabs.setDocumentMode(True)
        self._document_tabs.addTab(inspector_scroll_area, "Details")
        self._document_tabs.addTab(self._annotations_panel, "Highlights")
        self._document_tabs.addTab(self._page_hits_panel, "Search Hits")
        self._document_tabs.addTab(self._summary_panel, "Summary")
        self._document_tabs.addTab(self._chat_panel, "Chat")

        self._document_splitter = QSplitter(Qt.Orientation.Vertical, self)
        self._document_splitter.setObjectName("documentSplitter")
        self._document_splitter.setHandleWidth(1)
        self._document_splitter.addWidget(self._viewer)
        self._document_splitter.addWidget(self._document_tabs)
        self._document_splitter.setStretchFactor(0, 3)
        self._document_splitter.setStretchFactor(1, 1)
        self._document_splitter.setSizes([560, 340])
        self._document_splitter.setMinimumWidth(380)
        return self._document_splitter

    def _build_status_bar(self) -> None:
        self._index_indicator_label = QLabel(self)
        self._ai_indicator_label = QLabel(self)
        self._markdown_indicator_label = QLabel(self)
        self._reference_count_label = QLabel(self)
        self._editing_label = QLabel(self)
        self._editing_label.setObjectName("mutedLabel")
        self.statusBar().addPermanentWidget(self._editing_label)
        self.statusBar().addPermanentWidget(self._index_indicator_label)
        self.statusBar().addPermanentWidget(self._markdown_indicator_label)
        self.statusBar().addPermanentWidget(self._ai_indicator_label)
        self.statusBar().addPermanentWidget(self._reference_count_label)
        self.statusBar().setSizeGripEnabled(False)

    # ------------------------------------------------------------- window state

    def _restore_window_state(self) -> None:
        settings = QSettings()
        for key, restore in (
            ("window/geometry", self.restoreGeometry),
            ("window/main_splitter_v2", self._main_splitter.restoreState),
            ("window/document_splitter", self._document_splitter.restoreState),
        ):
            value = settings.value(key)
            if value is not None:
                restore(value)

        hidden = str(settings.value("window/hidden_columns", "") or "").split("|")
        for column, title in enumerate(PaperTableModel.COLUMN_TITLES):
            if column != PaperTableModel.TITLE_COLUMN and title in hidden:
                self._paper_table.setColumnHidden(column, True)

    def _show_column_menu(self, position) -> None:
        """Right-clicking the column titles chooses which columns to show."""
        header = self._paper_table.horizontalHeader()
        menu = QMenu(self)
        for column, title in enumerate(PaperTableModel.COLUMN_TITLES):
            if column == PaperTableModel.TITLE_COLUMN:
                continue
            action = menu.addAction(title)
            action.setCheckable(True)
            action.setChecked(not header.isSectionHidden(column))
            action.toggled.connect(
                lambda shown, column=column: self._set_column_shown(column, shown)
            )
        menu.exec(header.mapToGlobal(position))

    def _set_column_shown(self, column: int, shown: bool) -> None:
        self._paper_table.setColumnHidden(column, not shown)
        QSettings().setValue(
            "window/hidden_columns",
            "|".join(
                title for number, title in enumerate(PaperTableModel.COLUMN_TITLES)
                if self._paper_table.isColumnHidden(number)
            ),
        )

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._resolve_unsaved_changes():
            event.ignore()
            return
        settings = QSettings()
        settings.setValue("window/geometry", self.saveGeometry())
        settings.setValue("window/main_splitter_v2", self._main_splitter.saveState())
        settings.setValue("window/document_splitter", self._document_splitter.saveState())
        self._heartbeat_timer.stop()
        self._search_timer.stop()
        self._bib_timer.stop()
        self._update_linked_bib_files()
        self._ai_queue.finish_background_work()
        self._text_index_queue.finish_background_work()
        self._markdown_queue.finish_background_work()
        self._doi_queue.finish_background_work()
        self._summary_panel.finish_background_work()
        self._ai_setup_menu.finish_background_work()
        if self._online_dialog is not None:
            self._online_dialog.finish_background_work()
        self._chat_panel.finish_background_work()
        self._inspector.finish_background_work()
        self._viewer.close_document()
        super().closeEvent(event)

    def _set_dark_mode(self, enabled: bool) -> None:
        theme_name = DARK_THEME if enabled else LIGHT_THEME
        # The theme is personal, so it is kept in this user's settings, not the library.
        self._app_settings.theme = theme_name
        if self._settings_store is not None:
            self._settings_store.save(self._app_settings)
        elif not self._is_read_only:
            self._database.set_setting("theme", theme_name)
        apply_theme(QApplication.instance(), theme_name)
        self._viewer.set_dark_pages(enabled)

    def _show_status(self, message: str, milliseconds: int = 6000) -> None:
        self.statusBar().showMessage(message, milliseconds)

    # ------------------------------------------------------------------ sidebar

    def _refresh_sidebar(self) -> None:
        """Rebuild the folder and tag tree, keeping the current filter selected."""
        self._sidebar.blockSignals(True)
        self._sidebar.clear()

        def add_item(parent, text: str, count: Optional[int], kind: str, item_id=None):
            item = QTreeWidgetItem(parent, [text, "" if count is None else str(count)])
            item.setData(0, _FILTER_ROLE, (kind, item_id))
            item.setTextAlignment(
                1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            if kind == _SIDEBAR_HEADING:
                item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                heading_font = item.font(0)
                heading_font.setBold(True)
                item.setFont(0, heading_font)
            return item

        add_item(self._sidebar, "All References", self._database.count_papers(), _FILTER_ALL)
        add_item(self._sidebar, "Unfiled", self._database.count_unfiled_papers(), _FILTER_UNFILED)

        collections_heading = add_item(
            self._sidebar, "Collections", None, _SIDEBAR_HEADING, _COLLECTIONS_HEADING_ID
        )
        collections_heading.setToolTip(
            0, "Right-click to make a collection; drag references onto one to add them"
        )
        collection_items: dict[int, QTreeWidgetItem] = {}
        for collection in self._database.list_collections():
            parent_item = collection_items.get(collection.parent_id, collections_heading)
            collection_items[collection.collection_id] = add_item(
                parent_item, collection.name, collection.paper_count, _FILTER_COLLECTION,
                collection.collection_id,
            )

        smart_heading = add_item(
            self._sidebar, "Smart Collections", None, _SIDEBAR_HEADING, _SMART_HEADING_ID
        )
        smart_heading.setToolTip(0, "Right-click to make a collection that fills itself by rules")
        for smart in self._database.list_smart_collections():
            add_item(
                smart_heading, smart.name, len(self._database.search_papers(smart.criteria)),
                _FILTER_SMART, smart.smart_id,
            )

        folders_heading = add_item(self._sidebar, "Folders", None, _SIDEBAR_HEADING)
        for folder in self._database.list_folders():
            add_item(folders_heading, folder.name, folder.paper_count, _FILTER_FOLDER,
                     folder.folder_id)

        tags_heading = add_item(self._sidebar, "Tags", None, _SIDEBAR_HEADING)
        for tag in self._database.list_tags():
            add_item(tags_heading, tag.name, tag.paper_count, _FILTER_TAG, tag.tag_id)

        self._sidebar.expandAll()
        self._chat_panel.set_collections(self._database.list_collections())

        selected_item = self._find_sidebar_item(self._active_filter)
        if selected_item is None:
            self._active_filter = (_FILTER_ALL, None)
            selected_item = self._sidebar.topLevelItem(0)
        self._sidebar.setCurrentItem(selected_item)
        self._sidebar.blockSignals(False)

    @staticmethod
    def _sidebar_item_key(item: QTreeWidgetItem) -> tuple[str, Optional[int]]:
        kind, item_id = item.data(0, _FILTER_ROLE)
        return kind, item_id

    def _find_sidebar_item(self, filter_key: tuple[str, Optional[int]]):
        def search(item: QTreeWidgetItem):
            if self._sidebar_item_key(item) == filter_key:
                return item
            for child_index in range(item.childCount()):
                found = search(item.child(child_index))
                if found is not None:
                    return found
            return None

        for index in range(self._sidebar.topLevelItemCount()):
            found = search(self._sidebar.topLevelItem(index))
            if found is not None:
                return found
        return None

    def _on_sidebar_selection_changed(self, current, _previous) -> None:
        if current is None:
            return
        kind, item_id = self._sidebar_item_key(current)
        if kind == _SIDEBAR_HEADING:
            return
        self._active_filter = (kind, item_id)
        self._refresh_paper_list()

    def _show_sidebar_menu(self, position) -> None:
        item = self._sidebar.itemAt(position)
        kind, item_id = self._sidebar_item_key(item) if item is not None else (None, None)
        menu = QMenu(self)
        if kind == _FILTER_COLLECTION:
            self._add_collection_menu_entries(menu, item_id)
        elif kind == _SIDEBAR_HEADING and item_id == _COLLECTIONS_HEADING_ID:
            menu.addAction(self._new_collection_action)
        elif kind == _SIDEBAR_HEADING and item_id == _SMART_HEADING_ID:
            menu.addAction(self._new_smart_action)
        elif kind == _FILTER_SMART:
            self._add_smart_menu_entries(menu, item_id)
        else:
            menu.addAction(self._new_folder_action)
            menu.addAction(self._new_collection_action)
            menu.addAction(self._new_smart_action)
            if kind in (_FILTER_FOLDER, _FILTER_TAG):
                noun = "Folder" if kind == _FILTER_FOLDER else "Tag"
                menu.addSeparator()
                rename_action = menu.addAction(f"Rename {noun}…")
                delete_action = menu.addAction(f"Delete {noun}…")
                rename_action.setEnabled(not self._is_read_only)
                delete_action.setEnabled(not self._is_read_only)
                rename_action.triggered.connect(
                    lambda: self._rename_sidebar_entry(kind, item_id, item.text(0))
                )
                delete_action.triggered.connect(
                    lambda: self._delete_sidebar_entry(kind, item_id, item.text(0))
                )
        menu.exec(self._sidebar.viewport().mapToGlobal(position))

    def _collection_id_at(self, position) -> Optional[int]:
        item = self._sidebar.itemAt(position)
        if item is None:
            return None
        kind, item_id = self._sidebar_item_key(item)
        return item_id if kind == _FILTER_COLLECTION else None

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        """Accept references dragged from the list onto a collection in the sidebar."""
        if watched is self._sidebar.viewport() and event.type() in (
            QEvent.Type.DragEnter,
            QEvent.Type.DragMove,
            QEvent.Type.Drop,
        ):
            if not event.mimeData().hasFormat(PAPER_IDS_MIME_TYPE):
                return False  # files from outside: let the window import them
            if event.type() == QEvent.Type.DragEnter:
                event.acceptProposedAction()  # so drag-move events follow
                return True
            collection_id = self._collection_id_at(event.position().toPoint())
            if collection_id is None or self._is_read_only:
                event.ignore()
                return True
            event.acceptProposedAction()
            if event.type() == QEvent.Type.Drop:
                paper_ids = decode_paper_ids(event.mimeData().data(PAPER_IDS_MIME_TYPE).data())
                # Finish the drag before the sidebar is rebuilt.
                QTimer.singleShot(
                    0, lambda: self._add_papers_to_collection(collection_id, paper_ids)
                )
            return True
        return super().eventFilter(watched, event)

    # -------------------------------------------------------------- collections

    def _collection_paths(self) -> list[tuple[int, str]]:
        """(collection id, 'Parent / Child' path) for every collection, in tree order."""
        names: dict[int, str] = {}
        paths = []
        for collection in self._database.list_collections():
            prefix = names.get(collection.parent_id) if collection.parent_id is not None else None
            path = f"{prefix} / {collection.name}" if prefix else collection.name
            names[collection.collection_id] = path
            paths.append((collection.collection_id, path))
        return paths

    def _add_collection_menu_entries(self, menu: QMenu, collection_id: int) -> None:
        try:
            collection = self._database.get_collection(collection_id)
        except RecordNotFoundError:
            return
        editable = not self._is_read_only
        menu.addAction(self._new_collection_action)
        subcollection_action = menu.addAction("New Subcollection\u2026")
        subcollection_action.setEnabled(editable)
        subcollection_action.triggered.connect(
            lambda _checked=False: self._create_collection(parent_id=collection_id)
        )
        menu.addSeparator()
        export_action = menu.addAction("Export to BibTeX\u2026")
        export_action.setToolTip("Save this collection's references as a .bib file")
        export_action.triggered.connect(
            lambda _checked=False: self._export_collection_bibtex(collection_id)
        )
        linked_path = self._bib_links.all().get(collection_id)
        if linked_path is None:
            link_action = menu.addAction("Keep a .bib File Up to Date\u2026")
            link_action.triggered.connect(
                lambda _checked=False: self._link_bib_file(collection_id)
            )
        else:
            link_action = menu.addAction(f"Stop Updating {linked_path.name}")
            link_action.triggered.connect(
                lambda _checked=False: self._unlink_bib_file(collection_id)
            )
        link_action.setEnabled(self._settings_store is not None)
        menu.addAction("Formatted Citations\u2026").triggered.connect(
            lambda _checked=False: self._show_formatted_citations(
                self._database.list_collection_papers(collection_id)
            )
        )
        menu.addSeparator()
        for text, handler in (
            ("Rename Collection\u2026", lambda: self._rename_collection(collection)),
            ("Move Collection To\u2026", lambda: self._move_collection(collection)),
            ("Delete Collection\u2026", lambda: self._delete_collection(collection)),
        ):
            action = menu.addAction(text)
            action.setEnabled(editable)
            action.triggered.connect(lambda _checked=False, run=handler: run())

    def _create_collection(
        self, parent_id: Optional[int] = None, add_paper_ids: Sequence[int] = ()
    ) -> None:
        if self._refuse_if_read_only():
            return
        title = "New Subcollection" if parent_id is not None else "New Collection"
        name, accepted = QInputDialog.getText(self, title, "Collection name:")
        if not accepted or not name.strip():
            return
        try:
            collection = self._database.create_collection(name, parent_id)
        except (DuplicateNameError, RecordNotFoundError) as error:
            QMessageBox.information(self, APPLICATION_NAME, str(error))
            return
        if add_paper_ids:
            self._add_papers_to_collection(collection.collection_id, add_paper_ids)
        else:
            self._refresh_sidebar()
            self._show_status(f"Collection \u201c{collection.name}\u201d created.")

    def _add_papers_to_collection(self, collection_id: int, paper_ids: Sequence[int]) -> None:
        if self._refuse_if_read_only() or not paper_ids:
            return
        try:
            added = self._database.add_papers_to_collection(collection_id, paper_ids)
            name = self._database.get_collection(collection_id).name
        except RecordNotFoundError:
            return
        self._refresh_everything(reload_inspector=False)
        already = len(set(paper_ids)) - added
        message = f"Added {added} reference{'' if added == 1 else 's'} to \u201c{name}\u201d."
        if already:
            message += f" {already} {'was' if already == 1 else 'were'} already in it."
        self._show_status(message)

    def _remove_papers_from_collection(self, collection_id: int, paper_ids: Sequence[int]) -> None:
        if self._refuse_if_read_only():
            return
        removed = self._database.remove_papers_from_collection(collection_id, paper_ids)
        self._paper_table.clearSelection()
        self._refresh_everything()
        self._show_status(
            f"Removed {removed} reference{'' if removed == 1 else 's'} from the collection "
            "(they are still in the library)."
        )

    def _rename_collection(self, collection: Collection) -> None:
        if self._refuse_if_read_only():
            return
        name, accepted = QInputDialog.getText(
            self, "Rename Collection", "New collection name:", text=collection.name
        )
        if not accepted or not name.strip() or name.strip() == collection.name:
            return
        try:
            self._database.rename_collection(collection.collection_id, name)
        except DuplicateNameError as error:
            QMessageBox.information(self, APPLICATION_NAME, str(error))
            return
        self._refresh_sidebar()

    def _move_collection(self, collection: Collection) -> None:
        if self._refuse_if_read_only():
            return
        excluded = {collection.collection_id}
        excluded.update(self._database.collection_descendant_ids(collection.collection_id))
        top_level_label = "(Top level)"
        targets: list[tuple[Optional[int], str]] = [(None, top_level_label)]
        targets += [(cid, path) for cid, path in self._collection_paths() if cid not in excluded]
        labels = [label for _cid, label in targets]
        current_index = next(
            (index for index, (cid, _label) in enumerate(targets) if cid == collection.parent_id), 0
        )
        label, accepted = QInputDialog.getItem(
            self, "Move Collection", f"Move \u201c{collection.name}\u201d into:",
            labels, current_index, False,
        )
        if not accepted:
            return
        new_parent_id = targets[labels.index(label)][0]
        if new_parent_id == collection.parent_id:
            return
        try:
            self._database.move_collection(collection.collection_id, new_parent_id)
        except (DuplicateNameError, InvalidCollectionMoveError) as error:
            QMessageBox.information(self, APPLICATION_NAME, str(error))
            return
        self._refresh_sidebar()

    def _delete_collection(self, collection: Collection) -> None:
        if self._refuse_if_read_only():
            return
        subcollection_count = len(self._database.collection_descendant_ids(collection.collection_id))
        details = "Its references stay in the library."
        if subcollection_count:
            details = (
                f"Its {subcollection_count} subcollection"
                f"{'' if subcollection_count == 1 else 's'} will be deleted too. " + details
            )
        answer = QMessageBox.question(
            self,
            APPLICATION_NAME,
            f"Delete the collection \u201c{collection.name}\u201d?\n\n{details}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._database.delete_collection(collection.collection_id)
        self._refresh_everything()

    def _smart_collection(self, smart_id: int):
        return next(
            (s for s in self._database.list_smart_collections() if s.smart_id == smart_id), None
        )

    def _add_smart_menu_entries(self, menu: QMenu, smart_id: int) -> None:
        smart = self._smart_collection(smart_id)
        if smart is None:
            return
        menu.addAction(self._new_smart_action)
        menu.addSeparator()
        menu.addAction("Export to BibTeX\u2026").triggered.connect(
            lambda _checked=False: self._write_bibtex_file(
                self._database.search_papers(smart.criteria),
                sanitize_file_name(smart.name, "references") + ".bib",
            )
        )
        menu.addSeparator()
        for text, handler in (
            ("Edit Smart Collection\u2026", lambda: self._edit_smart_collection(smart)),
            ("Delete Smart Collection\u2026", lambda: self._delete_smart_collection(smart)),
        ):
            action = menu.addAction(text)
            action.setEnabled(not self._is_read_only)
            action.triggered.connect(lambda _checked=False, run=handler: run())

    def _edit_smart_collection(self, smart=None) -> None:
        """Make a smart collection, or change ``smart``."""
        if self._refuse_if_read_only():
            return
        details = (smart.name, smart.criteria) if smart is not None else ()
        dialog = SmartCollectionDialog(
            lambda criteria: len(self._database.search_papers(criteria)),
            [tag.name for tag in self._database.list_tags()],
            *details,
            parent=self,
        )
        while dialog.exec():
            try:
                saved = self._database.save_smart_collection(
                    dialog.name, dialog.criteria(), smart.smart_id if smart is not None else None
                )
            except DuplicateNameError as error:
                QMessageBox.information(self, APPLICATION_NAME, str(error))
                continue
            self._active_filter = (_FILTER_SMART, saved.smart_id)
            self._refresh_everything()
            break
        dialog.deleteLater()

    def _delete_smart_collection(self, smart) -> None:
        answer = QMessageBox.question(
            self,
            APPLICATION_NAME,
            f"Delete the smart collection \u201c{smart.name}\u201d?\n\n"
            "Its references stay in the library.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._database.delete_smart_collection(smart.smart_id)
            self._refresh_everything()

    def _export_collection_bibtex(self, collection_id: int) -> None:
        try:
            collection = self._database.get_collection(collection_id)
            papers = self._database.list_collection_papers(collection_id)
        except RecordNotFoundError:
            return
        if not papers:
            self._show_status(f"\u201c{collection.name}\u201d has no references to export yet.")
            return
        self._write_bibtex_file(papers, sanitize_file_name(collection.name, "references") + ".bib")

    def _fill_add_to_collection_menu(self, menu: QMenu, paper_ids: Sequence[int]) -> None:
        depth_by_id: dict[int, int] = {}
        for collection in self._database.list_collections():
            depth = 0
            if collection.parent_id is not None:
                depth = depth_by_id.get(collection.parent_id, 0) + 1
            depth_by_id[collection.collection_id] = depth
            action = menu.addAction("\u2003" * depth + collection.name)
            action.triggered.connect(
                lambda _checked=False, cid=collection.collection_id:
                self._add_papers_to_collection(cid, paper_ids)
            )
        if depth_by_id:
            menu.addSeparator()
        menu.addAction("New Collection\u2026").triggered.connect(
            lambda _checked=False: self._create_collection(add_paper_ids=paper_ids)
        )

    # ----------------------------------------------------------- read-only mode

    @property
    def _is_read_only(self) -> bool:
        return self._database.read_only

    def _refuse_if_read_only(self) -> bool:
        """True (after telling the user) when the library cannot be changed now."""
        if self._is_read_only:
            self._show_status(
                "The library is read-only while someone else is editing it. "
                "Library \u203a Reopen Library once they have finished."
            )
        return self._is_read_only

    def _apply_read_only_state(self) -> None:
        """Enable or disable everything that changes the library."""
        read_only = self._is_read_only
        for action in (
            self._import_action,
            self._import_folder_action,
            self._import_bibliography_action,
            self._merge_duplicates_action,
            self._new_reference_action,
            self._new_folder_action,
            self._new_collection_action,
            self._new_smart_action,
            self._tidy_names_action,
            self._automatic_lookup_action,
            self._convert_all_action,
            self._automatic_markdown_action,
            self._mirror_action,
            self._analyze_selected_action,
            self._analyze_missing_action,
            self._choose_model_action,
        ):
            action.setEnabled(not read_only)
        can_back_up = self._session is not None and not read_only
        self._back_up_now_action.setEnabled(can_back_up)
        self._restore_backup_action.setEnabled(can_back_up)
        self._reopen_library_action.setEnabled(self._session is not None)
        self._choose_library_action.setEnabled(self._settings_store is not None)
        self._change_name_action.setEnabled(self._settings_store is not None)
        self._viewer.set_read_only(read_only)
        self._inspector.apply_read_only_state()
        self._summary_panel.set_paper(self._displayed_paper())
        self._update_editing_label()
        library_name = self._storage.library_directory.name
        suffix = " (read-only)" if read_only else ""
        self.setWindowTitle(f"{APPLICATION_NAME} \u2014 {library_name}{suffix}")

    def _update_editing_label(self, text: Optional[str] = None) -> None:
        session = self._session
        if text is None:
            if session is None:
                text = ""
            elif self._is_read_only:
                holder = session.lock_holder
                who = holder.description if holder is not None else "Someone else"
                text = f"Read-only \u00b7 {who} is editing"
            else:
                text = f"Editing as {session.lock.owner_name}"
        self._editing_label.setText(text)

    def _on_heartbeat(self) -> None:
        """Keep the lock alive while editing; while reading, watch for changes."""
        session = self._session
        if session is None:
            return
        if not self._is_read_only:
            if session.lock.refresh_heartbeat():
                return
            session.lock_holder = session.lock.read()
            self._database.make_read_only()
            self._apply_read_only_state()
            who = (
                session.lock_holder.description if session.lock_holder is not None
                else "Someone else"
            )
            QMessageBox.warning(
                self,
                APPLICATION_NAME,
                f"{who} has taken over editing this library, probably because this "
                "computer was asleep or offline for a while.\n\nShodhKosha is now "
                "read-only here. Unsaved highlights in the open PDF cannot be saved to "
                "the library; use Share PDF \u203a Save a Copy As to keep them.",
            )
            return

        holder = session.lock.read()
        if holder is None or session.lock.is_stale(holder):
            if not self._library_free_reported:
                self._library_free_reported = True
                self._update_editing_label("Read-only \u00b7 nobody is editing now")
                self._show_status(
                    "Nobody is editing the library now. "
                    "Choose Library \u203a Reopen Library to edit it.",
                    0,
                )
            return
        self._library_free_reported = False
        modified_time = session.database_modified_time()
        if modified_time is not None and modified_time != self._database_seen_modified_time:
            self._database_seen_modified_time = modified_time
            self._show_status(
                f"{holder.owner_name} has saved changes. "
                "Choose Library \u203a Reopen Library to see them.",
                0,
            )

    # ------------------------------------------------------------ library folder

    def _request_reopen(self, request: ReopenRequest) -> bool:
        """Close the window so the library is opened again. False if the user
        cancelled closing (for example to keep unsaved PDF changes)."""
        self.reopen_request = request
        if not self.close():
            self.reopen_request = None
            return False
        return True

    def _choose_library_folder(self) -> None:
        if self._settings_store is None:
            return
        folder = QFileDialog.getExistingDirectory(
            self, "Choose Library Folder", str(self._storage.library_directory.parent)
        )
        if not folder:
            return
        if Path(folder) == self._storage.library_directory:
            self._show_status("That library is already open.")
            return
        previous_directory = self._app_settings.library_directory
        self._app_settings.library_directory = folder
        self._settings_store.save(self._app_settings)
        if not self._request_reopen(ReopenRequest()):
            self._app_settings.library_directory = previous_directory
            self._settings_store.save(self._app_settings)

    def _back_up_now(self) -> None:
        if self._session is None or self._refuse_if_read_only():
            return
        try:
            backup_path = create_backup(self._storage.database_path, self._session.backup_directory)
        except Exception as error:  # sqlite3 or file system
            QMessageBox.warning(self, APPLICATION_NAME, f"The backup could not be made:\n\n{error}")
            return
        if backup_path is not None:
            self._show_status(f"Library backed up to backups/{backup_path.name}.")

    def _restore_from_backup(self) -> None:
        if self._session is None or self._refuse_if_read_only():
            return
        backups = list_backups(self._session.backup_directory)
        if not backups:
            QMessageBox.information(self, APPLICATION_NAME, "There are no backups yet.")
            return
        labels = []
        for backup in backups:
            label = backup.label
            if backup.path == self._session.backup_path:
                label += "  (when this session started)"
            labels.append(label)
        label, accepted = QInputDialog.getItem(
            self,
            "Restore from Backup",
            "Put the library back as it was at:",
            labels,
            0,
            False,
        )
        if not accepted:
            return
        backup = backups[labels.index(label)]
        answer = QMessageBox.question(
            self,
            APPLICATION_NAME,
            f"Restore the library as it was at {backup.label}?\n\n"
            "References, details, folders, tags and collections changed since then are "
            "replaced. PDF files are not changed. The library as it is now is backed up "
            "first, so this can be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._request_reopen(ReopenRequest(restore_from=backup.path))

    def _change_display_name(self) -> None:
        if self._settings_store is None:
            return
        current_name = self._app_settings.display_name
        name, accepted = QInputDialog.getText(
            self,
            "Your Name",
            "Name shown to others while you edit a shared library:",
            text=current_name,
        )
        if not accepted:
            return
        try:
            name = normalize_display_name(name)
        except ValueError:
            return
        self._app_settings.display_name = name
        self._settings_store.save(self._app_settings)
        if self._session is not None:
            self._session.lock.owner_name = name
            if not self._is_read_only:
                self._session.lock.refresh_heartbeat()
        self._update_editing_label()
        self._show_status(f"Your name is now \u201c{name}\u201d.")

    def _create_folder(self) -> None:
        if self._refuse_if_read_only():
            return
        name, accepted = QInputDialog.getText(self, "New Folder", "Folder name:")
        if not accepted or not name.strip():
            return
        try:
            self._database.create_folder(name)
        except DuplicateNameError as error:
            QMessageBox.information(self, APPLICATION_NAME, str(error))
            return
        self._refresh_everything()

    def _rename_sidebar_entry(self, kind: str, item_id: int, current_name: str) -> None:
        if self._refuse_if_read_only():
            return
        noun = "folder" if kind == _FILTER_FOLDER else "tag"
        name, accepted = QInputDialog.getText(
            self, f"Rename {noun.capitalize()}", f"New {noun} name:", text=current_name
        )
        if not accepted or not name.strip() or name.strip() == current_name:
            return
        try:
            if kind == _FILTER_FOLDER:
                self._database.rename_folder(item_id, name)
            else:
                self._database.rename_tag(item_id, name)
        except DuplicateNameError as error:
            QMessageBox.information(self, APPLICATION_NAME, str(error))
            return
        self._refresh_markdown_tags(kind)
        self._synchronize_file_locations()
        self._refresh_everything()

    def _refresh_markdown_tags(self, kind: str) -> None:
        """Tags are listed in the Markdown files, so a changed tag is updated there."""
        if kind == _FILTER_TAG:
            self._markdown_library.refresh_details(
                paper.paper_id for paper in self._database.search_papers()
            )

    def _delete_sidebar_entry(self, kind: str, item_id: int, name: str) -> None:
        if self._refuse_if_read_only():
            return
        if kind == _FILTER_FOLDER:
            question = (
                f"Delete the folder “{name}”?\n\n"
                "Its references stay in the library and become unfiled."
            )
        else:
            question = f"Delete the tag “{name}” from every reference?"
        answer = QMessageBox.question(
            self,
            APPLICATION_NAME,
            question,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if kind == _FILTER_FOLDER:
            self._database.delete_folder(item_id)
        else:
            self._database.delete_tag(item_id)
        self._refresh_markdown_tags(kind)
        self._synchronize_file_locations()
        self._refresh_everything()

    # ----------------------------------------------------------- reference list

    def _current_filter(self) -> PaperFilter:
        kind, item_id = self._active_filter
        return PaperFilter(
            search_text=self._search_field.text(),
            folder_id=item_id if kind == _FILTER_FOLDER else None,
            unfiled_only=kind == _FILTER_UNFILED,
            tag_id=item_id if kind == _FILTER_TAG else None,
            collection_id=item_id if kind == _FILTER_COLLECTION else None,
        )

    def _refresh_paper_list(
        self, select_paper_id: Optional[int] = None, reload_inspector: bool = True
    ) -> None:
        """Reload the list for the current sidebar filter and search text.

        Pass ``reload_inspector=False`` when the selected paper itself has not
        changed, so details the user is typing are not overwritten.
        """
        if select_paper_id is None:
            selected_paper = self._selected_paper()
            select_paper_id = selected_paper.paper_id if selected_paper else None

        kind, item_id = self._active_filter
        smart = self._smart_collection(item_id) if kind == _FILTER_SMART else None
        papers = self._database.search_papers(
            self._current_filter(), smart.criteria if smart is not None else None
        )
        self._is_refreshing_list = True
        self._paper_model.set_papers(papers)

        if papers:
            self._list_stack.setCurrentWidget(self._paper_table)
        else:
            if self._database.count_papers() == 0:
                message = "Your library is empty.\n\nDrop PDF, .bib or RIS files here, or click Import PDFs."
            else:
                message = "No references match."
            self._empty_list_label.setText(message)
            self._list_stack.setCurrentWidget(self._empty_list_label)

        total = self._database.count_papers()
        shown = len(papers)
        noun = "reference" if total == 1 else "references"
        self._reference_count_label.setText(
            f"{total} {noun}" if shown == total else f"{shown} of {total} {noun}"
        )

        if select_paper_id is not None:
            source_row = self._paper_model.row_of_paper(select_paper_id)
            if source_row >= 0:
                proxy_index = self._paper_proxy.mapFromSource(self._paper_model.index(source_row, 0))
                self._paper_table.selectRow(proxy_index.row())
                self._paper_table.scrollTo(proxy_index)
        self._is_refreshing_list = False
        if self._bib_links.all():
            self._bib_timer.start()  # something may have changed
        self._show_paper(self._selected_paper(), reload_inspector)
        self._update_page_hits()
        self._chat_panel.set_paper(self._displayed_paper())

    def _on_paper_selection_changed(self, *_: object) -> None:
        # While the list is being reloaded the selection is briefly empty;
        # reacting then would close and reopen the PDF being read.
        if not self._is_refreshing_list:
            self._show_paper(self._selected_paper())

    def _refresh_everything(
        self, select_paper_id: Optional[int] = None, reload_inspector: bool = True
    ) -> None:
        self._refresh_sidebar()
        self._refresh_paper_list(select_paper_id, reload_inspector)

    def _selected_paper(self) -> Optional[Paper]:
        """The paper shown in the viewer: the current row, or the first selected one."""
        selection_model = self._paper_table.selectionModel()
        selected_rows = selection_model.selectedRows()
        if not selected_rows:
            return None
        current_index = selection_model.currentIndex()
        if current_index.isValid() and selection_model.isRowSelected(current_index.row()):
            chosen = current_index
        else:
            chosen = selected_rows[0]
        return self._paper_model.paper_at(self._paper_proxy.mapToSource(chosen).row())

    def _selected_papers(self) -> list[Paper]:
        """Every selected paper, in list order."""
        rows = sorted(index.row() for index in self._paper_table.selectionModel().selectedRows())
        papers = []
        for row in rows:
            paper = self._paper_model.paper_at(
                self._paper_proxy.mapToSource(self._paper_proxy.index(row, 0)).row()
            )
            if paper is not None:
                papers.append(paper)
        return papers

    def _focus_search_field(self) -> None:
        self._search_field.setFocus()
        self._search_field.selectAll()

    def _show_paper(self, paper: Optional[Paper], reload_inspector: bool = True) -> None:
        """Show a paper in the inspector and viewer (or clear both for ``None``)."""
        target_paper_id = paper.paper_id if paper is not None else None
        if target_paper_id != self._displayed_paper_id and not self._resolve_unsaved_changes():
            self._reselect_displayed_paper()
            return
        if reload_inspector or target_paper_id != self._displayed_paper_id:
            self._inspector.set_paper(paper)
        if paper is None:
            if self._displayed_paper_id is not None:
                self._viewer.close_document()
                self._displayed_paper_id = None
                self._update_document_panels()
            return
        if paper.paper_id == self._displayed_paper_id:
            return
        if not paper.has_pdf:
            self._viewer.close_document(
                "This reference has no PDF.\n\nRight-click it and choose Attach PDF."
            )
            self._displayed_paper_id = paper.paper_id
            self._update_document_panels()
            return
        try:
            self._viewer.load_document(paper.file_path)
            self._displayed_paper_id = paper.paper_id
        except PdfDocumentError as error:
            self._viewer.close_document(f"This PDF could not be opened.\n\n{error}")
            self._displayed_paper_id = None
            self._show_status(str(error))
        self._update_document_panels()

    def _resolve_unsaved_changes(self) -> bool:
        """Ask what to do with unsaved PDF edits. Returns False if the user cancels."""
        if not self._viewer.has_unsaved_changes:
            return True
        if self._is_read_only:
            # Editing ended (the lock was taken over); these changes cannot be saved.
            answer = QMessageBox.question(
                self,
                APPLICATION_NAME,
                "This PDF has changes that cannot be saved, because the library is "
                "read-only now.\n\nDiscard them? (Cancel, then Share PDF \u203a Save a "
                "Copy As, keeps them in a separate file.)",
                QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            return answer == QMessageBox.StandardButton.Discard
        message_box = QMessageBox(self)
        message_box.setIcon(QMessageBox.Icon.Question)
        message_box.setWindowTitle(APPLICATION_NAME)
        message_box.setText("Save the changes to this PDF?")
        message_box.setInformativeText(
            "Highlights, notes and page deletions that are not saved will be lost."
        )
        message_box.setStandardButtons(
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel
        )
        message_box.setDefaultButton(QMessageBox.StandardButton.Save)
        message_box.exec()
        clicked_button = message_box.clickedButton()
        if clicked_button is message_box.button(QMessageBox.StandardButton.Save):
            return self._viewer.save_document()
        return clicked_button is message_box.button(QMessageBox.StandardButton.Discard)

    def _reselect_displayed_paper(self) -> None:
        """Put the list selection back on the paper that is open in the viewer."""
        self._is_refreshing_list = True
        try:
            source_row = (
                self._paper_model.row_of_paper(self._displayed_paper_id)
                if self._displayed_paper_id is not None
                else -1
            )
            if source_row >= 0:
                proxy_index = self._paper_proxy.mapFromSource(self._paper_model.index(source_row, 0))
                self._paper_table.selectRow(proxy_index.row())
            else:
                self._paper_table.clearSelection()
        finally:
            self._is_refreshing_list = False

    def _on_document_saved(self, save_result) -> None:
        """Index the saved PDF's highlights and notes so search can find them."""
        if self._displayed_paper_id is None:
            return
        self._database.replace_annotations(self._displayed_paper_id, save_result.annotations)
        # Pages may have been deleted, so the full-text index is rebuilt.
        self._database.mark_text_indexed(self._displayed_paper_id, False)
        self._text_index_queue.enqueue([self._displayed_paper_id])
        count = len(save_result.annotations)
        self._show_status(
            f"PDF saved \u00b7 {count} annotation{'' if count == 1 else 's'} indexed for search."
        )

    def _on_paper_details_saved(self, paper_id: int) -> None:
        self._synchronize_file_locations()
        self._markdown_library.refresh_details([paper_id])
        self._refresh_everything(select_paper_id=paper_id)
        self._show_status("Details saved.")

    def _show_paper_menu(self, position) -> None:
        index = self._paper_table.indexAt(position)
        if not index.isValid():
            return
        paper = self._paper_model.paper_at(self._paper_proxy.mapToSource(index).row())
        if paper is None:
            return
        menu = QMenu(self)
        self._add_share_actions(menu, paper)
        menu.addSeparator()
        open_action = menu.addAction("Open in Default PDF Program")
        show_action = menu.addAction("Show File Location")
        menu.addSeparator()
        # Collection entries act on every selected reference when the
        # right-clicked one is part of the selection.
        selected_papers = self._selected_papers()
        if paper.paper_id not in {selected.paper_id for selected in selected_papers}:
            selected_papers = [paper]
        selected_ids = [selected.paper_id for selected in selected_papers]
        count_text = f" ({len(selected_ids)} References)" if len(selected_ids) > 1 else ""
        menu.addAction(f"Copy \\cite{count_text}").triggered.connect(
            lambda _checked=False: self._copy_cite(selected_papers)
        )
        menu.addAction("Copy BibTeX").triggered.connect(
            lambda _checked=False: self._copy_bibtex(paper)
        )
        menu.addAction(f"Formatted Citations\u2026{count_text}").triggered.connect(
            lambda _checked=False: self._show_formatted_citations(selected_papers)
        )
        menu.addSeparator()
        collection_menu = menu.addMenu(f"Add to Collection{count_text}")
        collection_menu.setEnabled(not self._is_read_only)
        self._fill_add_to_collection_menu(collection_menu, selected_ids)
        kind, active_id = self._active_filter
        if kind == _FILTER_COLLECTION and active_id is not None:
            remove_from_action = menu.addAction(f"Remove from This Collection{count_text}")
            remove_from_action.setEnabled(not self._is_read_only)
            remove_from_action.triggered.connect(
                lambda _checked=False: self._remove_papers_from_collection(active_id, selected_ids)
            )
        self._add_reading_menus(menu, selected_papers, count_text)
        analyze_action = menu.addAction("Re-analyze with AI")
        analyze_action.setEnabled(not self._is_read_only)
        analyze_action.triggered.connect(
            lambda _checked=False: self._queue_for_analysis([paper.paper_id])
        )
        menu.addSeparator()
        open_markdown_action = menu.addAction("Open Markdown")
        open_markdown_action.setEnabled(
            self._markdown_library.path_for(paper.paper_id) is not None
        )
        open_markdown_action.triggered.connect(
            lambda _checked=False: self._open_markdown(paper.paper_id)
        )
        convert_action = menu.addAction(f"Convert to Markdown{count_text}")
        convert_action.setEnabled(
            not self._is_read_only and any(selected.has_pdf for selected in selected_papers)
        )
        convert_action.triggered.connect(
            lambda _checked=False: self._convert_to_markdown(selected_papers)
        )
        menu.addSeparator()
        remove_action = menu.addAction("Remove from Library…")
        remove_action.setEnabled(not self._is_read_only)
        open_action.triggered.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(paper.file_path))
        )
        show_action.triggered.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(paper.file_path).parent)))
        )
        remove_action.triggered.connect(lambda: self._remove_paper(paper))
        if not paper.has_pdf:
            open_action.setEnabled(False)
            show_action.setEnabled(False)
            analyze_action.setEnabled(False)
            attach_action = QAction("Attach PDF\u2026", menu)
            attach_action.setEnabled(not self._is_read_only)
            attach_action.triggered.connect(lambda _checked=False: self._attach_pdf(paper))
            menu.insertAction(open_action, attach_action)
        menu.exec(self._paper_table.viewport().mapToGlobal(position))

    def _add_reading_menus(self, menu: QMenu, papers: Sequence[Paper], count_text: str) -> None:
        paper_ids = [paper.paper_id for paper in papers]
        for title, labels, attribute, store in (
            ("Reading Status", STATUS_LABELS, "reading_status", self._database.set_reading_status),
            ("Priority", PRIORITY_LABELS, "priority", self._database.set_priority),
            (
                "Stars",
                {number: "\u2605" * number or "None" for number in range(5, -1, -1)},
                "rating",
                self._database.set_rating,
            ),
        ):
            submenu = menu.addMenu(f"{title}{count_text}")
            submenu.setEnabled(not self._is_read_only)
            current = {getattr(paper, attribute) for paper in papers}
            for value, label in labels.items():
                action = submenu.addAction(label)
                action.setCheckable(True)
                action.setChecked(current == {value})
                action.triggered.connect(
                    lambda _checked=False, store=store, value=value:
                    self._mark_papers(store, paper_ids, value)
                )

    def _mark_papers(self, store, paper_ids: Sequence[int], value) -> None:
        if self._refuse_if_read_only():
            return
        store(paper_ids, value)
        self._refresh_everything(reload_inspector=False)

    def _remove_paper(self, paper: Paper) -> None:
        if self._refuse_if_read_only():
            return
        title = paper.title or Path(paper.file_path).stem or "Untitled"
        consequence = (
            "This deletes the library's copy of the PDF, including its highlights "
            "and notes. The file you originally imported is not affected."
            if paper.has_pdf
            else "Its details, tags and place in collections are deleted."
        )
        answer = QMessageBox.question(
            self,
            APPLICATION_NAME,
            f"Remove “{title}” from the library?\n\n{consequence}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self._displayed_paper_id == paper.paper_id:
            self._viewer.close_document()
            self._displayed_paper_id = None
        # Looked up first: the record of the Markdown file goes with the paper.
        markdown_path = self._markdown_library.path_for(paper.paper_id)
        keep_markdown = self._markdown_library.is_edited(paper.paper_id)
        try:
            self._storage.remove_paper(paper, self._database)
        except LibraryStorageError as error:
            QMessageBox.warning(self, APPLICATION_NAME, str(error))
        else:
            if markdown_path is not None and not keep_markdown:
                markdown_path.unlink(missing_ok=True)
            elif markdown_path is not None:
                self._show_status(
                    f"Reference removed. You had edited {markdown_path.name}, so it was kept."
                )
        self._paper_table.clearSelection()
        self._refresh_everything()

    # ------------------------------------------------------------------- import

    def _choose_files_to_import(self) -> None:
        file_paths, _selected_filter = QFileDialog.getOpenFileNames(
            self, "Import PDFs", "", "PDF files (*.pdf)"
        )
        if file_paths:
            self.import_files(file_paths)

    def _create_reference(self) -> None:
        """Add a reference that has no PDF; its details are filled in afterwards."""
        if self._refuse_if_read_only():
            return
        title, accepted = QInputDialog.getText(self, "New Reference", "Title:")
        title = " ".join(title.split())
        if not accepted or not title:
            return
        similar_paper = self._database.find_similar_paper(title=title)
        if similar_paper is not None:
            self._show_status("A reference with that title is already in the library.")
            return
        paper = self._database.add_paper(None, None, title=title)
        self._show_whole_library(paper.paper_id)
        self._document_tabs.setCurrentIndex(_DETAILS_TAB)
        self._show_status("Reference added. Fill in its details, or enter a DOI and look it up.")

    def _attach_pdf(self, paper: Paper) -> None:
        if self._refuse_if_read_only():
            return
        file_path, _selected_filter = QFileDialog.getOpenFileName(
            self, "Attach PDF", "", "PDF files (*.pdf)"
        )
        if not file_path:
            return
        try:
            self._storage.attach_pdf(paper, file_path, self._database)
        except LibraryStorageError as error:
            QMessageBox.warning(self, APPLICATION_NAME, str(error))
            return
        if self._displayed_paper_id == paper.paper_id:
            self._displayed_paper_id = None  # so the viewer loads the new PDF
        self._synchronize_file_locations()
        self._refresh_paper_list(select_paper_id=paper.paper_id)
        self._text_index_queue.enqueue([paper.paper_id])
        self._show_status("PDF attached.")

    def _show_whole_library(self, select_paper_id: int) -> None:
        """Clear the filter and search so the given paper is visible and selected."""
        self._active_filter = (_FILTER_ALL, None)
        self._search_field.blockSignals(True)
        self._search_field.clear()
        self._search_field.blockSignals(False)
        self._refresh_everything(select_paper_id=select_paper_id)

    def _choose_folder_to_import(self) -> None:
        folder_path = QFileDialog.getExistingDirectory(self, "Import Folder")
        if folder_path:
            self.import_files([folder_path])

    def import_files(self, paths: Sequence[str]) -> None:
        """Import PDF files, and the PDFs inside any folders given.

        Reports how many were added, skipped or unreadable, asks before adding
        papers that look like ones already in the library, and queues the new
        papers for text indexing, AI analysis and DOI lookup.
        """
        if self._refuse_if_read_only():
            return
        pdf_paths = collect_pdf_paths(paths)
        if not pdf_paths:
            self._show_status("No PDF files were found there.")
            return

        tally = _ImportTally()
        self._import_batch(pdf_paths, tally, allow_similar=False)
        if tally.similar_paths:
            count = len(tally.similar_paths)
            names = "\n".join(path.name for path in tally.similar_paths[:8])
            if count > 8:
                names += f"\n\u2026 and {count - 8} more"
            answer = QMessageBox.question(
                self,
                APPLICATION_NAME,
                f"{count} file{'' if count == 1 else 's'} look like papers already in your "
                f"library (same DOI or title):\n\n{names}\n\nImport "
                f"{'it' if count == 1 else 'them'} anyway?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            similar_paths, tally.similar_paths = tally.similar_paths, []
            if answer == QMessageBox.StandardButton.Yes:
                self._import_batch(similar_paths, tally, allow_similar=True)
            else:
                tally.duplicate_count += count

        imported_count = len(tally.new_papers)
        parts = [f"Imported {imported_count} reference{'' if imported_count == 1 else 's'}"]
        if tally.duplicate_count:
            parts.append(f"{tally.duplicate_count} already in the library")
        if tally.failures:
            parts.append(f"{len(tally.failures)} could not be read")
        self._show_status(" \u00b7 ".join(parts), 10000)

        if tally.last_paper_id is not None:
            self._show_whole_library(tally.last_paper_id)
        if tally.failures:
            QMessageBox.warning(
                self,
                APPLICATION_NAME,
                "Some files could not be imported:\n\n" + "\n".join(tally.failures[:10]),
            )
        if tally.new_papers:
            new_paper_ids = [paper.paper_id for paper in tally.new_papers]
            self._text_index_queue.enqueue(new_paper_ids)
            self._ai_queue.enqueue(new_paper_ids)
            if self._is_automatic_lookup_enabled():
                for paper in tally.new_papers:
                    self._doi_queue.enqueue(paper.paper_id, paper.doi)

    def _choose_bibliography_to_import(self) -> None:
        file_paths, _selected_filter = QFileDialog.getOpenFileNames(
            self, "Import References", "", "BibTeX and RIS files (*.bib *.ris)"
        )
        for file_path in file_paths:
            self.import_bibliography(Path(file_path))

    def import_bibliography(self, path: Path) -> None:
        """Import the references of a .bib or .ris file, with the PDFs it points to."""
        if self._refuse_if_read_only():
            return
        try:
            parsed = read_bibliography(path)
        except OSError as error:
            QMessageBox.warning(self, APPLICATION_NAME, f"Could not read the file:\n\n{error}")
            return
        references = parsed.references
        if not references:
            details = "\n".join(parsed.problems[:10])
            QMessageBox.information(
                self, APPLICATION_NAME, f"No references were found in {path.name}.\n\n{details}"
            )
            return
        progress = QProgressDialog("Importing references\u2026", "Cancel", 0, len(references), self)
        progress.setWindowTitle(APPLICATION_NAME)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(700)

        def on_progress(number: int) -> bool:
            progress.setValue(number)
            return not progress.wasCanceled()

        report = import_references(self._database, self._storage, references, on_progress)
        progress.setValue(len(references))
        if len(report.paper_ids) > 1:
            self._add_to_named_collection(f"Imported from {path.stem}", report.paper_ids)
        self._text_index_queue.enqueue(report.attached_ids)
        self._markdown_library.refresh_details(report.completed_ids)
        if report.paper_ids:
            self._show_whole_library(report.paper_ids[0])

        lines = [f"{len(report.added_ids)} added"]
        if report.completed_ids:
            lines.append(f"{len(report.completed_ids)} already here, with missing details filled in")
        if report.unchanged_ids:
            lines.append(f"{len(report.unchanged_ids)} already here, unchanged")
        if report.attached_ids:
            lines.append(f"{len(report.attached_ids)} PDFs copied into the library")
        self._show_status(f"{path.name}: " + " \u00b7 ".join(lines), 15000)
        notes = []
        if report.changed_keys:
            notes.append("Citation keys that were taken or not usable, and their new ones:")
            notes += [f"  {wanted} \u2192 {given}" for wanted, given in report.changed_keys]
        if report.file_problems:
            notes += ["PDFs that could not be attached:"]
            notes += [f"  {problem}" for problem in report.file_problems]
        if parsed.problems:
            notes += ["Problems in the file:"] + [f"  {problem}" for problem in parsed.problems]
        if notes:
            message_box = QMessageBox(self)
            message_box.setIcon(QMessageBox.Icon.Information)
            message_box.setWindowTitle(APPLICATION_NAME)
            message_box.setText(f"{path.name} was imported: {', '.join(lines)}.")
            message_box.setInformativeText("Some things need a look. Show Details lists them.")
            message_box.setDetailedText("\n".join(notes))
            message_box.exec()

    def _add_to_named_collection(self, name: str, paper_ids: Sequence[int]) -> None:
        collection = next(
            (c for c in self._database.list_collections() if c.parent_id is None and c.name == name),
            None,
        ) or self._database.create_collection(name)
        self._database.add_papers_to_collection(collection.collection_id, paper_ids)

    # ------------------------------------------------------------- finding papers

    def _find_online(self) -> None:
        if self._online_dialog is None:
            self._online_dialog = OnlineSearchDialog(
                self._is_record_in_library, self._add_online_records, self
            )
        self._online_dialog.can_add = not self._is_read_only
        self._online_dialog.show()
        self._online_dialog.raise_()
        self._online_dialog._query_field.setFocus()

    def _is_record_in_library(self, record) -> bool:
        # The index is rebuilt only when the library has changed since the last result.
        papers = self._database.count_papers()
        if self._record_index is None or self._record_index[0] != papers:
            self._record_index = (papers, LibraryIndex(self._database.search_papers()))
        return self._record_index[1].find(reference_from_record(record)) is not None

    def _add_online_records(self, records: Sequence[tuple]) -> str:
        """Add search results, given as (record, downloaded PDF or ''). Returns a message."""
        if self._refuse_if_read_only():
            return "The library is read-only."
        report = import_references(
            self._database, self._storage,
            [reference_from_record(record, pdf_path) for record, pdf_path in records],
        )
        for paper_id in report.added_ids:  # the details come from the publisher or archive
            paper = self._database.update_paper_metadata(paper_id, metadata_verified=True)
            assign_citation_keys(self._database, [paper])
        self._text_index_queue.enqueue(report.attached_ids)
        self._ai_queue.enqueue(report.attached_ids)
        if report.paper_ids:
            self._show_whole_library(report.paper_ids[-1])
        parts = [f"{len(report.added_ids)} added"]
        if report.completed_ids or report.unchanged_ids:
            parts.append(f"{len(report.completed_ids + report.unchanged_ids)} already in the library")
        if report.attached_ids:
            count = len(report.attached_ids)
            parts.append(f"{count} PDF{'' if count == 1 else 's'} saved")
        return ", ".join(parts) + ". " + " ".join(report.file_problems)

    # -------------------------------------------------------- duplicates and checks

    def _merge_duplicates(self) -> None:
        if self._refuse_if_read_only() or not self._resolve_unsaved_changes():
            return
        ignored = set(json.loads(self._database.get_setting(_NOT_DUPLICATES_SETTING_KEY, "[]")))
        groups = find_duplicate_groups(self._database.search_papers(), ignored)
        if not groups:
            self._show_status("No duplicates were found.")
            return
        dialog = MergeDuplicatesDialog(
            groups,
            lambda paper_id: len(self._database.list_annotations(paper_id)),
            self._merge_papers,
            self._remember_not_duplicates,
            self,
        )
        dialog.exec()
        dialog.deleteLater()
        self._refresh_everything()

    def _remember_not_duplicates(self, paper_ids: Sequence[int]) -> None:
        pairs = set(json.loads(self._database.get_setting(_NOT_DUPLICATES_SETTING_KEY, "[]")))
        pairs.update(pair_key(a, b) for a in paper_ids for b in paper_ids if a != b)
        self._database.set_setting(_NOT_DUPLICATES_SETTING_KEY, json.dumps(sorted(pairs)))

    def _merge_papers(self, kept_id: int, other_ids: list[int], changes: dict) -> bool:
        if self._refuse_if_read_only():
            return False
        others = [self._database.get_paper(paper_id) for paper_id in other_ids]
        # Looked up first: these records go with the papers.
        markdown_paths = [
            self._markdown_library.path_for(paper_id)
            for paper_id in other_ids
            if not self._markdown_library.is_edited(paper_id)
        ]
        if self._displayed_paper_id in other_ids:
            self._viewer.close_document()
            self._displayed_paper_id = None
        try:
            self._database.merge_papers(kept_id, other_ids, **changes)
        except Exception as error:  # nothing was changed
            QMessageBox.warning(self, APPLICATION_NAME, f"Could not merge:\n\n{error}")
            return False
        for path in markdown_paths:
            if path is not None:
                path.unlink(missing_ok=True)
        left_behind = [
            paper.file_path for paper in others
            if paper.has_pdf and Path(paper.file_path).exists()
            and not QFile.moveToTrash(paper.file_path)[0]
        ]
        self._markdown_library.refresh_details([kept_id])
        if left_behind:
            QMessageBox.information(
                self,
                APPLICATION_NAME,
                "Merged. These PDFs could not be moved to the trash and are still in the "
                "library folder:\n\n" + "\n".join(left_behind),
            )
        else:
            self._show_status(f"Merged {len(others) + 1} references into one.")
        return True

    def _check_references(self) -> None:
        if self._problems_dialog is None:
            self._problems_dialog = ReferenceProblemsDialog(self)
            self._problems_dialog.paper_requested.connect(self._open_reference)
        self._problems_dialog.set_problems(check_references(self._database.search_papers()))
        self._problems_dialog.show()
        self._problems_dialog.raise_()

    def _open_reference(self, paper_id: int) -> None:
        """Select a reference in the list, wherever it is filed, and show its details."""
        if self._paper_model.row_of_paper(paper_id) >= 0:
            self._refresh_paper_list(select_paper_id=paper_id)
        else:
            self._show_whole_library(paper_id)
        self._document_tabs.setCurrentIndex(_DETAILS_TAB)

    def _import_batch(
        self, pdf_paths: Sequence[Path], tally: "_ImportTally", allow_similar: bool
    ) -> None:
        progress = QProgressDialog("Importing PDFs\u2026", "Cancel", 0, len(pdf_paths), self)
        progress.setWindowTitle(APPLICATION_NAME)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(700)
        for index, pdf_path in enumerate(pdf_paths):
            progress.setValue(index)
            if progress.wasCanceled():
                break
            try:
                outcome = self._storage.import_pdf(pdf_path, self._database, allow_similar)
            except LibraryStorageError as error:
                tally.failures.append(str(error))
                continue
            if outcome.is_similar:
                tally.similar_paths.append(pdf_path)
                continue
            tally.last_paper_id = outcome.paper.paper_id
            if outcome.is_duplicate:
                tally.duplicate_count += 1
            else:
                tally.new_papers.append(outcome.paper)
        progress.setValue(len(pdf_paths))

    # ------------------------------------------------------ automatic DOI lookup

    def _is_automatic_lookup_enabled(self) -> bool:
        return self._database.get_setting(_AUTOMATIC_LOOKUP_SETTING_KEY, "1") == "1"

    def _set_automatic_lookup_enabled(self, enabled: bool) -> None:
        self._database.set_setting(_AUTOMATIC_LOOKUP_SETTING_KEY, "1" if enabled else "0")
        self._show_status(
            "New papers with a DOI or arXiv number will be looked up online."
            if enabled
            else "Automatic lookup is off. Nothing is sent to the internet on import."
        )

    def _look_up_arxiv_paper(self, paper: Paper) -> None:
        """Papers from arXiv seldom contain a DOI, but have their number on page one."""
        if (
            self._is_read_only
            or paper.metadata_verified
            or paper.doi
            or not self._is_automatic_lookup_enabled()
        ):
            return
        first_page = self._database.get_page_texts(paper.paper_id, [0]).get(0, "")
        number = find_arxiv_number(first_page)
        if number:
            self._doi_queue.enqueue(paper.paper_id, f"arXiv:{number}")

    def _on_automatic_lookup_succeeded(self, paper_id: int, record) -> None:
        """Fill in a new paper's details from an online record, if the record is really its own."""
        try:
            paper = self._database.get_paper(paper_id)
        except RecordNotFoundError:
            return
        if paper.metadata_verified:
            return
        opening_text = " ".join(self._database.get_page_texts(paper_id, [0, 1]).values())
        if not opening_text.strip() and paper.has_pdf:
            reader = PdfDocumentService()
            try:
                reader.open(paper.file_path)
                opening_text = " ".join(
                    reader.get_page_text(n) for n in range(min(2, reader.page_count))
                )
            except PdfDocumentError:
                return
            finally:
                reader.close()
        if not opening_text.strip():
            return  # a scan that has not been read yet; nothing to check against
        if not title_matches_text(record.title, opening_text):
            self._show_status(
                f"The DOI found in \u201c{paper.title}\u201d belongs to another work; "
                "its details were left for you to check."
            )
            return

        changes = {
            "title": record.title,
            "authors": record.authors,
            "publication_year": record.publication_year,
            "journal": record.journal,
            "volume": record.volume,
            "issue": record.issue,
            "pages": record.pages,
            "publisher": record.publisher,
            "doi": record.doi,
            "entry_type": record.entry_type,
            "extra_fields": {**record.extra_fields, **paper.extra_fields},
        }
        changes = {name: value for name, value in changes.items() if value}
        changes["metadata_verified"] = True
        updated_paper = self._database.update_paper_metadata(paper_id, **changes)
        assign_citation_keys(self._database, [updated_paper])
        self._markdown_library.refresh_details([paper_id])
        self._tidy_file_names(quiet=True)
        selected_paper = self._selected_paper()
        is_selected = selected_paper is not None and selected_paper.paper_id == paper_id
        self._refresh_everything(reload_inspector=is_selected)
        self._show_status(f"Details confirmed from {record.source}: \u201c{record.title}\u201d")

    # --------------------------------------------------------------------- chat

    def _save_chat_model(self, model_name: str) -> None:
        self._app_settings.chat_model = model_name
        if self._settings_store is not None:
            self._settings_store.save(self._app_settings)

    def _save_summary_language(self, language: str) -> None:
        self._app_settings.summary_language = language
        self._save_app_settings()

    def _show_cited_page(self, paper_id: int, page_number: int) -> None:
        """Open the paper and page a chat answer refers to."""
        if paper_id != self._displayed_paper_id:
            try:
                self._database.get_paper(paper_id)
            except RecordNotFoundError:
                self._show_status("That paper is no longer in the library.")
                return
            if self._paper_model.row_of_paper(paper_id) >= 0:
                self._refresh_paper_list(select_paper_id=paper_id)
            else:
                self._show_whole_library(paper_id)
        if paper_id == self._displayed_paper_id and self._viewer.document_service.is_open:
            self._viewer.go_to_page(page_number)

    # --------------------------------------------------------------- file names

    def _tidy_file_names(self, quiet: bool = False) -> None:
        """Rename library PDFs to Author_Year_Title.pdf where the details are known."""
        if self._is_read_only:
            return
        renamed_files = self._storage.tidy_file_names(self._database)
        if self._displayed_paper_id in renamed_files:
            self._viewer.document_service.set_file_path(renamed_files[self._displayed_paper_id])
        if quiet:
            return
        if renamed_files:
            self._refresh_paper_list(reload_inspector=False)
            count = len(renamed_files)
            self._show_status(f"Renamed {count} file{'' if count == 1 else 's'}.")
        else:
            self._show_status(
                "Nothing to rename. A file is renamed once its paper has an author, year and title."
            )

    # ----------------------------------------------------------------- Markdown

    def _is_automatic_markdown_enabled(self) -> bool:
        return self._database.get_setting(_AUTOMATIC_MARKDOWN_SETTING_KEY, "1") == "1"

    def _set_automatic_markdown_enabled(self, enabled: bool) -> None:
        self._database.set_setting(_AUTOMATIC_MARKDOWN_SETTING_KEY, "1" if enabled else "0")
        self._show_status(
            "New PDFs will be converted to Markdown."
            if enabled
            else "New PDFs will not be converted to Markdown."
        )

    def _on_markdown_indicator_changed(self, text: str) -> None:
        self._markdown_indicator_label.setText(text)
        self._stop_converting_action.setEnabled(bool(text))

    def _convert_all_to_markdown(self) -> None:
        """Convert every PDF that has no Markdown file yet."""
        if self._refuse_if_read_only():
            return
        papers = self._database.search_papers()
        waiting = [p.paper_id for p in papers if self._markdown_library.needs_conversion(p)]
        scans = sum(
            1 for p in papers
            if p.paper_id not in waiting
            and (record := self._database.get_markdown_file(p.paper_id)) is not None
            and record.status == "needs_ocr"
        )
        scan_text = (
            f" {scans} scanned PDF{'' if scans == 1 else 's'} need Tesseract OCR first."
            if scans else ""
        )
        if not waiting:
            self._show_status(f"There is nothing new to convert.{scan_text}")
            return
        count = len(waiting)
        self._show_status(
            f"Converting {count} PDF{'' if count == 1 else 's'} to Markdown.{scan_text}"
        )
        self._markdown_queue.enqueue(waiting)

    def _convert_to_markdown(self, papers: Sequence[Paper]) -> None:
        """Convert these papers, again if need be; asks before replacing edited files."""
        if self._refuse_if_read_only():
            return
        papers = [paper for paper in papers if paper.has_pdf]
        edited = [paper for paper in papers if self._markdown_library.is_edited(paper.paper_id)]
        if edited:
            count = len(edited)
            answer = QMessageBox.question(
                self,
                APPLICATION_NAME,
                f"You have edited {count} of these Markdown files. Converting again replaces "
                "your changes.\n\nReplace them?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                edited_ids = {paper.paper_id for paper in edited}
                papers = [paper for paper in papers if paper.paper_id not in edited_ids]
        self._markdown_queue.enqueue([paper.paper_id for paper in papers])

    def _stop_converting(self) -> None:
        self._markdown_queue.stop()
        self._show_status("Stopped. Papers already converted are kept.")

    def _open_markdown(self, paper_id: int) -> None:
        path = self._markdown_library.path_for(paper_id)
        if path is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _convert_after_indexing(self, paper: Paper) -> None:
        """Convert a new paper, or one whose pages have changed, once its text is stored."""
        if self._is_read_only or not self._is_automatic_markdown_enabled():
            return
        record = self._database.get_markdown_file(paper.paper_id)
        pages_changed = (
            record is not None
            and record.status == "ready"
            and record.page_count != len(self._database.get_page_texts(paper.paper_id))
            and not self._markdown_library.is_edited(paper.paper_id)
        )
        if pages_changed or self._markdown_library.needs_conversion(paper):
            self._markdown_queue.enqueue([paper.paper_id])

    # ------------------------------------------------------------ document panels

    def _displayed_paper(self) -> Optional[Paper]:
        if self._displayed_paper_id is None:
            return None
        try:
            return self._database.get_paper(self._displayed_paper_id)
        except RecordNotFoundError:
            return None

    def _stored_page_text(self, page_number: int) -> str:
        """Text read by OCR for a page of the open paper, if there is any."""
        if self._displayed_paper_id is None:
            return ""
        stored = self._database.get_page_texts(self._displayed_paper_id, [page_number])
        return stored.get(page_number, "")

    def _update_annotations_panel(self) -> None:
        paper = self._displayed_paper()
        document_service = self._viewer.document_service
        if paper is None or not document_service.is_open:
            self._annotations_panel.set_annotations("", [])
        else:
            self._annotations_panel.set_annotations(
                paper.title, document_service.extract_annotations()
            )
        count = self._annotations_panel.annotation_count
        self._document_tabs.setTabText(
            _HIGHLIGHTS_TAB, f"Highlights ({count})" if count else "Highlights"
        )

    def _update_page_hits(self) -> None:
        search_text = self._search_field.text()
        hits = []
        if self._displayed_paper_id is not None:
            hits = self._database.search_pages(self._displayed_paper_id, search_text)
        self._page_hits_panel.set_hits(hits, search_text)
        self._document_tabs.setTabText(
            _SEARCH_HITS_TAB, f"Search Hits ({len(hits)})" if hits else "Search Hits"
        )

    def _show_page_hit(self, page_number: int) -> None:
        words = [word.strip('"') for word in self._search_field.text().split()]
        self._viewer.show_text_matches(page_number, [word for word in words if word])

    def _update_document_panels(self) -> None:
        self._update_annotations_panel()
        self._update_page_hits()
        self._summary_panel.set_paper(self._displayed_paper())
        self._chat_panel.set_paper(self._displayed_paper())

    def _on_paper_indexed(self, paper_id: int, ocr_page_count: int) -> None:
        if paper_id == self._displayed_paper_id:
            self._update_page_hits()
        try:
            paper = self._database.get_paper(paper_id)
        except RecordNotFoundError:
            return
        self._convert_after_indexing(paper)
        self._look_up_arxiv_paper(paper)
        if ocr_page_count and not paper.summary:
            # A scan has just become readable: let the AI catalogue it now.
            self._ai_queue.enqueue([paper_id])

    # ------------------------------------------------------------------ sharing

    def _add_share_actions(self, menu: QMenu, paper: Optional[Paper] = None) -> None:
        """Without ``paper``, the entries act on the reference selected when clicked."""
        menu.addAction("Copy PDF File").triggered.connect(
            lambda _checked=False: self._copy_pdf_file(paper)
        )
        menu.addAction("Save a Copy As\u2026").triggered.connect(
            lambda _checked=False: self._save_pdf_copy(paper)
        )

    def _pdf_ready_to_share(self, paper: Optional[Paper]) -> Optional[Paper]:
        """The paper to share, once any unsaved edits to it have been dealt with.

        Sharing uses the file on disk, so edits still waiting in the viewer
        would be missing from the copy unless they are saved first.
        """
        paper = paper or self._selected_paper()
        if paper is None:
            self._show_status("Select a reference first.")
            return None
        if paper.paper_id == self._displayed_paper_id and self._viewer.has_unsaved_changes:
            message_box = QMessageBox(self)
            message_box.setIcon(QMessageBox.Icon.Question)
            message_box.setWindowTitle(APPLICATION_NAME)
            message_box.setText("This PDF has highlights or other changes that are not saved yet.")
            message_box.setInformativeText("Save them first so the copy includes them?")
            save_button = message_box.addButton("Save First", QMessageBox.ButtonRole.AcceptRole)
            without_button = message_box.addButton(
                "Share Without Them", QMessageBox.ButtonRole.DestructiveRole
            )
            message_box.addButton(QMessageBox.StandardButton.Cancel)
            message_box.exec()
            clicked_button = message_box.clickedButton()
            if clicked_button is save_button:
                if not self._viewer.save_document():
                    return None
            elif clicked_button is not without_button:
                return None
        # Saving or mirroring may have changed the record; read it again.
        try:
            paper = self._database.get_paper(paper.paper_id)
        except RecordNotFoundError:
            return None
        if not paper.has_pdf or not Path(paper.file_path).exists():
            QMessageBox.warning(
                self,
                APPLICATION_NAME,
                "The PDF file for this reference could not be found."
                if paper.has_pdf
                else "This reference has no PDF.",
            )
            return None
        return paper

    def _copy_pdf_file(self, paper: Optional[Paper] = None) -> None:
        """Put the PDF on the clipboard as a file, ready to paste into an
        email, a chat or a folder."""
        paper = self._pdf_ready_to_share(paper)
        if paper is None:
            return
        mime_data = QMimeData()
        mime_data.setUrls([QUrl.fromLocalFile(paper.file_path)])
        QApplication.clipboard().setMimeData(mime_data)
        self._show_status("PDF copied. Paste it into an email, a chat or a folder (Ctrl+V).")

    def _save_pdf_copy(self, paper: Optional[Paper] = None) -> None:
        """Save a copy of the PDF, with its highlights and notes, wherever the user chooses."""
        paper = self._pdf_ready_to_share(paper)
        if paper is None:
            return
        source_path = Path(paper.file_path)
        suggested_name = (tidy_file_stem(paper) or source_path.stem) + ".pdf"
        file_path, _selected_filter = QFileDialog.getSaveFileName(
            self, "Save a Copy", suggested_name, "PDF files (*.pdf)"
        )
        if not file_path:
            return
        try:
            shutil.copy2(source_path, file_path)
        except shutil.SameFileError:
            self._show_status("That is the library's own copy; choose another location.")
            return
        except OSError as error:
            QMessageBox.warning(self, APPLICATION_NAME, f"Could not save the copy:\n\n{error}")
            return
        self._show_status(f"Copy saved as {Path(file_path).name}.")

    # ------------------------------------------------------------------- BibTeX

    def _copy_bibtex(self, paper: Optional[Paper] = None) -> None:
        """Copy the BibTeX entry of a paper (by default the selected one)."""
        paper = paper or self._selected_paper()
        if paper is None:
            self._show_status("Select a reference first.")
            return
        had_key = bool(paper.citation_key)
        [paper] = assign_citation_keys(self._database, [paper])
        if not had_key:
            self._markdown_library.refresh_details([paper.paper_id])
        QApplication.clipboard().setText(format_bibtex_entry(paper))
        self._refresh_after_key_assignment()
        reminder = "" if paper.metadata_verified else " Its details are not marked as verified."
        self._show_status(f"BibTeX entry copied.{reminder}")

    def _export_bibtex(self) -> None:
        papers = self._paper_model.all_papers()
        if not papers:
            self._show_status("There are no references in the list to export.")
            return
        self._write_bibtex_file(papers, "references.bib")

    def _write_bibtex_file(self, papers: Sequence[Paper], suggested_name: str) -> None:
        """Ask where to save a .bib file of these references, then write it."""
        file_path, _selected_filter = QFileDialog.getSaveFileName(
            self, "Export BibTeX", suggested_name, "BibTeX files (*.bib)"
        )
        if not file_path:
            return
        without_key = [paper.paper_id for paper in papers if not paper.citation_key]
        papers = assign_citation_keys(self._database, papers)
        self._markdown_library.refresh_details(without_key)
        self._refresh_after_key_assignment()
        try:
            Path(file_path).write_text(export_bibtex(papers), encoding="utf-8")
        except OSError as error:
            QMessageBox.warning(self, APPLICATION_NAME, f"Could not write the file:\n\n{error}")
            return
        count = len(papers)
        unverified = sum(1 for paper in papers if not paper.metadata_verified)
        reminder = (
            f" {unverified} {'has' if unverified == 1 else 'have'} details not marked as verified."
            if unverified else ""
        )
        self._show_status(
            f"Exported {count} reference{'' if count == 1 else 's'} to "
            f"{Path(file_path).name}.{reminder}",
            10000,
        )

    # ------------------------------------------------- citing in a manuscript

    def _save_app_settings(self) -> None:
        if self._settings_store is not None:
            self._settings_store.save(self._app_settings)

    def _set_cite_command(self, command: str) -> None:
        self._app_settings.cite_command = command
        self._save_app_settings()

    def _cite_text(self, paper_ids: Sequence[int]) -> str:
        papers = [self._database.get_paper(paper_id) for paper_id in paper_ids]
        return format_cite_command(
            self._app_settings.cite_command, suggest_citation_keys(self._database, papers)
        )

    def _fix_cited_keys(self, paper_ids: Sequence[int]) -> None:
        """The keys are in a manuscript now, so they must not change any more."""
        papers = [self._database.get_paper(paper_id) for paper_id in paper_ids]
        without_key = [paper.paper_id for paper in papers if not paper.citation_key]
        if without_key and not self._is_read_only:
            assign_citation_keys(self._database, papers)
            self._markdown_library.refresh_details(without_key)
            self._refresh_after_key_assignment()

    def _copy_cite(self, papers: Optional[Sequence[Paper]] = None) -> None:
        papers = papers or self._selected_papers()
        if not papers:
            self._show_status("Select a reference first.")
            return
        paper_ids = [paper.paper_id for paper in papers]
        text = self._cite_text(paper_ids)
        self._fix_cited_keys(paper_ids)
        QApplication.clipboard().setText(text)
        self._show_status(f"Copied {text}")

    def _show_formatted_citations(self, papers: Optional[Sequence[Paper]] = None) -> None:
        papers = papers if papers is not None else self._selected_papers()
        if not papers:
            self._show_status("Select one or more references first.")
            return
        dialog = CitationDialog(papers, self._app_settings.citation_style, self)

        def remember(style_name: str) -> None:
            self._app_settings.citation_style = style_name
            self._save_app_settings()

        dialog.style_chosen.connect(remember)
        dialog.exec()
        dialog.deleteLater()

    def _link_bib_file(self, collection_id: int) -> None:
        collection = self._database.get_collection(collection_id)
        file_path, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "Keep a .bib File Up to Date",
            sanitize_file_name(collection.name, "references") + ".bib",
            "BibTeX files (*.bib)",
        )
        if not file_path:
            return
        path = Path(file_path)
        if path.exists() and path.stat().st_size:
            # The save window has asked about replacing it; keep the old one all the same.
            path.rename(unique_file_path(path.parent, f"{path.stem} (before ShodhKosha)", ".bib"))
        self._bib_links.set(collection_id, path)
        self._store_bib_links()
        self._update_linked_bib_files()
        if path.exists():
            self._show_status(f"{path.name} will follow \u201c{collection.name}\u201d.", 10000)

    def _unlink_bib_file(self, collection_id: int) -> None:
        self._bib_links.remove(collection_id)
        self._store_bib_links()
        self._show_status("The .bib file stays, but is no longer updated.")

    def _store_bib_links(self) -> None:
        self._app_settings.bib_links = self._bib_links.to_text()
        self._save_app_settings()

    def _update_linked_bib_files(self) -> None:
        """Write every linked .bib file whose collection has changed."""
        names = {c.collection_id: c.name for c in self._database.list_collections()}
        for collection_id, path in self._bib_links.all().items():
            if collection_id not in names:
                continue  # deleted, or in a backup that is older than the collection
            papers = self._database.list_collection_papers(collection_id)
            without_key = [paper.paper_id for paper in papers if not paper.citation_key]
            papers = assign_citation_keys(self._database, papers)
            if without_key and not self._is_read_only:
                self._markdown_library.refresh_details(without_key)
                self._inspector.refresh_citation_key()
            try:
                write_linked_file(path, papers, names[collection_id])
            except (OSError, NotOurFileError) as error:
                if collection_id not in self._bib_problems:
                    self._show_status(f"{path.name} was not updated: {error}", 15000)
                self._bib_problems.add(collection_id)
            else:
                self._bib_problems.discard(collection_id)

    def _refresh_after_key_assignment(self) -> None:
        """Show newly fixed citation keys, without touching details being typed."""
        self._refresh_paper_list(reload_inspector=False)
        self._inspector.refresh_citation_key()

    # ---------------------------------------------------------------- AI filing

    def _queue_for_analysis(self, paper_ids: Sequence[int]) -> None:
        if self._refuse_if_read_only():
            return
        if not paper_ids:
            self._show_status("There is nothing to analyze.")
            return
        count = len(paper_ids)
        self._show_status(f"Queued {count} paper{'' if count == 1 else 's'} for AI analysis.")
        self._ai_queue.enqueue(paper_ids)

    def _analyze_selected_paper(self) -> None:
        paper = self._selected_paper()
        if paper is None:
            self._show_status("Select a reference first.")
            return
        self._queue_for_analysis([paper.paper_id])

    def _analyze_papers_without_summary(self) -> None:
        self._queue_for_analysis(
            [paper.paper_id for paper in self._database.search_papers() if not paper.summary]
        )

    def _offer_new_model(self, model_name: str) -> None:
        if self._database.read_only:
            return
        answer = QMessageBox.question(
            self,
            "AI Model",
            f"{model_name} is ready.\n\nUse it for summaries and filing from now on? You can change "
            "this under Tools > Choose AI Model. The Chat tab has its own choice.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._database.set_setting(MODEL_SETTING_KEY, model_name)
            self._show_status(f"AI model: {model_name}.")

    def _choose_ai_model(self) -> None:
        try:
            installed = list_local_chat_models(create_local_client(timeout_seconds=5))
        except Exception:  # Ollama is not running, or not installed
            self._show_status("Ollama is not running. Start or install it under Tools > AI Setup.")
            return
        if not installed:
            self._show_status("No models are installed. Download one under Tools > AI Setup.")
            return
        automatic_label = "Automatic (use an installed model)"
        labels = [automatic_label, *installed]
        current_model = self._database.get_setting(MODEL_SETTING_KEY, AUTOMATIC_MODEL)
        label, accepted = QInputDialog.getItem(
            self,
            "AI Model",
            "Model for summaries and filing:",
            labels,
            labels.index(current_model) if current_model in installed else 0,
            False,
        )
        if accepted:
            self._database.set_setting(
                MODEL_SETTING_KEY, AUTOMATIC_MODEL if label == automatic_label else label
            )
            self._show_status(f"AI model: {label}.")

    def _on_paper_analyzed(self, paper_id: int) -> None:
        self._markdown_library.refresh_details([paper_id])
        self._synchronize_file_locations()
        selected_paper = self._selected_paper()
        is_selected = selected_paper is not None and selected_paper.paper_id == paper_id
        self._refresh_everything(reload_inspector=is_selected)

    # ----------------------------------------------------------- folder mirroring

    def _is_mirroring_enabled(self) -> bool:
        return self._database.get_setting(_MIRROR_SETTING_KEY, "0") == "1"

    def _set_mirroring_enabled(self, enabled: bool) -> None:
        self._database.set_setting(_MIRROR_SETTING_KEY, "1" if enabled else "0")
        if enabled:
            self._synchronize_file_locations()
            self._refresh_paper_list(reload_inspector=False)
            self._show_status("PDF files are now arranged in folders on disk.")
        else:
            self._show_status("Folder mirroring is off. Files stay where they are.")

    def _synchronize_file_locations(self) -> None:
        """With mirroring on, move PDFs so the disk matches the library's folders."""
        if self._is_read_only or not self._is_mirroring_enabled():
            return
        outcome = self._storage.mirror_folders(self._database)
        if self._displayed_paper_id in outcome.moved_files:
            self._viewer.document_service.set_file_path(
                outcome.moved_files[self._displayed_paper_id]
            )
        if outcome.failed_file_names:
            count = len(outcome.failed_file_names)
            self._show_status(
                f"{count} file{'' if count == 1 else 's'} could not be moved "
                "(open in another program?). They will be moved next time."
            )

    @staticmethod
    def _import_paths_from_event(event) -> list[str]:
        """PDF files and folders being dragged onto the window."""
        mime_data = event.mimeData()
        if not mime_data.hasUrls():
            return []
        paths = [url.toLocalFile() for url in mime_data.urls() if url.isLocalFile()]
        suffixes = (".pdf", *_BIBLIOGRAPHY_SUFFIXES)
        return [path for path in paths if path.lower().endswith(suffixes) or Path(path).is_dir()]

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if not self._is_read_only and self._import_paths_from_event(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if not self._is_read_only and self._import_paths_from_event(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:  # noqa: N802
        paths = self._import_paths_from_event(event)
        if paths:
            event.acceptProposedAction()
            bibliographies = [p for p in paths if p.lower().endswith(_BIBLIOGRAPHY_SUFFIXES)]
            others = [path for path in paths if path not in bibliographies]
            if others:
                self.import_files(others)
            for path in bibliographies:
                self.import_bibliography(Path(path))
        else:
            event.ignore()
