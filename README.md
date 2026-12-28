# ShodhKosha

An offline academic reference manager for Mac and Windows: collect papers, read
and annotate them, cite them, and ask questions about them with a local AI.

## Install with one line

**Mac** (Apple silicon, macOS 14.4 or newer), in Terminal:

```
curl -fsSL https://github.com/magnanijeevesh/ShodhKosha/releases/latest/download/install.sh | bash
```

**Windows** (64-bit), in PowerShell:

```
irm https://github.com/magnanijeevesh/ShodhKosha/releases/latest/download/install.ps1 | iex
```

Then open ShodhKosha like any other application. Run the same line again to update;
your library is not touched. Everything it needs is included, also OCR for scanned
PDFs. The AI is optional, see [below](#optional-ai). You can also download the
application from the [releases page](https://github.com/magnanijeevesh/ShodhKosha/releases/latest).

## What it does

- **Import** PDFs by drag and drop, file or whole folder, with duplicate detection.
- **Import .bib and RIS files** from JabRef, Zotero or a publisher, with the PDFs
  they point to. BibTeX fields ShodhKosha does not use are kept for export.
- **Find papers online** in Crossref, arXiv and PubMed, or add one by DOI, arXiv
  number, PMID or ISBN, with the free PDF from arXiv.
- **Find and merge duplicates**, and list references with missing or odd details.
- **Local AI** summarises, tags and files each paper into folders (Ollama).
- **Search** every page of every paper, including scanned ones (Tesseract OCR).
- **Read and annotate**: highlights, notes, text boxes, pen and arrows, saved
  safely into the PDF. Dark pages and read-aloud included.
- **Markdown** copy of every PDF, ready for Obsidian or any editor.
- **Chat** with a paper, a collection or the whole library. Answers come from a
  local Ollama model, or from Hermes Agent limited to your library, and link to
  the pages they cite.
- **Long summary in 20 languages** (English, Hinglish, Hindi, Spanish and more): a
  section-by-section scientific summary of a paper, written by the local AI, with
  links to the pages.
- **Cite**: copy `\cite{key}` or drag references into your editor, formatted
  citations in seven styles (APA, IEEE, Nature, ACS, Vancouver, MLA, Chicago), and
  BibTeX with citation keys that stay the same once given.
- **Collections**: nestable groups of references (for example one per
  manuscript), each exportable as a `.bib` file for Overleaf or any LaTeX project,
  or kept up to date in your project folder automatically.
- **Reading status, priority and stars**, and **smart collections** that fill
  themselves by rules (words, author, tags, year, status, stars and more).
- **Small-group sharing**: keep the library in a shared OneDrive, Dropbox or
  network folder. One person edits at a time; everyone else gets a read-only
  view that says who is editing. Automatic backups every session.

Your papers, notes and questions stay on your computer. The internet is used only
to look up a paper's details from its DOI, arXiv number, PMID or ISBN (automatic
for new papers, can be switched off), for the searches you make under Find Papers
Online, to download AI models you choose, and by Hermes Agent (optional), which
downloads its own components and checks for its updates.

## Optional AI

Everything else works without it. To use tags, summaries and chat, open
**Tools > AI Setup (Optional)**:

1. **Install Ollama**, the free program that runs AI models on your computer.
2. **Download AI Model**: Qwen, Gemma, Llama, Mistral, DeepSeek or Phi, each with its
   size and the memory it needs, or any other Ollama chat model by name. Models that
   run in the cloud are refused, so your papers stay on your computer.
3. **Install Hermes** if you want it: an assistant that searches your library in
   several steps.

Choose the model for summaries and filing under **Tools > Choose AI Model**; the Chat
tab has its own choice. **Update Installed Model** gets the newest version of a model.

## Where things are kept

The library folder is chosen on first run (default: `ShodhKosha Library` in your
home folder) and can be changed with **Library > Choose Library Folder**:

    <library folder>\
        library.sqlite3     the database
        papers\             the library's copy of every imported PDF
        markdown\           a Markdown copy of every PDF
        backups\            the last 10 copies of the database, one per editing session
        library.lock        present while someone is editing (name, computer, heartbeat)

Back up that folder to back up the whole library. **Library > Restore from
Backup** puts the database back as it was at an earlier session.

Personal settings (which library to open, your name, light or dark theme) and
your chats are kept outside the library, in `%APPDATA%\ShodhKosha` (on a Mac,
`~/Library/Application Support/ShodhKosha`).

When a new version changes the database format, the old database is first saved
as `backups\before-upgrade-from-version-N.sqlite3`. **Everyone sharing a library
must update ShodhKosha together:** older versions cannot open an upgraded library.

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
a reference > **Add to Collection**; select several with Ctrl (Cmd on a Mac) or Shift first.
A reference can be in any number of collections. Right-click a collection >
**Export to BibTeX** saves exactly its references as a `.bib` file to upload
to Overleaf.

## Reading status, stars and smart collections

Right-click references to set their reading status, priority or stars; the Read
and Stars columns show them. Right-click the column titles to choose which columns
to see. These marks are part of the library, so in a shared library everyone sees
the same ones.

Right-click **Smart Collections** in the sidebar to make a collection from rules,
for example "to read, high priority, since 2022". It always holds whatever matches.

## Citing in a manuscript

- **LaTeX and Markdown editors:** drag references from the list into the editor, or
  use **Cite > Copy \cite** (Ctrl+Shift+K, on a Mac Cmd+Shift+K). Choose `\citep`, `\autocite`, `[@key]`
  and others under **Cite > Citation Command**.
- **A .bib file that follows a collection:** right-click the collection > **Keep a
  .bib File Up to Date** and save it next to your `.tex` file. It is rewritten
  whenever the collection changes while ShodhKosha is open. A file already there is
  renamed, not lost. The link belongs to your computer, not to the shared library.
- **Word and other editors:** select references, then **Cite > Formatted Citations**.
  Italics and bold are kept when pasting. Titles keep the capitals they were stored
  with and journal names are not abbreviated, so check them against your journal.

## Finding papers online

**Find Papers Online** searches Crossref, arXiv and PubMed at once and shows the
abstract where there is one. Results you already have are marked. **Add with PDF**
also downloads the PDF of arXiv papers; for others, add the reference and then
right-click it > **Attach PDF**. If an arXiv paper has been published, the journal's
details are used and the arXiv number is kept.

## Import, duplicates and checks

**Tools > Import .bib or RIS File** (or drop the file on the window) adds its
references to the library and to a collection named after the file. References
you already have are not added twice: only their empty fields are filled in.
Citation keys are kept; if one is already taken, the new key is reported. PDFs
named in the file are copied, never moved.

**Tools > Find and Merge Duplicates** compares likely duplicates side by side;
click the value to keep in each row. PDFs that are not kept go to the computer's
trash. **Tools > Check References** lists missing authors, years or journals,
malformed DOIs and missing files.

## Markdown

New PDFs are converted in the background. For papers already in the library use
**Tools > Convert All PDFs to Markdown**. Each file starts with the paper's
details and marks every page with `<!-- page N -->`. A file you edit is yours:
ShodhKosha no longer updates, renames or deletes it unless you convert it again.
Equations often come out rough.

## Long summary

Open a paper, choose a language in the **Summary** tab and press
**Write Summary**. A paper can have one in each language. The local AI reads the
whole paper and writes seven sections: overview, background and research gap,
method, results with numbers, the science behind them, limitations, key terms and
takeaways. A 15-page paper took about four minutes on an M1 Pro with a 9B model.

Each fact links to its page, and numbers that do not occur in the paper are listed
at the top. Check anything important against the paper: larger models make fewer
mistakes, and small ones are weaker in some languages.

(This replaced the study cards. Cards made earlier stay in the library file but
are no longer shown.)

## Chat

The **Chat** tab answers from the pages that best match your question, not from
whole papers, so ask with specific words and check the linked pages. The first
word can take half a minute on a laptop.

**Hermes Agent (library only)** appears in the model list if Hermes is installed.
It searches in several steps and is slower. ShodhKosha gives it a private folder
of its own (about 750 MB, set up with your first question) and does not touch your
normal Hermes. It is offered three read-only library tools, and every request it
makes to the model passes through ShodhKosha, which refuses any other tool: no
terminal, files or web. It is not available in the Windows .exe build.

## Future plans

Journal abbreviations, more citation styles, citations in Word, a browser button and
more: see [ROADMAP.md](ROADMAP.md).

## Run from the source code

You need Python 3.12 or newer. On a Mac:

    git clone https://github.com/magnanijeevesh/ShodhKosha.git
    cd ShodhKosha
    python3 -m venv .venv
    .venv/bin/python -m pip install -r requirements.txt
    .venv/bin/python -m shodhkosha

On Windows follow **[INSTALL.md](INSTALL.md)**, which also explains how to build the
application. From the source code, scanned PDFs need Tesseract OCR installed
separately. Run the tests with `python -m unittest discover tests`.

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
| `citation_keys.py` | Permanent citation keys |
| `markdown_converter.py`, `markdown_library.py`, `markdown_queue.py` | PDF to Markdown, the `markdown` folder, background queue |
| `local_models.py` | Choosing an installed Ollama model |
| `library_retrieval.py` | Finding the pages that bear on a question |
| `library_chat.py`, `chat_widget.py`, `chat_history.py` | Chat prompt and citations, Chat tab, private history |
| `hermes_assistant.py`, `library_mcp_server.py`, `model_gate.py` | Hermes: private setup, read-only tools, tool gate |
| `bibliography_import.py`, `reference_import.py` | Reading .bib and RIS files, adding them to the library |
| `library_check.py`, `library_check_dialogs.py` | Duplicates, merging and reference checks |
| `doi_lookup.py`, `doi_lookup_worker.py` | Crossref lookup and its background queue |
| `citation_styles.py`, `citation_dialog.py` | Formatted citations and their window |
| `bib_file_links.py` | .bib files that follow a collection |
| `smart_collection_dialog.py` | Rules of a smart collection |
| `online_lookup.py`, `online_search_dialog.py` | arXiv, PubMed and ISBN lookup, search window |
| `bibtex_formatter.py` | BibTeX entries and .bib export |
| `text_index_queue.py` | Background full-text indexing and OCR of scans |
| `document_panels.py` | Highlights and search-hit lists |
| `annotation_export.py` | Highlights and notes as Markdown |
| `deep_summary.py`, `deep_summary_widget.py` | Long summary of a paper |
| `summary_languages.py` | Languages and section headings of the long summary |
| `ai_setup.py`, `ai_setup_menu.py` | Optional setup: Ollama, AI models by maker or name, updates, Hermes |
| `run_shodhkosha.py` (top folder) | Entry point of the packaged application |
| `packaging/` (top folder) | Builds the downloadable Mac and Windows application |

## License

ShodhKosha is free software released under the GNU Affero General Public
License, version 3. See [LICENSE](LICENSE).

It is built on PyQt6 (GPL v3) and PyMuPDF (AGPL v3). If you distribute
ShodhKosha or a modified version, you must make the source code available
under the same license.
