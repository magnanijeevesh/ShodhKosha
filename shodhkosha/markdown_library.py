"""The library's ``markdown`` folder: one .md file per paper with a PDF.

The files belong to the user as much as to ShodhKosha: they may be opened and
edited in Obsidian or any editor. A file that no longer matches what
ShodhKosha wrote is therefore never overwritten, renamed or deleted, unless
the user asks for that paper to be converted again.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Iterable, Optional, Sequence, Union

from shodhkosha.library_database import LibraryDatabase, MarkdownFile, Paper, RecordNotFoundError
from shodhkosha.library_storage import sanitize_file_name, tidy_file_stem, unique_file_path
from shodhkosha.markdown_converter import (
    build_markdown,
    fill_scanned_pages,
    needs_ocr,
    replace_front_matter,
    split_pages,
)

MARKDOWN_DIRECTORY_NAME = "markdown"


def _hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _write_atomically(path: Path, content: bytes) -> None:
    temporary_path = path.with_name(path.name + ".tmp")
    temporary_path.write_bytes(content)
    os.replace(temporary_path, path)


class MarkdownLibrary:
    def __init__(self, library_directory: Union[str, Path], database: LibraryDatabase) -> None:
        self.directory = Path(library_directory) / MARKDOWN_DIRECTORY_NAME
        self._database = database

    @staticmethod
    def _file_stem(paper: Paper) -> str:
        return tidy_file_stem(paper) or sanitize_file_name(
            Path(paper.file_path).stem or paper.title
        )

    def path_for(self, paper_id: int) -> Optional[Path]:
        """The paper's Markdown file, if it has been converted and still exists."""
        record = self._database.get_markdown_file(paper_id)
        if record is None or not record.file_path or not Path(record.file_path).is_file():
            return None
        return Path(record.file_path)

    def is_edited(self, paper_id: int) -> bool:
        """True when the file has been changed since ShodhKosha wrote it."""
        path = self.path_for(paper_id)
        record = self._database.get_markdown_file(paper_id)
        if path is None or record is None:
            return False
        try:
            return _hash(path.read_bytes()) != record.content_hash
        except OSError:
            return True  # unreadable now (being synced, locked): leave it alone

    def needs_conversion(self, paper: Paper) -> bool:
        """True when a paper has a PDF but no usable Markdown file yet."""
        if not paper.has_pdf or self.path_for(paper.paper_id) is not None:
            return False
        record = self._database.get_markdown_file(paper.paper_id)
        if record is not None and record.status == "needs_ocr":
            return any(
                len(text) > 0 for text in self._database.get_page_texts(paper.paper_id).values()
            )
        return True

    def save(self, paper: Paper, pages: Sequence[str]) -> MarkdownFile:
        """Write a paper's converted pages. Raises OSError if that fails.

        A scan nobody has read yet is recorded as "needs_ocr" with no file.
        """
        pages = fill_scanned_pages(pages, self._database.get_page_texts(paper.paper_id))
        current_path = self.path_for(paper.paper_id)
        if needs_ocr(pages) and current_path is None:
            record = MarkdownFile(paper.paper_id, "", "needs_ocr", page_count=len(pages))
            self._database.set_markdown_file(record)
            return record
        self.directory.mkdir(parents=True, exist_ok=True)
        path = current_path or unique_file_path(self.directory, self._file_stem(paper), ".md")
        content = build_markdown(paper, pages).encode("utf-8")
        _write_atomically(path, content)
        record = MarkdownFile(paper.paper_id, str(path), "ready", _hash(content), len(pages))
        self._database.set_markdown_file(record)
        return record

    def record_failure(self, paper_id: int, message: str) -> None:
        """Remember why a paper could not be converted, keeping any older file."""
        if self.path_for(paper_id) is None:
            self._database.set_markdown_file(
                MarkdownFile(paper_id, "", "failed", message=message)
            )

    def refresh_details(self, paper_ids: Iterable[int]) -> None:
        """Bring the details and names of files up to date with the library."""
        if self._database.read_only:
            return
        for paper_id in paper_ids:
            path = self.path_for(paper_id)
            record = self._database.get_markdown_file(paper_id)
            if path is None or record is None:
                continue
            try:
                paper = self._database.get_paper(paper_id)
                old_content = path.read_bytes()
                if _hash(old_content) != record.content_hash:
                    continue  # edited by the user
                content = replace_front_matter(old_content.decode("utf-8"), paper).encode("utf-8")
                if content != old_content:
                    _write_atomically(path, content)
                    # Recorded before renaming, so a failure there loses nothing.
                    self._store(record, path, content)
                stem = self._file_stem(paper)
                if path.stem != stem and not path.stem.startswith(f"{stem} ("):
                    new_path = unique_file_path(self.directory, stem, ".md")
                    path.rename(new_path)
                    self._store(record, new_path, content)
            except (OSError, UnicodeDecodeError, RecordNotFoundError):
                continue  # locked by another program; brought up to date next time

    def _store(self, record: MarkdownFile, path: Path, content: bytes) -> None:
        self._database.set_markdown_file(
            MarkdownFile(record.paper_id, str(path), "ready", _hash(content), record.page_count)
        )

    def read_pages(self, paper_id: int) -> dict[int, str]:
        """Markdown by zero-based page number; empty if there is no file."""
        path = self.path_for(paper_id)
        if path is None:
            return {}
        try:
            return split_pages(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            return {}

    def remove(self, paper_id: int) -> Optional[Path]:
        """Delete a paper's file. A file the user edited is kept and returned."""
        path = self.path_for(paper_id)
        if path is None:
            return None
        if self.is_edited(paper_id):
            return path
        try:
            path.unlink()
        except OSError:
            return path
        return None
