"""Read references from .bib and .ris files. No GUI and no database code here.

Fields ShodhKosha has a place for are turned into plain text. Every other BibTeX
field is kept as its original BibTeX source, so exporting it again changes nothing.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Optional

from shodhkosha.library_chat import simplify_math

_MONTHS = {
    name[:3].lower(): name
    for name in (
        "January February March April May June July August September October November December"
    ).split()
}
_ACCENTS = {
    "`": "\u0300", "'": "\u0301", "^": "\u0302", "~": "\u0303", '"': "\u0308", "=": "\u0304",
    ".": "\u0307", "u": "\u0306", "v": "\u030c", "H": "\u030b", "c": "\u0327", "k": "\u0328",
    "r": "\u030a", "d": "\u0323", "b": "\u0331",
}
_LETTERS = {
    "ss": "\u00df", "o": "\u00f8", "O": "\u00d8", "l": "\u0142", "L": "\u0141", "ae": "\u00e6",
    "AE": "\u00c6", "oe": "\u0153", "OE": "\u0152", "aa": "\u00e5", "AA": "\u00c5", "i": "\u0131",
    "j": "\u0237", "dh": "\u00f0", "DH": "\u00d0", "th": "\u00fe", "TH": "\u00de",
}
_ACCENT = re.compile(
    r"\\(?:([`'^~\"=.])\s*(?:\{\s*(\\?[A-Za-z])\s*\}|(\\?[A-Za-z]))"
    r"|([uvHckrdb])(?:\s*\{\s*(\\?[A-Za-z])\s*\}|\s+([A-Za-z])))"
)
_LETTER = re.compile(r"\\(ss|aa|AA|ae|AE|oe|OE|dh|DH|th|TH|[oOlLij])(?![A-Za-z])\s*(?:\{\})?")
_ESCAPED = re.compile(r"\\([&%$#_{}])")
_FORMATTING = re.compile(r"\\(?:emph|textit|textbf|textrm|textsc|texttt|text|mathrm|it|bf|em|rm|sc)\b\s*")
_YEAR = re.compile(r"\b(1[5-9]\d\d|20\d\d)\b")

# Fields other programs use for their own housekeeping; meaningless elsewhere.
_IGNORED_FIELDS = frozenset(
    "owner timestamp creationdate modificationdate bdsk-file-1 bdsk-url-1 date-added "
    "date-modified file readstatus ranking qualityassured priority".split()
)


@dataclass
class ImportedReference:
    citation_key: str = ""
    entry_type: str = ""
    title: str = ""
    authors: list[str] = field(default_factory=list)
    publication_year: Optional[int] = None
    journal: str = ""
    volume: str = ""
    issue: str = ""
    pages: str = ""
    publisher: str = ""
    doi: str = ""
    extra_fields: dict[str, str] = field(default_factory=dict)
    file_names: list[str] = field(default_factory=list)
    rating: int = 0
    reading_status: str = ""
    priority: int = 0


@dataclass
class ParsedBibliography:
    references: list[ImportedReference] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def escape_bibtex(text: str) -> str:
    """Plain text as BibTeX source."""
    return re.sub(r"([&%$#_])", r"\\\1", text.strip())


def latex_to_text(source: str) -> str:
    """BibTeX field source as plain text: accents, dashes, simple formulas, no braces."""
    text = simplify_math(source)

    def accent(match: re.Match) -> str:
        mark = match.group(1) or match.group(4)
        letter = next(g for g in (match.group(2), match.group(3), match.group(5), match.group(6)) if g)
        return unicodedata.normalize("NFC", letter.lstrip("\\") + _ACCENTS[mark])

    text = _ACCENT.sub(accent, text)
    text = _LETTER.sub(lambda match: _LETTERS[match.group(1)], text)
    text = _FORMATTING.sub("", text)
    text = re.sub(r"(?<!\\)~", " ", text)
    text = re.sub(r"\\[,;: ]", " ", text)
    protected = _ESCAPED.sub(lambda match: chr(0xE000 + "&%$#_{}".index(match.group(1))), text)
    protected = re.sub(r"[{}]", "", protected)
    text = re.sub(r"[\ue000-\ue006]", lambda m: "&%$#_{}"[ord(m.group(0)) - 0xE000], protected)
    return " ".join(text.replace("---", "\u2014").replace("--", "\u2013").split())


# --------------------------------------------------------------------- BibTeX


class _BibtexError(ValueError):
    pass


class _BibtexReader:
    def __init__(self, text: str) -> None:
        self.text = text
        self.position = 0
        self.entry_start = 0
        self.strings = dict(_MONTHS)

    def _skip_space(self) -> None:
        while self.position < len(self.text) and self.text[self.position].isspace():
            self.position += 1

    def _peek(self) -> str:
        self._skip_space()
        return self.text[self.position] if self.position < len(self.text) else ""

    def _take(self, pattern: str) -> str:
        self._skip_space()
        match = re.compile(pattern).match(self.text, self.position)
        if match is None:
            raise _BibtexError(f"unexpected text \u201c{self.text[self.position:self.position + 25]}\u201d")
        self.position = match.end()
        return match.group(0).strip()

    def _braced(self) -> str:
        """The content of a {...} group starting here."""
        start = self.position + 1
        depth = 0
        while self.position < len(self.text):
            character = self.text[self.position]
            if character == "\\":
                self.position += 1
            elif character == "{":
                depth += 1
            elif character == "}":
                depth -= 1
                if depth == 0:
                    self.position += 1
                    return self.text[start : self.position - 1]
            self.position += 1
        raise _BibtexError("a closing brace is missing")

    def _quoted(self) -> str:
        self.position += 1
        start = self.position
        depth = 0
        while self.position < len(self.text):
            character = self.text[self.position]
            if character == "\\":
                self.position += 1
            elif character == "{":
                depth += 1
            elif character == "}":
                depth -= 1
            elif character == '"' and depth <= 0:
                self.position += 1
                return self.text[start : self.position - 1]
            self.position += 1
        raise _BibtexError("a closing quotation mark is missing")

    def _value(self) -> str:
        parts = []
        while True:
            character = self._peek()
            if character == "{":
                parts.append(self._braced())
            elif character == '"':
                parts.append(self._quoted())
            else:
                word = self._take(r"[^\s,#{}\"()=]+")
                parts.append(self.strings.get(word.casefold(), word))
            if self._peek() != "#":
                return " ".join("".join(parts).split())
            self.position += 1

    def _fields(self, closing: str) -> Iterator[tuple[str, str]]:
        while True:
            character = self._peek()
            if character == ",":
                self.position += 1
            elif character == closing:
                self.position += 1
                return
            elif not character:
                raise _BibtexError("the entry is not closed")
            else:
                name = self._take(r"[^\s=,{}\"#()]+").casefold()
                self._take("=")
                yield name, self._value()

    def entries(self) -> Iterator[tuple[str, str, dict[str, str]]]:
        """Yield (type, key, fields); raises _BibtexError, after which reading can go on."""
        while True:
            start = self.text.find("@", self.position)
            if start < 0:
                self.position = len(self.text)
                return
            self.entry_start = start
            self.position = start + 1
            match = re.compile(r"\s*([A-Za-z]+)\s*([{(])").match(self.text, self.position)
            if match is None:
                continue  # an @ in text between entries, such as an e-mail address
            kind = match.group(1).casefold()
            self.position = match.end()
            closing = "}" if match.group(2) == "{" else ")"
            if kind in ("comment", "preamble"):
                if closing == "}":
                    self.position -= 1
                    self._braced()
                continue
            if kind == "string":
                for name, value in self._fields(closing):
                    self.strings[name] = value
                continue
            key = self._take(r"[^,\s})]*")
            yield kind, key, dict(self._fields(closing))


def split_names(source: str) -> list[str]:
    """Split a BibTeX name list at 'and' outside braces, as plain-text names."""
    names, current, depth = [], [], 0
    for token in re.split(r"(\s+and\s+|[{}])", source):
        if token == "{":
            depth += 1
        elif token == "}":
            depth -= 1
        elif depth == 0 and re.fullmatch(r"\s+and\s+", token):
            names.append("".join(current))
            current = []
            continue
        current.append(token)
    names.append("".join(current))
    result = []
    for name in names:
        text = latex_to_text(name)
        # A name wholly in braces is an organisation, which must not be split up.
        is_organisation = re.fullmatch(r"\{[^{}]*\}", name.strip()) and " " in text
        if text and text != "others":
            result.append(f"{{{text}}}" if is_organisation else text)
    return result


def _file_names(source: str) -> list[str]:
    """Paths in a 'file' field as JabRef (description:path:PDF) and Zotero write it."""
    paths = []
    for item in re.split(r"(?<!\\);", source):
        parts = re.split(r"(?<!\\):", item)
        if len(parts) >= 3:
            # A Windows drive letter is a part of its own: 'desc:C:\papers\a.pdf:PDF'.
            path = ":".join(parts[1:-1])
        else:
            path = item
        path = re.sub(r"\\([:;\\_])", r"\1", path).strip()
        if path.casefold().endswith(".pdf"):
            paths.append(path)
    return paths


def _reference_from_bibtex(kind: str, key: str, fields: dict[str, str]) -> ImportedReference:
    source = dict(fields)

    def take(*names: str) -> str:
        """The first of these fields that has a value, as text; it is then used up."""
        for name in names:
            if source.get(name, "").strip():
                return latex_to_text(source.pop(name))
        return ""

    reference = ImportedReference(citation_key=key, entry_type=kind)
    reference.file_names = _file_names(source.get("file", ""))
    ranking = re.search(r"\d", source.get("ranking", ""))
    reference.rating = min(int(ranking.group(0)), 5) if ranking else 0
    if source.get("readstatus", "").casefold() in ("read", "skimmed"):
        reference.reading_status = "read"
    priority = re.search(r"[1-3]", source.get("priority", ""))
    reference.priority = int(priority.group(0)) if priority else 0
    reference.title = take("title")
    reference.authors = split_names(source.pop("author", ""))
    for name in ("year", "date"):
        year = _YEAR.search(source.get(name, ""))
        if year:
            reference.publication_year = int(year.group(1))
            if source[name].strip() == year.group(1) or name == "year":
                source.pop(name)
            break
    reference.journal = take("journal", "journaltitle")
    if not reference.journal and kind in ("inproceedings", "conference", "incollection", "inbook"):
        reference.journal = take("booktitle")
    reference.volume = take("volume")
    reference.issue = take("number", "issue")
    reference.pages = take("pages")
    reference.publisher = take("publisher")
    doi = take("doi")
    reference.doi = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", doi, flags=re.IGNORECASE)
    reference.extra_fields = {
        name: value for name, value in source.items() if value and name not in _IGNORED_FIELDS
    }
    return reference


def parse_bibtex(text: str) -> ParsedBibliography:
    result = ParsedBibliography()
    reader = _BibtexReader(text)
    while True:
        try:
            for kind, key, fields in reader.entries():
                result.references.append(_reference_from_bibtex(kind, key, fields))
            return result
        except _BibtexError as error:
            # Report the broken entry and go on with the next line that starts one.
            entry_start = reader.entry_start
            line = text.count("\n", 0, entry_start) + 1
            result.problems.append(f"Line {line}: {error}")
            following = re.compile(r"^\s*@", re.MULTILINE).search(text, entry_start + 1)
            if following is None:
                return result
            reader.position = following.start()


# ------------------------------------------------------------------------ RIS

_RIS_LINE = re.compile(r"^([A-Z][A-Z0-9])  ?-(?: (.*))?$")
_RIS_TYPES = {
    "JOUR": "article", "JFULL": "article", "MGZN": "article", "EJOUR": "article",
    "BOOK": "book", "EBOOK": "book", "EDBOOK": "book", "CHAP": "incollection",
    "ECHAP": "incollection", "CONF": "inproceedings", "CPAPER": "inproceedings",
    "THES": "phdthesis", "RPRT": "techreport", "UNPB": "unpublished",
}


def _reference_from_ris(values: dict[str, list[str]]) -> ImportedReference:
    def first(*tags: str) -> str:
        return next((values[tag][0] for tag in tags if values.get(tag)), "")

    kind = _RIS_TYPES.get(first("TY"), "misc")
    year = _YEAR.search(first("PY", "Y1", "DA"))
    pages = first("SP")
    if first("EP") and first("EP") != pages and "-" not in pages:
        pages = f"{pages}\u2013{first('EP')}" if pages else first("EP")
    extras = {
        "abstract": first("AB", "N2"),
        "keywords": ", ".join(values.get("KW", [])),
        "url": first("UR", "L2"),
        "editor": " and ".join(values.get("ED", []) + values.get("A2", [])),
        "address": first("CY"),
        "issn" if kind == "article" else "isbn": first("SN"),
    }
    container = first("JO", "JF", "T2", "JA", "BT")
    if kind in ("phdthesis", "techreport"):
        extras["school" if kind == "phdthesis" else "institution"] = first("PB")
    return ImportedReference(
        entry_type=kind,
        title=first("TI", "T1", "CT"),
        authors=values.get("AU", []) or values.get("A1", []),
        publication_year=int(year.group(1)) if year else None,
        journal=first("JF", "T2", "JO", "JA", "BT") if container else "",
        volume=first("VL"),
        issue=first("IS"),
        pages=pages,
        publisher="" if kind in ("phdthesis", "techreport") else first("PB"),
        doi=re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", first("DO"), flags=re.IGNORECASE),
        extra_fields={
            name: value if name == "url" else escape_bibtex(value)
            for name, value in extras.items() if value
        },
        file_names=[name for name in values.get("L1", []) if name.casefold().endswith(".pdf")],
    )


def parse_ris(text: str) -> ParsedBibliography:
    result = ParsedBibliography()
    values: dict[str, list[str]] = {}
    last_tag = ""
    for line in text.splitlines():
        match = _RIS_LINE.match(line.strip("\ufeff\r").rstrip())
        if match is None:
            if line.strip() and last_tag and values.get(last_tag):
                values[last_tag][-1] += " " + line.strip()  # a value continued on the next line
            continue
        tag, value = match.group(1), " ".join((match.group(2) or "").split())
        last_tag = tag
        if tag == "ER":
            if values:
                result.references.append(_reference_from_ris(values))
            values = {}
        elif value:
            values.setdefault(tag, []).append(value)
    if values.get("TY"):
        result.problems.append("The last entry has no end (ER) line; it was read anyway.")
        result.references.append(_reference_from_ris(values))
    return result


# ---------------------------------------------------------------------- files


def read_bibliography(path: Path) -> ParsedBibliography:
    """Read a .bib or .ris file. File names in it are made absolute."""
    content = path.read_bytes()
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("cp1252", errors="replace")
    is_ris = path.suffix.casefold() == ".ris" or (
        path.suffix.casefold() != ".bib" and re.search(r"^TY  ?- ", text, re.MULTILINE)
    )
    result = parse_ris(text) if is_ris else parse_bibtex(text)
    for number, reference in enumerate(result.references, 1):
        reference.file_names = [str(path.parent / name) for name in reference.file_names]
        if not reference.title:
            label = reference.citation_key or f"entry {number}"
            result.problems.append(f"\u201c{label}\u201d has no title.")
    return result
