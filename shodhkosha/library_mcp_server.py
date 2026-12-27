"""A read-only window on the library for Hermes Agent (Model Context Protocol).

Runs as a separate process that Hermes starts, speaking JSON-RPC over standard
input and output. It reads a private snapshot of the database that ShodhKosha
made for this question, and offers only the tools below: nothing here can
change the library, run a program, or read any other file.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Callable, Optional, TextIO, Union

from shodhkosha.library_database import LibraryDatabase, LibraryDatabaseError
from shodhkosha.library_retrieval import (
    ChatScope,
    LibraryRetriever,
    Source,
    question_words,
    short_label,
    with_greek_letters,
)
from shodhkosha.markdown_library import MarkdownLibrary

SERVE_COMMAND = "--serve-library"
SERVER_NAME = "shodhkosha"
_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
_MAXIMUM_LISTED_PAPERS = 50
_MAXIMUM_PAGES_READ = 3
_MAXIMUM_RESULT_CHARACTERS = 9000  # every page read makes the next step slower


def _tool(name: str, description: str, properties: dict, required: list[str]) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "inputSchema": {"type": "object", "properties": properties, "required": required},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    }


TOOLS = [
    _tool(
        "list_papers",
        "List the papers the user asked about, optionally only those matching some words. "
        "Gives each paper's paper_id.",
        {"words": {"type": "string", "description": "Words in the title, tags or summary."}},
        [],
    ),
    _tool(
        "search_pages",
        "Search the full text of the papers. Returns the best matching pages with their text.",
        {
            "query": {"type": "string", "description": "Specific technical words to look for."},
            "paper_id": {"type": "integer", "description": "Search only this paper."},
        },
        ["query"],
    ),
    _tool(
        "read_pages",
        f"Read whole pages of one paper, up to {_MAXIMUM_PAGES_READ} at a time.",
        {
            "paper_id": {"type": "integer"},
            "first_page": {"type": "integer", "description": "Starts at 1."},
            "last_page": {"type": "integer"},
        },
        ["paper_id", "first_page"],
    ),
]


class ToolError(Exception):
    """Shown to the model, which can then correct its request."""


class LibraryTools:
    """The tools, limited to the papers in ``scope``."""

    def __init__(
        self,
        retriever: LibraryRetriever,
        scope: ChatScope,
        on_page_served: Callable[[Source], None] = lambda _source: None,
    ) -> None:
        self._retriever = retriever
        self._on_page_served = on_page_served
        self._papers = {paper.paper_id: paper for paper in retriever.papers_in_scope(scope)}

    def call(self, name: str, arguments: dict[str, Any]) -> str:
        tools: dict[str, Callable[..., str]] = {
            "list_papers": self._list_papers,
            "search_pages": self._search_pages,
            "read_pages": self._read_pages,
        }
        if name not in tools:
            raise ToolError(f"There is no tool named {name}.")
        try:
            return tools[name](**arguments)
        except (TypeError, ValueError) as error:
            raise ToolError(f"Those arguments cannot be used: {error}") from error

    def _paper(self, paper_id: int):
        paper = self._papers.get(int(paper_id))
        if paper is None:
            raise ToolError(f"There is no paper {paper_id} here. Use list_papers to see them.")
        return paper

    def _list_papers(self, words: str = "") -> str:
        wanted = question_words(str(words))
        matches = [
            paper for paper in self._papers.values()
            if not wanted
            or any(
                word in f"{paper.title} {' '.join(paper.tags)} {paper.summary}".casefold()
                for word in wanted
            )
        ]
        lines = [f"{len(matches)} of {len(self._papers)} papers:"]
        if not matches:
            matches = list(self._papers.values())
            lines = [f"No title, tag or summary has those words. All {len(matches)} papers:"]
        for paper in matches[:_MAXIMUM_LISTED_PAPERS]:
            lines.append(f"- paper_id {paper.paper_id}: {paper.title} ({short_label(paper)})")
        if len(matches) > _MAXIMUM_LISTED_PAPERS:
            lines.append("The rest are not shown. Give words to narrow the list.")
        return "\n".join(lines)

    def _search_pages(self, query: str, paper_id: Optional[int] = None) -> str:
        words = with_greek_letters(question_words(str(query)))
        if not words:
            raise ToolError("Give at least one specific word to search for.")
        papers = [self._paper(paper_id)] if paper_id is not None else list(self._papers.values())
        sources = self._retriever.sources_from_many(papers, words, _MAXIMUM_RESULT_CHARACTERS)
        if not sources:
            return "No page matches. Try other words."
        return "\n\n".join(
            self._page_heading(source.paper_id, source.page_number) + source.text
            for source in sources
        )

    def _read_pages(self, paper_id: int, first_page: int, last_page: Optional[int] = None) -> str:
        paper = self._paper(paper_id)
        first = int(first_page)
        last = min(int(last_page or first), first + _MAXIMUM_PAGES_READ - 1)
        pages = self._retriever.page_texts(paper.paper_id)
        if not pages:
            raise ToolError("This paper has no readable text.")
        parts = [
            self._page_heading(paper.paper_id, number) + pages[number]
            for number in range(first - 1, last)
            if number in pages
        ]
        if not parts:
            raise ToolError(f"This paper has pages 1 to {max(pages) + 1}.")
        return "\n\n".join(parts)[:_MAXIMUM_RESULT_CHARACTERS]

    def _page_heading(self, paper_id: int, page_number: int) -> str:
        paper = self._papers[paper_id]
        self._on_page_served(Source(paper_id, page_number, short_label(paper), paper.title))
        return (
            f"[P{paper_id}:{page_number + 1}] {paper.title} ({short_label(paper)}), "
            f"page {page_number + 1}\n"
        )


class ToolsForCurrentQuestion:
    """Hermes keeps this server running between questions, so the request file
    is read again before every call: each question has its own snapshot and scope."""

    def __init__(self, request_path: Path) -> None:
        self._request_path = request_path
        self._request: Optional[dict[str, Any]] = None
        self._database: Optional[LibraryDatabase] = None
        self._tools: Optional[LibraryTools] = None

    def call(self, name: str, arguments: dict[str, Any]) -> str:
        try:
            request = json.loads(self._request_path.read_text(encoding="utf-8"))
            if request != self._request or self._tools is None:
                self._open(request)
        except (OSError, ValueError, KeyError, LibraryDatabaseError) as error:
            self._request = None
            raise ToolError(f"The library cannot be read now: {error}") from error
        return self._tools.call(name, arguments)

    def _open(self, request: dict[str, Any]) -> None:
        self.close()
        library_directory = Path(request["library_directory"])
        self._database = LibraryDatabase(
            request["snapshot_path"], read_only=True, library_directory=library_directory
        )
        markdown = MarkdownLibrary(library_directory, self._database)
        served_path = Path(request["served_path"])

        def record(source: Source) -> None:
            entry = [source.paper_id, source.page_number, source.label, source.title]
            with served_path.open("a", encoding="utf-8") as file:
                file.write(json.dumps(entry) + "\n")

        self._tools = LibraryTools(
            LibraryRetriever(self._database, markdown.read_pages),
            ChatScope(request["scope_kind"], request["scope_id"]),
            record,
        )
        self._request = request

    def close(self) -> None:
        self._tools = None
        if self._database is not None:
            self._database.close()
            self._database = None


ToolCaller = Union[LibraryTools, ToolsForCurrentQuestion]


def handle_message(message: dict[str, Any], tools: ToolCaller) -> Optional[dict[str, Any]]:
    """The reply to one JSON-RPC message, or None for a notification."""
    if "id" not in message or "method" not in message:
        return None
    method = message["method"]
    parameters = message.get("params") or {}
    result: dict[str, Any]
    if method == "initialize":
        asked = parameters.get("protocolVersion")
        result = {
            "protocolVersion": asked if asked in _PROTOCOL_VERSIONS else _PROTOCOL_VERSIONS[0],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": "1"},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        try:
            text = tools.call(str(parameters.get("name")), parameters.get("arguments") or {})
            result = {"content": [{"type": "text", "text": text}], "isError": False}
        except ToolError as error:
            result = {"content": [{"type": "text", "text": str(error)}], "isError": True}
    else:
        return {
            "jsonrpc": "2.0",
            "id": message["id"],
            "error": {"code": -32601, "message": f"Unknown method: {method}"},
        }
    return {"jsonrpc": "2.0", "id": message["id"], "result": result}


def serve(tools: ToolCaller, input_stream: TextIO, output_stream: TextIO) -> None:
    for line in input_stream:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        reply = handle_message(message, tools) if isinstance(message, dict) else None
        if reply is not None:
            output_stream.write(json.dumps(reply) + "\n")
            output_stream.flush()


def run_server_command(request_path: str) -> int:
    """``request_path`` is the JSON file ShodhKosha writes for each question."""
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8")
    tools = ToolsForCurrentQuestion(Path(request_path))
    try:
        serve(tools, sys.stdin, sys.stdout)
    finally:
        tools.close()
    return 0
