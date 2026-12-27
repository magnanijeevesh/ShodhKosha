""".bib files that ShodhKosha keeps up to date, each from one collection.

Where such a file is belongs to one computer, so the links are kept with the
user's own settings, not in the library. A file is only ever overwritten while it
still carries the line ShodhKosha puts at its top.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Sequence

from shodhkosha.bibtex_formatter import export_bibtex
from shodhkosha.library_database import Paper

MARKER = "% Kept up to date by ShodhKosha"


class NotOurFileError(Exception):
    """The file at the linked place was not written by ShodhKosha."""


def _file_text(papers: Sequence[Paper], collection_name: str) -> str:
    name = " ".join(collection_name.split())
    return (
        f"{MARKER} from the collection \u201c{name}\u201d.\n"
        "% Changes made here are overwritten; delete these lines to keep the file as it is.\n\n"
        + export_bibtex(sorted(papers, key=lambda paper: paper.citation_key.casefold()))
    )


def write_linked_file(path: Path, papers: Sequence[Paper], collection_name: str) -> bool:
    """Write the file if its content would change; returns whether it was written."""
    text = _file_text(papers, collection_name)
    if path.exists():
        present = path.read_text(encoding="utf-8", errors="replace")
        if present == text:
            return False
        if present.strip() and not present.startswith(MARKER):
            raise NotOurFileError(f"{path.name} was changed or replaced by something else.")
    temporary_path = path.with_name(path.name + ".tmp")
    temporary_path.write_text(text, encoding="utf-8")
    os.replace(temporary_path, path)
    return True


class BibFileLinks:
    """Collection id -> file, for one library, stored as JSON text in the settings."""

    def __init__(self, stored: str, library_directory: Path) -> None:
        self._library = str(library_directory)
        try:
            everything = json.loads(stored) if stored else {}
        except ValueError:
            everything = {}
        self._everything: dict[str, dict[str, str]] = (
            everything if isinstance(everything, dict) else {}
        )

    def to_text(self) -> str:
        return json.dumps(self._everything, ensure_ascii=False)

    def all(self) -> dict[int, Path]:
        return {int(k): Path(v) for k, v in self._everything.get(self._library, {}).items()}

    def set(self, collection_id: int, path: Path) -> None:
        self._everything.setdefault(self._library, {})[str(collection_id)] = str(path)

    def remove(self, collection_id: int) -> None:
        self._everything.get(self._library, {}).pop(str(collection_id), None)
