"""Look up a DOI, arXiv number, PubMed number or ISBN, and search for papers online.

Uses Crossref, arXiv, PubMed and Open Library, which need no account. Only the
identifier or the words searched for are sent. No GUI here; every function blocks,
so the application calls them from background threads.
"""

from __future__ import annotations

import json
import re
import urllib.parse
import xml.etree.ElementTree as ElementTree
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Callable, Optional, Sequence

from shodhkosha.bibliography_import import escape_bibtex
from shodhkosha.doi_lookup import (
    CROSSREF_WORKS_URL,
    BibliographicRecord,
    DoiLookupError,
    fetch,
    look_up_doi,
    parse_crossref_work,
)
from shodhkosha.library_check import title_key

ARXIV_API_URL = "https://export.arxiv.org/api/query?"
PUBMED_API_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
OPEN_LIBRARY_URL = "https://openlibrary.org/api/books?"
SEARCH_TIMEOUT_SECONDS = 20
MAXIMUM_PDF_BYTES = 150_000_000
RESULTS_PER_SERVICE = 15

_ARXIV_NUMBER = r"(?:\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?"
_ARXIV = re.compile(
    rf"^(?:arxiv:\s*|https?://(?:www\.|export\.)?arxiv\.org/(?:abs|pdf|html)/"
    rf"|(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?10\.48550/arxiv\.)?({_ARXIV_NUMBER})(?:\.pdf)?/?$",
    re.IGNORECASE,
)
_ARXIV_STAMP = re.compile(rf"arXiv:\s*({_ARXIV_NUMBER})")
_PUBMED = re.compile(
    r"^(?:pmid:?\s*|https?://pubmed\.ncbi\.nlm\.nih\.gov/)(\d{1,9})/?$", re.IGNORECASE
)
_ISBN = re.compile(r"^(?:isbn(?:-1[03])?:?\s*)?((?:97[89][\s-]?)?(?:\d[\s-]?){9}[\dXx])$", re.IGNORECASE)
_DOI = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?10\.\d{4,9}/\S+$", re.IGNORECASE)


def _is_valid_isbn(digits: str) -> bool:
    values = [10 if character in "Xx" else int(character) for character in digits]
    if len(digits) == 13 and "X" not in digits.upper():
        return sum(v * (3 if i % 2 else 1) for i, v in enumerate(values)) % 10 == 0
    return len(digits) == 10 and sum(v * (10 - i) for i, v in enumerate(values)) % 11 == 0


def identify(text: str) -> Optional[tuple[str, str]]:
    """("doi" | "arxiv" | "pubmed" | "isbn", value), or None if it is something else."""
    text = text.strip()
    for kind, pattern in (("arxiv", _ARXIV), ("pubmed", _PUBMED)):
        match = pattern.match(text)
        if match:
            return kind, match.group(1)
    match = _ISBN.match(text)
    if match:
        digits = re.sub(r"[\s-]", "", match.group(1)).upper()
        if _is_valid_isbn(digits):
            return "isbn", digits
    return ("doi", text) if _DOI.match(text) else None


def find_arxiv_number(first_page_text: str) -> str:
    """The number arXiv prints along the margin of a paper's first page, or ''."""
    match = _ARXIV_STAMP.search(first_page_text)
    return match.group(1) if match else ""


def look_up_identifier(text: str) -> BibliographicRecord:
    kind, value = identify(text) or ("", "")
    if kind == "doi":
        return look_up_doi(value)
    if kind == "arxiv":
        records = _parse_arxiv(
            fetch(ARXIV_API_URL + urllib.parse.urlencode({"id_list": value}), "arXiv",
                  SEARCH_TIMEOUT_SECONDS)
        )
    elif kind == "pubmed":
        records = _fetch_pubmed([value])
    elif kind == "isbn":
        records = _look_up_isbn(value)
    else:
        raise DoiLookupError(
            "Enter a DOI such as 10.1021/acsnano.2c09212, an arXiv number such as "
            "arXiv:1706.03762, PMID:33139868 or an ISBN first."
        )
    if not records:
        raise DoiLookupError(f"Nothing was found for {text.strip()}.")
    return complete_record(records[0])


def complete_record(record: BibliographicRecord) -> BibliographicRecord:
    """For an arXiv paper that has been published, the journal's details as well."""
    if record.source != "arXiv" or record.doi.casefold().startswith("10.48550/"):
        return record
    try:
        published = look_up_doi(record.doi)
    except DoiLookupError:
        return record
    return replace(
        published,
        extra_fields={**record.extra_fields, **published.extra_fields},
        pdf_url=record.pdf_url,
    )


# ---------------------------------------------------------------------- arXiv

_ATOM = {"a": "http://www.w3.org/2005/Atom", "x": "http://arxiv.org/schemas/atom"}


def _parse_xml(content: bytes, service_name: str) -> ElementTree.Element:
    try:
        return ElementTree.fromstring(content)
    except ElementTree.ParseError as error:
        raise DoiLookupError(f"{service_name} sent a reply that could not be read.") from error


def _text(element: Optional[ElementTree.Element]) -> str:
    return " ".join("".join(element.itertext()).split()) if element is not None else ""


def _parse_arxiv(content: bytes) -> list[BibliographicRecord]:
    records = []
    for entry in _parse_xml(content, "arXiv").findall("a:entry", _ATOM):
        address = _text(entry.find("a:id", _ATOM))
        if "/abs/" not in address:
            continue  # arXiv reports errors as entries
        number = re.sub(r"v\d+$", "", address.partition("/abs/")[2])
        category = entry.find("x:primary_category", _ATOM)
        year = re.match(r"\d{4}", _text(entry.find("a:published", _ATOM)))
        extras = {
            "eprint": number,
            "archiveprefix": "arXiv",
            "primaryclass": category.get("term", "") if category is not None else "",
            "url": f"https://arxiv.org/abs/{number}",
            "abstract": escape_bibtex(_text(entry.find("a:summary", _ATOM))),
        }
        records.append(
            BibliographicRecord(
                doi=_text(entry.find("x:doi", _ATOM)) or f"10.48550/arXiv.{number}",
                title=_text(entry.find("a:title", _ATOM)),
                authors=[_text(name) for name in entry.findall("a:author/a:name", _ATOM)],
                publication_year=int(year.group(0)) if year else None,
                entry_type="misc",
                extra_fields={name: value for name, value in extras.items() if value},
                source="arXiv",
                pdf_url=f"https://arxiv.org/pdf/{number}",
            )
        )
    return records


def _search_arxiv(query: str) -> list[BibliographicRecord]:
    words = re.findall(r"[\w.\-]+", query)
    if not words:
        return []
    parameters = {
        "search_query": " AND ".join(f'all:"{word}"' for word in words),
        "max_results": RESULTS_PER_SERVICE,
    }
    return _parse_arxiv(
        fetch(ARXIV_API_URL + urllib.parse.urlencode(parameters), "arXiv", SEARCH_TIMEOUT_SECONDS)
    )


# --------------------------------------------------------------------- PubMed


def _parse_pubmed(content: bytes) -> list[BibliographicRecord]:
    records = []
    for article in _parse_xml(content, "PubMed").iter("PubmedArticle"):
        citation = article.find("MedlineCitation")
        details = citation.find("Article") if citation is not None else None
        if details is None:
            continue
        authors = []
        for author in details.iter("Author"):
            name = f"{_text(author.find('ForeName'))} {_text(author.find('LastName'))}".strip()
            group = _text(author.find("CollectiveName"))
            if name or group:
                authors.append(name or f"{{{group}}}")
        issue = details.find("Journal/JournalIssue")
        year = re.search(r"\d{4}", _text(issue.find("PubDate"))) if issue is not None else None
        doi = next(
            (
                _text(item) for item in article.findall("PubmedData/ArticleIdList/ArticleId")
                if item.get("IdType") == "doi"
            ),
            "",
        )
        pubmed_number = _text(citation.find("PMID"))
        extras = {
            "pmid": pubmed_number,
            "url": f"https://pubmed.ncbi.nlm.nih.gov/{pubmed_number}/",
            "abstract": escape_bibtex(
                " ".join(_text(part) for part in details.findall("Abstract/AbstractText"))
            ),
        }
        records.append(
            BibliographicRecord(
                doi=doi,
                title=_text(details.find("ArticleTitle")).rstrip("."),
                authors=authors,
                publication_year=int(year.group(0)) if year else None,
                journal=_text(details.find("Journal/Title")),
                volume=_text(issue.find("Volume")) if issue is not None else "",
                issue=_text(issue.find("Issue")) if issue is not None else "",
                pages=_text(details.find("Pagination/MedlinePgn")),
                entry_type="article",
                extra_fields={name: value for name, value in extras.items() if value},
                source="PubMed",
            )
        )
    return records


def _fetch_pubmed(numbers: Sequence[str]) -> list[BibliographicRecord]:
    parameters = urllib.parse.urlencode(
        {"db": "pubmed", "id": ",".join(numbers), "retmode": "xml", "tool": "ShodhKosha"}
    )
    return _parse_pubmed(
        fetch(f"{PUBMED_API_URL}efetch.fcgi?{parameters}", "PubMed", SEARCH_TIMEOUT_SECONDS)
    )


def _search_pubmed(query: str) -> list[BibliographicRecord]:
    parameters = urllib.parse.urlencode(
        {"db": "pubmed", "term": query, "retmax": RESULTS_PER_SERVICE, "retmode": "json",
         "sort": "relevance", "tool": "ShodhKosha"}
    )
    content = fetch(f"{PUBMED_API_URL}esearch.fcgi?{parameters}", "PubMed", SEARCH_TIMEOUT_SECONDS)
    try:
        numbers = json.loads(content)["esearchresult"].get("idlist", [])
    except (ValueError, KeyError, AttributeError) as error:
        raise DoiLookupError("PubMed sent a reply that could not be read.") from error
    return _fetch_pubmed(numbers) if numbers else []


# ------------------------------------------------------------------- Crossref


def _search_crossref(query: str, **parameters: object) -> list[BibliographicRecord]:
    if query:
        parameters["query.bibliographic"] = query
    parameters.setdefault("rows", RESULTS_PER_SERVICE + 5)
    address = f"{CROSSREF_WORKS_URL.rstrip('/')}?{urllib.parse.urlencode(parameters)}"
    try:
        works = json.loads(fetch(address, "Crossref", SEARCH_TIMEOUT_SECONDS))["message"]["items"]
    except (ValueError, KeyError, TypeError) as error:
        raise DoiLookupError("Crossref sent a reply that could not be read.") from error
    records = [
        parse_crossref_work(work) for work in works
        if work.get("type") not in ("component", "peer-review", "grant", "journal", "journal-issue")
    ]
    return [record for record in records if record.title][:RESULTS_PER_SERVICE]


# ----------------------------------------------------------------------- ISBN


def _look_up_isbn(isbn: str) -> list[BibliographicRecord]:
    parameters = urllib.parse.urlencode(
        {"bibkeys": f"ISBN:{isbn}", "format": "json", "jscmd": "data"}
    )
    try:
        books = json.loads(
            fetch(OPEN_LIBRARY_URL + parameters, "Open Library", SEARCH_TIMEOUT_SECONDS)
        )
        book = books.get(f"ISBN:{isbn}") if isinstance(books, dict) else None
    except ValueError as error:
        raise DoiLookupError("Open Library sent a reply that could not be read.") from error
    if not book:
        # Publishers also register academic books with Crossref.
        found = [
            record for record in _search_crossref("", filter=f"isbn:{isbn}")
            if record.entry_type == "book"
        ]
        return found[:1]
    year = re.search(r"\b(1[5-9]|20)\d\d\b", str(book.get("publish_date", "")))
    title = ": ".join(str(book[part]) for part in ("title", "subtitle") if book.get(part))

    def names(field_name: str) -> list[str]:
        return [str(item["name"]) for item in book.get(field_name) or [] if item.get("name")]

    extras = {"isbn": isbn, "address": escape_bibtex(", ".join(names("publish_places")[:1]))}
    return [
        BibliographicRecord(
            doi="",
            title=title,
            authors=names("authors"),
            publication_year=int(year.group(0)) if year else None,
            publisher=", ".join(names("publishers")[:1]),
            entry_type="book",
            extra_fields={name: value for name, value in extras.items() if value},
            source="Open Library",
        )
    ]


# ------------------------------------------------------------------ searching

SEARCH_SERVICES: dict[str, Callable[[str], list[BibliographicRecord]]] = {
    "Crossref": _search_crossref,
    "arXiv": _search_arxiv,
    "PubMed": _search_pubmed,
}


def search_online(
    query: str, services: Sequence[str]
) -> tuple[list[BibliographicRecord], list[str]]:
    """Results of all services, best of each first and without repeats, plus what failed.

    A query that is an identifier is looked up instead.
    """
    if identify(query):
        return [look_up_identifier(query)], []
    problems = []
    lists = []
    with ThreadPoolExecutor(max_workers=max(len(services), 1)) as executor:
        futures = [executor.submit(SEARCH_SERVICES[name], query) for name in services]
        for future in futures:
            try:
                lists.append(future.result())
            except DoiLookupError as error:
                problems.append(str(error))
    results: list[BibliographicRecord] = []
    seen: set[str] = set()
    for position in range(max(map(len, lists), default=0)):
        for records in lists:
            if position >= len(records):
                continue
            record = records[position]
            keys = {f"title:{title_key(record.title)}"}
            if record.doi:
                keys.add(f"doi:{record.doi.casefold()}")
            if not keys & seen:
                results.append(record)
            seen |= keys
    return results, problems


def download_pdf(record: BibliographicRecord) -> bytes:
    """The free PDF of a search result; only arXiv offers one here."""
    if not record.pdf_url.startswith("https://arxiv.org/pdf/"):
        raise DoiLookupError("No free PDF is known for this paper.")
    content = fetch(record.pdf_url, "arXiv", 60, MAXIMUM_PDF_BYTES)
    if not content.startswith(b"%PDF"):
        raise DoiLookupError("arXiv did not send a PDF. Try again later.")
    return content
