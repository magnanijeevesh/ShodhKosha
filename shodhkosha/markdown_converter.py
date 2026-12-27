"""Turn a PDF into Markdown, page by page.

PyMuPDF must not be used from two threads, and laying out a paper takes
seconds, so the application runs :func:`run_conversion_command` as a separate
process (see ``markdown_queue``). The rest of this module is plain text work.
No Qt and no SQL here.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Optional, Sequence, Union

from shodhkosha.library_database import Paper

CONVERT_COMMAND = "--convert-to-markdown"
SPARSE_PAGE_CHARACTERS = 25  # fewer readable characters than this: treat the page as a scan

_PAGE_MARKER = re.compile(r"^<!-- page (\d+) -->[ \t]*$", re.MULTILINE)
_FRONT_MATTER = re.compile(r"\A---\n.*?\n---\n", re.DOTALL)
_MARKUP = re.compile(r"<!--.*?-->|<[^>]*>|\*\*==>.*?<==\*\*|[#*_|>`~\-\s]", re.DOTALL)
_STRUCK_SYMBOL = re.compile(r"~~([^\w\s~])~~")  # the bar of a root sign read as strike-through


# ------------------------------------------------------------- separate process


def extract_markdown_pages(pdf_path: Union[str, Path]) -> list[str]:
    """Markdown of every page. Slow; not for the GUI process."""
    import pymupdf
    import pymupdf4llm

    # Read at once, so the file is not held open while the application renames it.
    document = pymupdf.open(stream=Path(pdf_path).read_bytes(), filetype="pdf")
    try:
        if document.needs_pass:
            raise ValueError("The PDF is password-protected.")
        chunks = pymupdf4llm.to_markdown(
            document, page_chunks=True, header=False, footer=False, use_ocr=False
        )
        pages = [_STRUCK_SYMBOL.sub(r"\1", chunk["text"]).strip() for chunk in chunks]
        if len(pages) != document.page_count:
            raise ValueError("Some pages could not be converted.")
        return pages
    finally:
        document.close()


def run_conversion_command(pdf_path: str, output_path: str) -> int:
    """Convert ``pdf_path`` and write {"pages": [...]} or {"error": "..."} as JSON."""
    if hasattr(os, "nice"):
        os.nice(10)  # leave the computer responsive
    try:
        result: dict[str, object] = {"pages": extract_markdown_pages(pdf_path)}
    except Exception as error:
        result = {"error": str(error) or type(error).__name__}
    Path(output_path).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return 0 if "pages" in result else 1


def conversion_program(pdf_path: str, output_path: str) -> tuple[str, list[str]]:
    """Program and arguments that run the command above in a new process."""
    arguments = [CONVERT_COMMAND, pdf_path, output_path]
    if getattr(sys, "frozen", False):  # the packaged .exe runs itself
        return sys.executable, arguments
    return sys.executable, ["-m", "shodhkosha", *arguments]


# ------------------------------------------------------------------ text format


def is_sparse(markdown: str) -> bool:
    return len(_MARKUP.sub("", markdown)) < SPARSE_PAGE_CHARACTERS


def fill_scanned_pages(pages: Sequence[str], stored_texts: dict[int, str]) -> list[str]:
    """Use the text OCR has read for pages that have none of their own."""
    return [
        stored_texts.get(number, "").strip() or page if is_sparse(page) else page
        for number, page in enumerate(pages)
    ]


def needs_ocr(pages: Sequence[str]) -> bool:
    """True when most pages still have no readable text."""
    return sum(is_sparse(page) for page in pages) * 2 > len(pages)


def build_front_matter(paper: Paper) -> str:
    """YAML details at the top of the file, as Obsidian and Pandoc read them."""

    def quoted(value: object) -> str:
        return json.dumps(value, ensure_ascii=False)  # a JSON string is a valid YAML one

    lines = ["---", f"title: {quoted(paper.title)}"]
    if paper.authors:
        lines.append("authors:")
        lines += [f"  - {quoted(author)}" for author in paper.authors]
    if paper.publication_year:
        lines.append(f"year: {paper.publication_year}")
    for name, value in (
        ("journal", paper.journal), ("doi", paper.doi), ("citation_key", paper.citation_key),
    ):
        if value.strip():
            lines.append(f"{name}: {quoted(value.strip())}")
    if paper.tags:
        lines.append("tags:")
        lines += [f"  - {quoted('-'.join(tag.split()))}" for tag in paper.tags]
    lines.append("---")
    return "\n".join(lines) + "\n"


def build_markdown(paper: Paper, pages: Sequence[str]) -> str:
    parts = [build_front_matter(paper)]
    parts += [f"\n<!-- page {number + 1} -->\n\n{page}\n" for number, page in enumerate(pages)]
    return "".join(parts)


def replace_front_matter(markdown: str, paper: Paper) -> str:
    body = _FRONT_MATTER.sub("", markdown, count=1)
    return build_front_matter(paper) + body


def split_pages(markdown: str) -> dict[int, str]:
    """Text by zero-based page number, read back from a converted file."""
    pieces = _PAGE_MARKER.split(_FRONT_MATTER.sub("", markdown, count=1))
    return {
        int(pieces[index]) - 1: pieces[index + 1].strip()
        for index in range(1, len(pieces) - 1, 2)
    }


def read_conversion_result(output_path: Union[str, Path]) -> tuple[Optional[list[str]], str]:
    """(pages, "") on success, otherwise (None, reason)."""
    try:
        result = json.loads(Path(output_path).read_text(encoding="utf-8"))
        if "pages" in result:
            return [str(page) for page in result["pages"]], ""
        return None, str(result["error"])
    except (OSError, ValueError, KeyError, TypeError):
        return None, "The converter stopped unexpectedly."
