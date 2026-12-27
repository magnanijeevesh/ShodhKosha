"""Find duplicate references and references with something wrong or missing.

Nothing here changes the library, and nothing is sent anywhere.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from difflib import SequenceMatcher
from pathlib import Path
from typing import Collection, Sequence

from shodhkosha.bibtex_formatter import entry_type_of, parse_author_name
from shodhkosha.library_database import Paper

_MINIMUM_TITLE_KEY_LENGTH = 20
_SIMILAR_TITLE_RATIO = 0.9
_VALID_DOI = re.compile(r"^10\.\d{4,9}/\S+$")
_TYPES_WITH_CONTAINER = frozenset(["article", "inproceedings", "conference", "incollection"])


def title_key(title: str) -> str:
    """Comparison key for titles that ignores case, spacing and punctuation."""
    return "".join(character for character in title.casefold() if character.isalnum())


def pair_key(first_id: int, second_id: int) -> str:
    """How a pair the user said are different references is remembered."""
    return f"{min(first_id, second_id)}-{max(first_id, second_id)}"


def find_duplicate_groups(
    papers: Sequence[Paper], not_duplicates: Collection[str] = ()
) -> list[list[Paper]]:
    """Groups of references that look like the same work.

    They share a DOI or a title, or have nearly the same title, the same first
    author and years at most one apart. Only a suggestion: the user decides.
    """
    group_of = {paper.paper_id: paper.paper_id for paper in papers}

    def root(paper_id: int) -> int:
        while group_of[paper_id] != paper_id:
            paper_id = group_of[paper_id]
        return paper_id

    def join(first: Paper, second: Paper) -> None:
        if pair_key(first.paper_id, second.paper_id) not in not_duplicates:
            group_of[root(second.paper_id)] = root(first.paper_id)

    buckets: dict[tuple[str, str], list[Paper]] = {}
    for paper in papers:
        key = title_key(paper.title)
        if paper.doi.strip():
            buckets.setdefault(("doi", paper.doi.strip().casefold()), []).append(paper)
        if len(key) >= _MINIMUM_TITLE_KEY_LENGTH:
            buckets.setdefault(("title", key), []).append(paper)
            if paper.authors:
                family = title_key(parse_author_name(paper.authors[0]).family)
                buckets.setdefault(("author", family), []).append(paper)
    for (kind, _), members in buckets.items():
        for position, first in enumerate(members):
            for second in members[position + 1 :]:
                if kind != "author" or _are_similar(first, second):
                    join(first, second)

    groups: dict[int, list[Paper]] = {}
    for paper in papers:
        groups.setdefault(root(paper.paper_id), []).append(paper)
    return [group for group in groups.values() if len(group) > 1]


def _are_similar(first: Paper, second: Paper) -> bool:
    if first.publication_year and second.publication_year:
        if abs(first.publication_year - second.publication_year) > 1:
            return False
    titles = title_key(first.title), title_key(second.title)
    # "Part I" and "Part II", or the 2019 and 2020 editions, are different works.
    if re.findall(r"\d+", titles[0]) != re.findall(r"\d+", titles[1]):
        return False
    parts = [re.search(r"\bpart\s+(\w+)", p.title.casefold()) for p in (first, second)]
    if (parts[0] and parts[0].group(1)) != (parts[1] and parts[1].group(1)):
        return False
    matcher = SequenceMatcher(None, *titles, autojunk=False)
    return matcher.quick_ratio() >= _SIMILAR_TITLE_RATIO and matcher.ratio() >= _SIMILAR_TITLE_RATIO


@dataclass(frozen=True)
class Problem:
    paper_id: int
    title: str
    message: str


def check_references(papers: Sequence[Paper]) -> list[Problem]:
    """What is missing or looks wrong, in the order of the references given."""
    problems = []
    for paper in papers:
        for message in _problems_of(paper):
            problems.append(
                Problem(paper.paper_id, paper.title or Path(paper.file_path).stem, message)
            )
    return problems


def _problems_of(paper: Paper) -> list[str]:
    messages = []
    kind = entry_type_of(paper)
    title = paper.title.strip()
    if not title:
        messages.append("No title")
    elif paper.has_pdf and title_key(title) == title_key(Path(paper.file_path).stem):
        if " " not in title:
            messages.append("The title is only the file name")
    elif len(title) > 15 and title.isupper():
        messages.append("The title is in capitals")
    if not paper.authors:
        if not paper.extra_fields.get("editor"):
            messages.append("No authors")
    else:
        odd = [
            name for name in paper.authors
            if not name.startswith("{")
            and (re.search(r"\d|@|;|\bet al\b", name) or re.search(r"\band\b", name))
        ]
        if odd:
            messages.append(f"Author name looks wrong: {odd[0]}")
    if not paper.publication_year:
        messages.append("No year")
    elif paper.publication_year > date.today().year + 1:
        messages.append(f"The year {paper.publication_year} is in the future")
    if kind in _TYPES_WITH_CONTAINER and not paper.journal.strip():
        messages.append("No journal" if kind == "article" else "No book or proceedings title")
    if paper.doi.strip() and not _VALID_DOI.match(paper.doi.strip()):
        messages.append(f"The DOI is not valid: {paper.doi.strip()}")
    numbers = re.fullmatch(r"\s*(\d+)\s*[-\u2010-\u2015]+\s*(\d+)\s*", paper.pages)
    if numbers and len(numbers[1]) == len(numbers[2]) and int(numbers[1]) > int(numbers[2]):
        messages.append(f"The page range runs backwards: {paper.pages}")
    if paper.has_pdf and not Path(paper.file_path).exists():
        messages.append("The PDF file is missing from the library folder")
    return messages
