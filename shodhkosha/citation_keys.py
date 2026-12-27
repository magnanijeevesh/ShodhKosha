"""Citation keys that stay the same once they have been given to a reference.

A key is assigned the first time it matters: when a reference's details are
verified, or when it is first copied or exported. From then on it only changes
if the user edits it, so \\cite{...} commands in a manuscript keep working.
"""

from __future__ import annotations

import re
from typing import Iterable

from shodhkosha.bibtex_formatter import bibtex_key, make_unique_key
from shodhkosha.library_database import LibraryDatabase, Paper

_ALLOWED_KEY = re.compile(r"[^\s,{}()%#~\\\"'=]+")


def normalize_citation_key(text: str) -> str:
    """Check a key typed by the user. Raises ValueError if LaTeX could not use it."""
    key = text.strip()
    if key and not _ALLOWED_KEY.fullmatch(key):
        raise ValueError(
            "A citation key cannot contain spaces, commas, quotes, brackets or any of % # ~ \\ =."
        )
    return key


# How to write a citation in the user's editor; {} is replaced by the keys.
CITE_COMMANDS = (
    "\\cite{{{}}}", "\\citep{{{}}}", "\\citet{{{}}}", "\\autocite{{{}}}",
    "\\parencite{{{}}}", "\\textcite{{{}}}", "[@{}]",
)


def format_cite_command(command: str, keys: Iterable[str]) -> str:
    """'\\cite{a,b}', or '[@a; @b]' for Markdown."""
    command = command if command in CITE_COMMANDS else CITE_COMMANDS[0]
    return command.format(("; @" if command.startswith("[@") else ",").join(keys))


def suggest_citation_keys(database: LibraryDatabase, papers: Iterable[Paper]) -> list[str]:
    """The keys :func:`assign_citation_keys` would give, without storing them."""
    used_keys = {key.casefold() for key in database.list_citation_keys()}
    keys = []
    for paper in papers:
        key = paper.citation_key or make_unique_key(bibtex_key(paper), used_keys)
        used_keys.add(key.casefold())
        keys.append(key)
    return keys


def assign_citation_keys(database: LibraryDatabase, papers: Iterable[Paper]) -> list[Paper]:
    """Give every listed paper without a key a permanent one; returns them updated.

    In a read-only library nothing is stored and the papers come back as they are.
    """
    papers = list(papers)
    if database.read_only or all(paper.citation_key for paper in papers):
        return papers
    keys = suggest_citation_keys(database, papers)
    result = []
    with database.transaction():
        for paper, key in zip(papers, keys):
            if not paper.citation_key:
                database.set_citation_key(paper.paper_id, key)
                paper = database.get_paper(paper.paper_id)
            result.append(paper)
    return result
