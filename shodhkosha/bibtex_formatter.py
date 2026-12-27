"""Format references as BibTeX entries and .bib files.

Titles and journal names are written exactly as stored. Titles are wrapped in
an extra pair of braces so BibTeX styles do not change their capitalisation,
which would damage chemical formulas and proper nouns.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Collection, Iterable, Optional

from shodhkosha.library_database import Paper

_NAME_PARTICLES = frozenset(
    "van von de der den del della di da dos du la le ten ter bin ibn al el".split()
)
_NAME_SUFFIXES = frozenset(["jr", "jr.", "sr", "sr.", "ii", "iii", "iv"])
_TITLE_STOP_WORDS = frozenset("a an the on of in for and to with from by at".split())
_TYPES_WITH_BOOK_TITLE = frozenset(["inproceedings", "conference", "incollection", "inbook"])
_SPECIAL_CHARACTERS = re.compile(r"([&%$#_])")
_DASHES = re.compile(r"\s*[-‐-―]+\s*")


@dataclass(frozen=True)
class AuthorName:
    given: str
    family: str
    suffix: str = ""


def parse_author_name(name: str) -> AuthorName:
    """Split a stored name into given and family parts.

    Accepts 'Ada Lovelace', 'Lovelace, Ada', 'Ludwig van Beethoven' and
    'Martin Luther King Jr.'. A single word is treated as a family name, and so is
    a name in braces, such as '{ATLAS Collaboration}', which marks an organisation.
    """
    text = " ".join(name.split())
    if text.startswith("{") and text.endswith("}"):
        return AuthorName("", text[1:-1].strip())
    if "," in text:
        family, _, given = text.partition(",")
        return AuthorName(given.strip(), family.strip())

    words = text.split()
    suffix = ""
    if len(words) > 2 and words[-1].lower() in _NAME_SUFFIXES:
        suffix = words.pop()
    if len(words) <= 1:
        return AuthorName("", " ".join(words), suffix)

    family_start = len(words) - 1
    while family_start > 1 and words[family_start - 1].lower() in _NAME_PARTICLES:
        family_start -= 1
    return AuthorName(" ".join(words[:family_start]), " ".join(words[family_start:]), suffix)


def _ascii_letters(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return re.sub(r"[^a-z0-9]", "", decomposed.encode("ascii", "ignore").decode().lower())


def bibtex_key(paper: Paper) -> str:
    """A suggested citation key such as 'lovelace2021photothermal'.

    A reference's real key is ``paper.citation_key`` once one is assigned.
    """
    family = _ascii_letters(parse_author_name(paper.authors[0]).family) if paper.authors else ""
    year = str(paper.publication_year) if paper.publication_year else ""
    title_word = ""
    for word in paper.title.split():
        candidate = _ascii_letters(word)
        if candidate and candidate not in _TITLE_STOP_WORDS:
            title_word = candidate
            break
    return f"{family}{year}{title_word}" or f"reference{paper.paper_id}"


def make_unique_key(key: str, used_keys: Collection[str]) -> str:
    """``key``, or key-b, key-c, ... if taken. ``used_keys`` must be casefolded."""
    candidate = key
    occurrence = 1
    while candidate.casefold() in used_keys:
        suffix = chr(ord("a") + occurrence) if occurrence < 26 else str(occurrence + 1)
        candidate = f"{key}-{suffix}"
        occurrence += 1
    return candidate


def _escape(text: str) -> str:
    return _SPECIAL_CHARACTERS.sub(r"\\\1", text.strip())


def _format_author(name: str) -> str:
    author = parse_author_name(name)
    if not author.given:
        return "{" + author.family + "}"  # braces keep an organisation name intact
    family = f"{author.family}, {author.suffix}" if author.suffix else author.family
    return f"{family}, {author.given}"


def entry_type_of(paper: Paper) -> str:
    """The recorded BibTeX type, or @article when a journal is recorded, @book when
    only a publisher is, otherwise @misc."""
    if paper.entry_type:
        return paper.entry_type
    if paper.journal.strip():
        return "article"
    return "book" if paper.publisher.strip() else "misc"


def _has_balanced_braces(source: str) -> bool:
    depth = 0
    for character in re.sub(r"\\.", "", source):
        depth += {"{": 1, "}": -1}.get(character, 0)
        if depth < 0:
            return False
    return depth == 0


def format_bibtex_entry(paper: Paper, key: Optional[str] = None) -> str:
    """One BibTeX entry, with every further field it was imported with."""
    entry_type = entry_type_of(paper)
    fields: list[tuple[str, str]] = []
    if paper.authors:
        fields.append(("author", " and ".join(_escape(_format_author(n)) for n in paper.authors)))
    fields.append(("title", "{" + _escape(paper.title) + "}"))
    if paper.journal.strip():
        is_part_of_book = entry_type in _TYPES_WITH_BOOK_TITLE
        fields.append(("booktitle" if is_part_of_book else "journal", _escape(paper.journal)))
    if paper.publication_year:
        fields.append(("year", str(paper.publication_year)))
    if paper.volume.strip():
        fields.append(("volume", _escape(paper.volume)))
    if paper.issue.strip():
        fields.append(("number", _escape(paper.issue)))
    if paper.pages.strip():
        fields.append(("pages", _DASHES.sub("--", paper.pages.strip())))
    if paper.publisher.strip():
        fields.append(("publisher", _escape(paper.publisher)))
    if paper.doi.strip():
        fields.append(("doi", paper.doi.strip()))

    used = {name for name, _ in fields}
    fields += [
        (name, source) for name, source in paper.extra_fields.items()
        if name not in used and source.strip() and _has_balanced_braces(source)
    ]
    width = max(len(name) for name, _ in fields)
    lines = [f"@{entry_type}{{{key or paper.citation_key or bibtex_key(paper)},"]
    lines += [f"  {name.ljust(width)} = {{{value}}}," for name, value in fields]
    lines.append("}")
    return "\n".join(lines)


def export_bibtex(papers: Iterable[Paper]) -> str:
    """A complete .bib file. References keep their assigned citation keys; any
    without one get a suggested key that no other entry in the file uses."""
    papers = list(papers)
    used_keys = {paper.citation_key.casefold() for paper in papers if paper.citation_key}
    entries = []
    for paper in papers:
        key = paper.citation_key
        if not key:
            key = make_unique_key(bibtex_key(paper), used_keys)
            used_keys.add(key.casefold())
        entries.append(format_bibtex_entry(paper, key))
    return "\n\n".join(entries) + ("\n" if entries else "")
