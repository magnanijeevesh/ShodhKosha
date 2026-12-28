# ShodhKosha

An offline academic reference manager for Mac and Windows.

- **Import** PDFs by drag and drop, file or whole folder, with duplicate detection.
- **Local AI** summarises, tags and files each paper into folders (Ollama).
- **Search** every page of every paper, including scanned ones (Tesseract OCR).
- **Read and annotate**: highlights, notes, text boxes, pen and arrows, saved
  safely into the PDF. Dark pages and read-aloud included.
- **Study cards** written by the local AI, exportable to Anki.
- **BibTeX** for one reference or a whole filtered list.
- **Collections**: nestable groups of references (for example one per
  manuscript), each exportable as a `.bib` file for Overleaf or any LaTeX project.
- **Small-group sharing**: keep the library in a shared OneDrive, Dropbox or
  network folder. One person edits at a time; everyone else gets a read-only
  view that says who is editing. Automatic backups every session.

Everything runs on your computer. The only internet use is the DOI lookup,
which sends a paper's DOI to Crossref and can be switched off.

## Install with one line

Mac (Apple silicon, macOS 14.4 or newer), in Terminal:

    curl -fsSL https://github.com/magnanijeevesh/ShodhKosha/releases/latest/download/install.sh | bash

Windows, in PowerShell:

    irm https://github.com/magnanijeevesh/ShodhKosha/releases/latest/download/install.ps1 | iex

Then open ShodhKosha like any other application. Run the same line again to update.
Everything it needs is included, also OCR for scanned PDFs; Python is not required.
The AI (Ollama and its models) is optional and is not installed.

To run it from the source code instead: **[INSTALL.md](INSTALL.md)**

## Setup (Windows)

    python -m venv .venv
    .venv\Scripts\Activate.ps1
    pip install -r requirements.txt

For AI filing, install Ollama from https://ollama.com and run once:

    ollama pull llama3.2

For scanned PDFs, install Tesseract OCR (optional). ShodhKosha finds it in
`C:\Program Files\Tesseract-OCR` or on the PATH:

    winget install UB-Mannheim.TesseractOCR

## Run

    python -m shodhkosha

## Test

    python -m unittest discover tests -v

## Where things are kept

The library folder is chosen on first run (default `C:\Users\<you>\ShodhKosha Library`)
and can be changed with **Library > Choose Library Folder**:

    <library folder>\
        library.sqlite3     the database
        papers\             the library's copy of every imported PDF
        backups\            the last 10 copies of the database, one per editing session
        library.lock        present while someone is editing (name, computer, heartbeat)

Back up that folder to back up the whole library. **Library > Restore from
Backup** puts the database back as it was at an earlier session.

Personal settings (which library to open, your name, light or dark theme) are
kept outside the library, in `%APPDATA%\ShodhKosha\settings.json`.

## Sharing a library

1. Put the library folder somewhere everyone can reach: a shared OneDrive or
   Dropbox folder, or a network drive.
2. Each person runs ShodhKosha, enters their name, and chooses that folder
   with **Library > Choose Library Folder**.
3. The first person to open it edits; the status bar says "Editing as <name>".
   Anyone else gets a read-only view ("Read-only · <name> is editing") and can
   still browse, search, read, copy BibTeX, export and share PDFs.
4. Closing ShodhKosha frees the library. Others choose **Library > Reopen
   Library** to start editing, or to load the newest changes.

If a computer crashes or goes offline while editing, its lock goes stale after
10 minutes and the next person is offered to take over. There is no server,
account or password: the lock stops colleagues overwriting each other's work
by accident; it is not a security boundary.

## Collections

Right-click **Collections** in the sidebar to make one (and subcollections
inside it). Add references by dragging them onto a collection, or right-click
a reference > **Add to Collection**; select several with Ctrl or Shift first.
A reference can be in any number of collections. Right-click a collection >
**Export to BibTeX** saves exactly its references as a `.bib` file to upload
to Overleaf.

## Code layout

| File | Purpose |
|---|---|
| `__main__.py` | Starts the application |
| `main_window.py` | Three-pane window, import, menus |
| `pdf_viewer_widget.py` | PDF viewing, selection and annotation tools |
| `metadata_inspector_widget.py` | Details form and DOI lookup button |
| `theme.py` | Light and dark appearance |
| `library_database.py` | SQLite schema and all queries |
| `library_storage.py` | Importing files and mirroring folders on disk |
| `library_lock.py` | One-editor-at-a-time lock, heartbeat and backups |
| `library_session.py` | Opening a library read-write or read-only |
| `app_settings.py` | Per-user settings kept outside the library |
| `pdf_document_service.py` | PyMuPDF rendering, annotations, safe saving |
| `paper_analysis.py` | AI prompt, schema and filing rules |
| `ai_analysis_worker.py` | Background queue for AI analysis |
| `doi_lookup.py`, `doi_lookup_worker.py` | Crossref lookup |
| `bibtex_formatter.py` | BibTeX entries and .bib export |
| `text_index_queue.py` | Background full-text indexing and OCR of scans |
| `document_panels.py` | Highlights and search-hit lists |
| `annotation_export.py` | Highlights and notes as Markdown |
| `study_cards.py`, `study_cards_widget.py` | AI study cards and Anki export |
| `run_shodhkosha.py` (top folder) | Entry point for building the .exe |

## License

ShodhKosha is free software released under the GNU Affero General Public
License, version 3. See [LICENSE](LICENSE).

It is built on PyQt6 (GPL v3) and PyMuPDF (AGPL v3). If you distribute
ShodhKosha or a modified version, you must make the source code available
under the same license.
