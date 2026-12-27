"""Format references for a manuscript in common citation styles.

These follow each style's usual rules for articles, books, chapters, conference
papers, theses and preprints. Titles and journal names are written as stored:
capitals are not changed and journal names are not abbreviated.

A formatted citation is a list of (text, font) pieces, so it can be turned into
both plain text and HTML that keeps italics when pasted into Word.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Callable, Optional, Sequence

from shodhkosha.bibliography_import import latex_to_text, split_names
from shodhkosha.bibtex_formatter import AuthorName, entry_type_of, parse_author_name
from shodhkosha.library_database import Paper

Pieces = list[tuple[str, str]]  # (text, "" | "i" | "b")

_DASHES = re.compile(r"\s*[-\u2010-\u2015]+\s*")
_BOOK_PARTS = frozenset(["inproceedings", "conference", "incollection", "inbook"])
_BOOKS = frozenset(["book", "proceedings", "collection", "manual"])
_THESES = {"phdthesis": "Doctoral dissertation", "mastersthesis": "Master\u2019s thesis",
           "thesis": "Thesis"}


class _Work:
    """A reference with everything the styles need already prepared."""

    def __init__(self, paper: Paper) -> None:
        def extra(name: str) -> str:
            return latex_to_text(paper.extra_fields.get(name, ""))

        self.kind = entry_type_of(paper)
        self.is_part = self.kind in _BOOK_PARTS
        self.is_book = self.kind in _BOOKS
        self.thesis = _THESES.get(self.kind, "")
        self.authors = [parse_author_name(name) for name in paper.authors]
        self.editors = [parse_author_name(n) for n in split_names(paper.extra_fields.get("editor", ""))]
        self.title = " ".join(paper.title.split()).rstrip(".") or "Untitled"
        self.year = str(paper.publication_year or "")
        self.container = paper.journal.strip()
        self.volume = paper.volume.strip()
        self.issue = paper.issue.strip()
        self.pages = _DASHES.sub("\u2013", paper.pages.strip())
        self.publisher = paper.publisher.strip()
        self.school = extra("school") or extra("institution") or self.publisher
        self.arxiv = extra("eprint") if extra("archiveprefix").casefold() == "arxiv" else ""
        self.doi = paper.doi.strip()
        self.link = f"https://doi.org/{self.doi}" if self.doi else extra("url")
        # A preprint without a journal: name the archive instead.
        if self.arxiv and not self.container and not self.is_book and not self.thesis:
            self.container = "arXiv"

    @property
    def title_end(self) -> str:
        return "" if self.title[-1] in "?!" else "."


def _initials(given: str, period: str = ".", space: str = " ") -> str:
    """'Jean-Pierre Luc' -> 'J.-P. L.'; initials written together, 'JP', are split."""
    words = []
    for word in given.replace(".-", "-").replace(".", ". ").split():
        letters = word.strip(".")
        if not letters:
            continue
        if len(letters) <= 3 and letters.isupper() and letters.isalpha():
            words += [letter + period for letter in letters]
        else:
            parts = [part for part in re.split(r"[-\u2010\u2011]", letters) if part]
            words.append((f"{period}-" if period else "").join(p[0].upper() for p in parts) + period)
    return space.join(words)


def _family_first(author: AuthorName, separator: str = ", ", period: str = ".",
                  space: str = " ") -> str:
    initials = _initials(author.given, period, space)
    name = f"{author.family}{separator}{initials}" if initials else author.family
    return f"{name}, {author.suffix}" if author.suffix else name


def _initials_first(author: AuthorName) -> str:
    name = f"{_initials(author.given)} {author.family}".strip()
    return f"{name} {author.suffix}" if author.suffix else name


def _join(names: Sequence[str], last: str, separator: str = ", ") -> str:
    """'A, B, and C': ``last`` stands before the final name of three or more."""
    if len(names) < 2:
        return "".join(names)
    return f"{separator.join(names[:-1])}{last}{names[-1]}"


def _add(pieces: Pieces, text: str, font: str = "") -> None:
    if text:
        pieces.append((text, font))


# ------------------------------------------------------------------------ APA


def _apa_authors(authors: Sequence[AuthorName]) -> str:
    names = [_family_first(author) for author in authors]
    if len(names) > 20:
        return f"{', '.join(names[:19])}, \u2026 {names[-1]}"
    return _join(names, ", & ")


def _apa(work: _Work) -> Pieces:
    pieces: Pieces = []
    year = f"({work.year or 'n.d.'})"
    authors = _apa_authors(work.authors)
    if authors:
        _add(pieces, f"{authors}{'' if authors.endswith('.') else '.'} {year}. ")
    is_whole = work.is_book or bool(work.thesis) or not work.container or work.container == "arXiv"
    _add(pieces, work.title, "i" if is_whole else "")
    if work.thesis:
        _add(pieces, f" [{work.thesis}{', ' + work.school if work.school else ''}].")
    else:
        _add(pieces, work.title_end)
    if not authors:
        _add(pieces, f" {year}.")
    if work.is_part:
        _add(pieces, " In ")
        if work.editors:
            editors = _join([_initials_first(e) for e in work.editors],
                            " & " if len(work.editors) == 2 else ", & ")
            _add(pieces, f"{editors} ({'Ed.' if len(work.editors) == 1 else 'Eds.'}), ")
        _add(pieces, work.container, "i")
        details = [f"Vol. {work.volume}"] if work.volume else []
        if work.pages:
            details.append(f"{'pp.' if _is_range(work.pages) else 'p.'} {work.pages}")
        _add(pieces, f" ({', '.join(details)})." if details else ".")
        _add(pieces, f" {work.publisher}." if work.publisher else "")
    elif work.is_book:
        _add(pieces, f" {work.publisher}." if work.publisher else "")
    elif work.container and not work.thesis:
        _add(pieces, " ")
        if work.container == "arXiv":
            _add(pieces, "arXiv.")
        else:
            _add(pieces, work.container, "i")
            if work.volume:
                _add(pieces, ", ")
                _add(pieces, work.volume, "i")
            _add(pieces, f"({work.issue})" if work.issue else "")
            _add(pieces, f", {work.pages}" if work.pages else "")
            _add(pieces, ".")
    _add(pieces, f" {work.link}" if work.link else "")
    return pieces


def _is_range(pages: str) -> bool:
    return "\u2013" in pages or "," in pages


# ----------------------------------------------------------------------- IEEE


def _ieee(work: _Work) -> Pieces:
    pieces: Pieces = []
    names = [_initials_first(author) for author in work.authors]
    if len(names) > 6:
        _add(pieces, f"{names[0]} ")
        _add(pieces, "et al.", "i")
        _add(pieces, ", ")
    elif names:
        _add(pieces, _join(names, " and " if len(names) == 2 else ", and ") + ", ")
    pages = f"{'pp.' if _is_range(work.pages) else 'p.'} {work.pages}" if work.pages else ""
    if work.is_book:
        _add(pieces, work.title, "i")
        _add(pieces, f". {', '.join(part for part in (work.publisher, work.year) if part)}")
        details = []
    else:
        end = "" if work.title[-1] in "?!" else ","
        _add(pieces, f"\u201c{work.title}{end}\u201d ")
        if work.thesis:
            _add(pieces, ", ".join(
                part for part in (
                    "Ph.D. dissertation" if work.kind == "phdthesis" else work.thesis,
                    work.school, work.year,
                ) if part))
            details = []
        elif work.container == "arXiv":
            _add(pieces, work.year)
            details = [f"arXiv:{work.arxiv}"]
        else:
            _add(pieces, "in " if work.is_part else "")
            _add(pieces, work.container, "i")
            details = [
                f"vol. {work.volume}" if work.volume else "",
                f"no. {work.issue}" if work.issue else "",
                *((work.year, pages) if work.is_part else (pages, work.year)),
            ]
    if work.doi and work.container != "arXiv":
        details.append(f"doi: {work.doi}")
    details = [detail for detail in details if detail]
    starts_details = bool(pieces) and not pieces[-1][0].endswith((" ", "\u201d "))
    _add(pieces, (", " if starts_details else "") + ", ".join(details) if details else "")
    _add(pieces, ".")
    return pieces


# --------------------------------------------------------------- Nature and ACS


def _nature(work: _Work) -> Pieces:
    pieces: Pieces = []
    names = [_family_first(author) for author in work.authors]
    if len(names) > 5:
        _add(pieces, f"{names[0]} ")
        _add(pieces, "et al.", "i")
        _add(pieces, " ")
    elif names:
        text = _join(names, " & ")
        _add(pieces, text + (" " if text.endswith(".") else ". "))
    year = f" ({work.year})." if work.year else "."
    if work.is_book:
        _add(pieces, work.title, "i")
        inside = ", ".join(part for part in (work.publisher, work.year) if part)
        _add(pieces, f" ({inside})." if inside else ".")
        return pieces
    if work.thesis:
        _add(pieces, f"{work.title}. {work.thesis}")
        inside = ", ".join(part for part in (work.school, work.year) if part)
        _add(pieces, f", {inside}." if inside else ".")
        return pieces
    _add(pieces, f"{work.title}{work.title_end} ")
    if work.container == "arXiv":
        _add(pieces, f"Preprint at https://arxiv.org/abs/{work.arxiv}{year}")
        return pieces
    _add(pieces, "in " if work.is_part else "")
    _add(pieces, work.container, "i")
    if work.volume:
        _add(pieces, " vol. " if work.is_part else " ")
        _add(pieces, work.volume, "" if work.is_part else "b")
    _add(pieces, f"{' ' if work.is_part and not work.volume else ', '}{work.pages}" if work.pages else "")
    if work.is_part and work.publisher:
        _add(pieces, f" ({', '.join(p for p in (work.publisher, work.year) if p)}).")
    else:
        _add(pieces, year)
    return pieces


def _acs(work: _Work) -> Pieces:
    pieces: Pieces = []
    names = [_family_first(author) for author in work.authors]
    if len(names) > 10:
        names = names[:10] + ["et al."]
    text = "; ".join(names)
    _add(pieces, text + ("" if not text else " " if text.endswith(".") else ". "))
    pages = work.pages
    if work.is_book:
        _add(pieces, work.title, "i")
        _add(pieces, f"; {', '.join(p for p in (work.publisher, work.year) if p)}"
             if work.publisher or work.year else "")
    elif work.thesis:
        _add(pieces, f"{work.title}. "
             + ", ".join(p for p in (work.thesis, work.school, work.year) if p))
    elif work.container == "arXiv":
        _add(pieces, f"{work.title}{work.title_end} ")
        _add(pieces, "arXiv", "i")
        _add(pieces, f" {work.year}, arXiv:{work.arxiv}" if work.year else f", arXiv:{work.arxiv}")
    elif work.is_part:
        _add(pieces, f"{work.title}{work.title_end} In ")
        _add(pieces, work.container, "i")
        publisher = ", ".join(p for p in (work.publisher, work.year) if p)
        _add(pieces, f"; {publisher}" if publisher else "")
        _add(pieces, f"; Vol. {work.volume}" if work.volume else "")
        _add(pieces, f"{',' if work.volume else ';'} {'pp' if _is_range(pages) else 'p'} {pages}"
             if pages else "")
    else:
        _add(pieces, f"{work.title}{work.title_end} ")
        _add(pieces, work.container, "i")
        if work.year:
            _add(pieces, " ")
            _add(pieces, work.year, "b")
        if work.volume:
            _add(pieces, ", ")
            _add(pieces, work.volume, "i")
        _add(pieces, f" ({work.issue})" if work.issue else "")
        _add(pieces, f", {pages}" if pages else "")
    _add(pieces, f". https://doi.org/{work.doi}." if work.doi else ".")
    return pieces


# ------------------------------------------------------------------- Vancouver


def _vancouver(work: _Work) -> Pieces:
    names = [_family_first(author, " ", "", "") .replace("-", "") if author.given else author.family
             for author in work.authors]
    if len(names) > 6:
        names = names[:6] + ["et al"]
    text = f"{', '.join(names)}. " if names else ""
    text += f"{work.title}{work.title_end} "
    pages = work.pages.replace("\u2013", "-")
    if work.is_book:
        text += "; ".join(p for p in (work.publisher, work.year) if p) + "."
    elif work.thesis:
        text = f"{text.rstrip(' .')} [{work.thesis}]. " + "; ".join(p for p in (work.school, work.year) if p) + "."
    elif work.container == "arXiv":
        text += f"arXiv [Preprint]. {work.year}. arXiv:{work.arxiv}."
    elif work.is_part:
        text += f"In: {work.container}. " + "; ".join(p for p in (work.publisher, work.year) if p)
        text += f". p. {pages}." if pages else "."
    else:
        text += f"{work.container}. {work.year}" if work.container else work.year
        if work.volume or work.issue:
            text += f";{work.volume}" + (f"({work.issue})" if work.issue else "")
        text += f":{pages}." if pages else "."
    if work.doi and work.container != "arXiv":
        text += f" doi:{work.doi}"
    return [(re.sub(r"\. ?\.(?!\.)", ".", text.strip()), "")]


# ------------------------------------------------------------- MLA and Chicago


def _full_name(author: AuthorName) -> str:
    return " ".join(part for part in (author.given, author.family, author.suffix) if part)


def _full_name_reversed(author: AuthorName) -> str:
    return ", ".join(part for part in (author.family, author.given, author.suffix) if part)


def _mla(work: _Work) -> Pieces:
    pieces: Pieces = []
    if work.authors:
        first = _full_name_reversed(work.authors[0])
        if len(work.authors) > 2:
            first += ", et al."
        elif len(work.authors) == 2:
            first += f", and {_full_name(work.authors[1])}"
        _add(pieces, first + (" " if first.endswith(".") else ". "))
    if work.is_book or work.thesis:
        _add(pieces, work.title, "i")
        _add(pieces, f"{work.title_end} ")
        parts = (work.publisher, work.year) if work.is_book else (work.year, work.school, work.thesis)
        _add(pieces, ", ".join(part for part in parts if part))
    else:
        _add(pieces, f"\u201c{work.title}{work.title_end}\u201d ")
        _add(pieces, work.container, "i")
        details = [
            f"vol. {work.volume}" if work.volume else "",
            f"no. {work.issue}" if work.issue else "",
            work.publisher if work.is_part else "",
            work.year,
            f"{'pp.' if _is_range(work.pages) else 'p.'} {work.pages}" if work.pages else "",
        ]
        details = ", ".join(detail for detail in details if detail)
        _add(pieces, f"{', ' if work.container else ''}{details}" if details else "")
    _add(pieces, f", {work.link}." if work.link else ".")
    return pieces


def _chicago(work: _Work) -> Pieces:
    pieces: Pieces = []
    names = [_full_name_reversed(a) if i == 0 else _full_name(a) for i, a in enumerate(work.authors)]
    if len(names) > 10:
        text = f"{', '.join(names[:7])}, et al."
    else:
        text = _join(names, ", and ")
    _add(pieces, text + ("" if not text else " " if text.endswith(".") else ". "))
    _add(pieces, f"{work.year or 'n.d.'}. ")
    if work.is_book:
        _add(pieces, work.title, "i")
        _add(pieces, f"{work.title_end}{' ' + work.publisher + '.' if work.publisher else ''}")
    elif work.thesis:
        inside = ", ".join(p for p in (work.thesis, work.school) if p)
        _add(pieces, f"\u201c{work.title}{work.title_end}\u201d {inside}.")
    else:
        _add(pieces, f"\u201c{work.title}{work.title_end}\u201d ")
        if work.container == "arXiv":
            _add(pieces, f"Preprint, arXiv:{work.arxiv}.")
        elif work.is_part:
            _add(pieces, "In ")
            _add(pieces, work.container, "i")
            _add(pieces, f", {work.pages}" if work.pages else "")
            _add(pieces, f". {work.publisher}." if work.publisher else ".")
        else:
            _add(pieces, work.container, "i")
            _add(pieces, f" {work.volume}" if work.volume else "")
            _add(pieces, f" ({work.issue})" if work.issue else "")
            _add(pieces, f": {work.pages}" if work.pages else "")
            _add(pieces, "." if work.container else "")
    _add(pieces, f" {work.link}." if work.link else "")
    return pieces


# -------------------------------------------------------------- in-text citations


def _author_year(work: _Work, joiner: str, comma: str, limit: int) -> str:
    families = [author.family for author in work.authors] or [f"\u201c{work.title}\u201d"]
    if len(families) > limit:
        who = f"{families[0]} et al."
    else:
        who = _join(families, joiner if len(families) == 2 else f",{joiner}")
    return f"{who}{comma} {work.year or 'n.d.'}"


def _mla_in_text(work: _Work) -> str:
    families = [author.family for author in work.authors] or [f"\u201c{work.title}\u201d"]
    return f"{families[0]} et al." if len(families) > 2 else " and ".join(families)


@dataclass(frozen=True)
class CitationStyle:
    name: str
    format: Callable[[_Work], Pieces]
    number: str = ""  # how a numbered list counts, "[{}]" or "{}."; empty: by author
    in_text: Optional[Callable[[_Work], str]] = None


STYLES: tuple[CitationStyle, ...] = (
    CitationStyle("APA (7th edition)", _apa, in_text=lambda w: _author_year(w, " & ", ",", 2)),
    CitationStyle("IEEE", _ieee, "[{}]"),
    CitationStyle("Nature", _nature, "{}."),
    CitationStyle("ACS", _acs, "({})"),
    CitationStyle("Vancouver", _vancouver, "{}."),
    CitationStyle("MLA (9th edition)", _mla, in_text=_mla_in_text),
    CitationStyle("Chicago (author-date)", _chicago, in_text=lambda w: _author_year(w, " and ", "", 3)),
)


def style_named(name: str) -> CitationStyle:
    return next((style for style in STYLES if style.name == name), STYLES[0])


def _in_order(papers: Sequence[Paper], style: CitationStyle) -> list[_Work]:
    works = [_Work(paper) for paper in papers]
    if not style.number:
        works.sort(
            key=lambda w: ([a.family.casefold() for a in w.authors] or [w.title.casefold()], w.year)
        )
    return works


def _without_double_marks(pieces: Pieces) -> Pieces:
    """Remove the full stops and spaces that a missing detail leaves behind."""
    result: Pieces = []
    before = ""
    for text, font in pieces:
        text = text.replace("n.d.. ", "n.d. ")
        if text.startswith(".") and before.rstrip().endswith((".", ".\u201d", ",\u201d")):
            text = text[1:]
        if text:
            result.append((text, font))
            before += text
    if result:
        result[-1] = (result[-1][0].rstrip(), result[-1][1])
    return [piece for piece in result if piece[0]]


def _numbered(papers: Sequence[Paper], style: CitationStyle) -> list[Pieces]:
    result = []
    for number, work in enumerate(_in_order(papers, style), 1):
        pieces = _without_double_marks(style.format(work))
        if style.number and len(papers) > 1:
            pieces = [(style.number.format(number) + " ", ""), *pieces]
        result.append(pieces)
    return result


def bibliography_text(papers: Sequence[Paper], style: CitationStyle) -> str:
    return "\n".join("".join(text for text, _ in entry) for entry in _numbered(papers, style))


def bibliography_html(papers: Sequence[Paper], style: CitationStyle) -> str:
    def markup(text: str, font: str) -> str:
        escaped = html.escape(text, quote=False)
        return f"<{font}>{escaped}</{font}>" if font else escaped

    return "".join(
        f"<p>{''.join(markup(text, font) for text, font in entry)}</p>"
        for entry in _numbered(papers, style)
    )


def in_text_citation(papers: Sequence[Paper], style: CitationStyle) -> str:
    """'(Lovelace & Babbage, 1843; ...)', or '' for a style that uses numbers."""
    if style.in_text is None:
        return ""
    return f"({'; '.join(style.in_text(work) for work in _in_order(papers, style))})"
