"""Find the pages of the library that bear on a question, for the chat.

Uses the full-text index that already exists, ranked by relevance, and the
Markdown copy of a page where there is one. No Qt here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Optional, Sequence

from shodhkosha.bibtex_formatter import parse_author_name
from shodhkosha.library_database import LibraryDatabase, Paper, PaperFilter

SCOPE_PAPER = "paper"
SCOPE_COLLECTION = "collection"
SCOPE_LIBRARY = "library"

HERMES_CONTEXT_CHARACTERS = 9000  # Hermes can look up more itself
CONTEXT_CHARACTERS = 18000  # about 5,500 tokens; more makes the first word slow to come
MAXIMUM_EXCERPT_CHARACTERS = 4500  # a typical page is given whole
MAXIMUM_PAGES_PER_PAPER = 3  # when several papers are searched
MAXIMUM_OVERVIEW_PAPERS = 40

_STOP_WORDS = frozenset(
    """a about above according after all also am an and any are as at be been being between
    both but by can could describe did do does doing each explain find for from further get
    give had has have having he her here how i if in into is it its just know like list main
    make many me more most much my no not of on only or other our out over paper papers please
    same say says she show so some such summarise summarize tell than that the their them then
    there these they this those through to too under up use used using very was we were what
    when where which while who why will with would you your""".split()
)

# People type "beta2"; papers print "β2", sometimes with a look-alike character.
_GREEK_LETTERS = {
    "alpha": "α", "beta": "βϐ", "gamma": "γ", "delta": "δΔ∆", "epsilon": "εϵ", "zeta": "ζ",
    "eta": "η", "theta": "θϑ", "kappa": "κ", "lambda": "λ", "mu": "μµ", "nu": "ν", "xi": "ξ",
    "pi": "π", "rho": "ρ", "sigma": "σ", "tau": "τ", "phi": "φϕ", "chi": "χ", "psi": "ψ",
    "omega": "ωΩ",
}
_GREEK_WORD = re.compile(rf"({'|'.join(_GREEK_LETTERS)})(\d*)")


@dataclass(frozen=True)
class ChatScope:
    """What a question is about: one paper, one collection, or everything."""

    kind: str = SCOPE_LIBRARY
    item_id: Optional[int] = None


@dataclass(frozen=True)
class Source:
    """One page (zero-based) offered to the model, cited as [S1], [S2], ..."""

    paper_id: int
    page_number: int
    label: str  # for example "Lovelace 2023"
    title: str
    text: str = ""


def short_label(paper: Paper) -> str:
    """'Lovelace 2023', or the start of the title when no author is known."""
    if paper.authors:
        name = parse_author_name(paper.authors[0]).family
    else:
        words = paper.title.split()
        name = " ".join(words[:4]) + ("\u2026" if len(words) > 4 else "") or "Untitled"
    return f"{name} {paper.publication_year}" if paper.publication_year else name


def question_words(text: str) -> list[str]:
    """The words of a question worth searching for, without repeats."""
    words = re.findall(r"\w+(?:-\w+)*", text.casefold())
    useful = [word for word in words if word not in _STOP_WORDS and (len(word) > 1 or word.isdigit())]
    return list(dict.fromkeys(useful))


def search_words(question: str, previous_question: str = "") -> list[str]:
    """Words to look up; a short follow-up borrows those of the question before it."""
    words = question_words(question)
    if len(words) < 4 and previous_question:
        words = list(dict.fromkeys(words + question_words(previous_question)))
    return with_greek_letters(words)


def with_greek_letters(words: Sequence[str]) -> list[str]:
    """Add the symbol for every spelled-out Greek letter: beta2 also finds β2."""
    result = list(words)
    for word in words:
        match = _GREEK_WORD.fullmatch(word)
        if match:
            result += [letter + match.group(2) for letter in _GREEK_LETTERS[match.group(1)]]
    return result


def best_excerpt(text: str, words: Sequence[str], limit: int = MAXIMUM_EXCERPT_CHARACTERS) -> str:
    """The stretch of a long page that mentions the most of the words."""
    text = text.strip()
    if len(text) <= limit:
        return text
    folded = text.casefold()
    step = max(limit // 6, 1)

    def score(start: int) -> tuple[int, int]:
        window = folded[start : start + limit]
        counts = [window.count(word) for word in words]
        return sum(1 for count in counts if count), sum(counts)

    starts = [min(start, len(text) - limit) for start in range(0, len(text) - limit + step, step)]
    scores = [score(start) for start in starts]
    # Of equally good places take the middle one, so a match is not cut off at an edge.
    tied = [start for start, value in zip(starts, scores) if value == max(scores)]
    start = tied[len(tied) // 2]
    excerpt = text[start : start + limit]
    if start:
        excerpt = "\u2026" + excerpt.partition(" ")[2]
    if start + limit < len(text):
        excerpt = excerpt.rpartition(" ")[0] + "\u2026"
    return excerpt


class LibraryRetriever:
    """``read_markdown_pages`` returns a paper's Markdown by page, or {}."""

    def __init__(
        self,
        database: LibraryDatabase,
        read_markdown_pages: Callable[[int], dict[int, str]] = lambda _paper_id: {},
    ) -> None:
        self._database = database
        self._read_markdown_pages = read_markdown_pages

    def papers_in_scope(self, scope: ChatScope) -> list[Paper]:
        if scope.kind == SCOPE_PAPER:
            return [self._database.get_paper(scope.item_id)] if scope.item_id is not None else []
        if scope.kind == SCOPE_COLLECTION:
            collection_ids = [
                scope.item_id, *self._database.collection_descendant_ids(scope.item_id)
            ]
            papers: dict[int, Paper] = {}
            for collection_id in collection_ids:
                for paper in self._database.search_papers(PaperFilter(collection_id=collection_id)):
                    papers.setdefault(paper.paper_id, paper)
            return list(papers.values())
        return self._database.search_papers()

    def page_texts(self, paper_id: int) -> dict[int, str]:
        """Every readable page: Markdown where available, otherwise the indexed text."""
        pages = dict(self._database.get_page_texts(paper_id))
        pages.update(
            {number: text for number, text in self._read_markdown_pages(paper_id).items() if text}
        )
        return {number: pages[number] for number in sorted(pages) if pages[number].strip()}

    def find_sources(
        self, scope: ChatScope, words: Sequence[str], budget: int = CONTEXT_CHARACTERS
    ) -> list[Source]:
        papers = self.papers_in_scope(scope)
        if scope.kind == SCOPE_PAPER:
            return self._sources_from_paper(papers[0], words, budget) if papers else []
        return self.sources_from_many(papers, words, budget)

    def _sources_from_paper(self, paper: Paper, words: Sequence[str], budget: int) -> list[Source]:
        """The whole paper if it fits, otherwise its opening page and the best matches."""
        pages = self.page_texts(paper.paper_id)
        if sum(map(len, pages.values())) > budget:
            ranked = [
                page for _paper_id, page in self._database.rank_pages(words, [paper.paper_id], 50)
            ]
            order = dict.fromkeys([*list(pages)[:1], *ranked, *pages])
            chosen: dict[int, str] = {}
            remaining = budget
            for number in order:
                if number not in pages:
                    continue
                if remaining < 500:
                    break
                text = best_excerpt(pages[number], words, min(6000, remaining))
                chosen[number] = text
                remaining -= len(text)
            pages = {number: chosen[number] for number in sorted(chosen)}
        label = short_label(paper)
        return [
            Source(paper.paper_id, number, label, paper.title, text)
            for number, text in pages.items()
        ]

    def sources_from_many(
        self, papers: Sequence[Paper], words: Sequence[str], budget: int
    ) -> list[Source]:
        by_id = {paper.paper_id: paper for paper in papers}
        sources: list[Source] = []
        used_pages: dict[int, int] = {}
        texts: dict[int, dict[int, str]] = {}
        for paper_id, page_number in self._database.rank_pages(words, list(by_id), 60):
            if used_pages.get(paper_id, 0) >= MAXIMUM_PAGES_PER_PAPER:
                continue
            if paper_id not in texts:
                texts[paper_id] = self.page_texts(paper_id)
            text = best_excerpt(texts[paper_id].get(page_number, ""), words)
            if not text:
                continue
            if len(text) > budget:
                break
            budget -= len(text)
            used_pages[paper_id] = used_pages.get(paper_id, 0) + 1
            paper = by_id[paper_id]
            sources.append(Source(paper_id, page_number, short_label(paper), paper.title, text))
        return sources

    def overview(self, scope: ChatScope, words: Sequence[str], with_ids: bool = False) -> str:
        """A list of the papers in a collection or library, best matches first.

        ``with_ids`` adds each paper_id, which the tools of Hermes ask for.
        """
        if scope.kind == SCOPE_PAPER and not with_ids:
            return ""

        def number(paper: Paper) -> str:
            return f" (paper_id {paper.paper_id})" if with_ids else ""

        papers = self.papers_in_scope(scope)

        def relevance(paper: Paper) -> int:
            text = f"{paper.title} {' '.join(paper.tags)} {paper.summary}".casefold()
            return -sum(1 for word in words if word in text)

        listed = sorted(papers, key=relevance)[:MAXIMUM_OVERVIEW_PAPERS]
        heading = f"{len(papers)} papers in total"
        if len(listed) < len(papers):
            heading += f"; the {len(listed)} closest to the question are listed"
        return "\n".join(
            [heading + ":", *(f"- {short_label(paper)}: {paper.title}{number(paper)}" for paper in listed)]
        )
