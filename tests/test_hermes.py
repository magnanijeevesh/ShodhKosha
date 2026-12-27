"""Tests for the Hermes connection. Hermes and Ollama are simulated."""

import json
import os
import stat
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shodhkosha import hermes_assistant  # noqa: E402
from shodhkosha.hermes_assistant import HermesAssistant  # noqa: E402
from shodhkosha.library_chat import ChatRequest, page_tags_to_citations  # noqa: E402
from shodhkosha.library_database import LibraryDatabase, PageText  # noqa: E402
from shodhkosha.library_mcp_server import (  # noqa: E402
    TOOLS,
    LibraryTools,
    ToolError,
    ToolsForCurrentQuestion,
    handle_message,
)
from shodhkosha.library_retrieval import (  # noqa: E402
    SCOPE_COLLECTION,
    ChatScope,
    LibraryRetriever,
    Source,
)
from shodhkosha.model_gate import ModelGate, refusal_reason  # noqa: E402
from shodhkosha.paper_analysis import AiError  # noqa: E402

ALLOWED = {"mcp__shodhkosha__search_pages"}
CHAT = "/v1/chat/completions"


def tool(name: str) -> dict:
    return {"type": "function", "function": {"name": name}}


class GateTests(unittest.TestCase):
    def test_only_library_tools_and_the_chosen_model_pass(self) -> None:
        good = {"model": "m", "tools": [tool("mcp__shodhkosha__search_pages")]}
        self.assertEqual(refusal_reason(CHAT, good, "m", ALLOWED), "")
        self.assertEqual(refusal_reason(CHAT, {"model": "m"}, "m", ALLOWED), "")
        for path, body in (
            (CHAT, {"model": "m", "tools": good["tools"] + [tool("terminal")]}),
            (CHAT, {"model": "m", "tools": ["odd"]}),
            (CHAT, {"model": "m", "functions": [{"name": "terminal"}]}),
            (CHAT, {"model": "big:cloud"}),
            (CHAT, None),
            ("/v1/responses", {"model": "m"}),
            ("/api/chat", {"model": "m"}),
            ("/api/delete", {"model": "m"}),
        ):
            self.assertTrue(refusal_reason(path, body, "m", ALLOWED), (path, body))

    def test_requests_over_http(self) -> None:
        received = []

        class Ollama(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"answer")

            def log_message(self, *_: object) -> None:
                pass

        upstream = HTTPServer(("127.0.0.1", 0), Ollama)
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        self.addCleanup(upstream.server_close)
        self.addCleanup(upstream.shutdown)
        gate = ModelGate(f"http://127.0.0.1:{upstream.server_address[1]}", ALLOWED)
        self.addCleanup(gate.close)

        def ask(body: dict) -> bytes:
            request = urllib.request.Request(gate.url + CHAT, json.dumps(body).encode())
            return urllib.request.urlopen(request, timeout=10).read()

        with self.assertRaises(urllib.error.HTTPError):
            ask({"model": "m"})  # closed until a question opens it
        gate.open_for("m")
        self.assertEqual(ask({"model": "m"}), b"answer")
        with self.assertRaises(urllib.error.HTTPError):
            ask({"model": "m", "tools": [tool("terminal")]})
        self.assertIn("terminal", gate.violation)
        gate.shut()
        with self.assertRaises(urllib.error.HTTPError):
            ask({"model": "m"})
        self.assertEqual(received, [{"model": "m"}])


class LibraryFixture(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.database = LibraryDatabase(self.directory / "library.sqlite3")
        self.addCleanup(self.database.close)
        self.papers = []
        for title in ("Gold", "Silver"):
            paper = self.database.add_paper(
                f"{title}.pdf", title, title=title, authors=["Ada Lovelace"], publication_year=1843
            )
            self.database.replace_page_texts(
                paper.paper_id, [PageText(0, f"{title} is a metal."), PageText(1, "The end.")]
            )
            self.papers.append(paper)
        self.collection = self.database.create_collection("Thesis")
        self.database.add_papers_to_collection(
            self.collection.collection_id, [self.papers[0].paper_id]
        )


class LibraryServerTests(LibraryFixture):
    def test_tools_stay_inside_the_scope(self) -> None:
        served = []
        scope = ChatScope(SCOPE_COLLECTION, self.collection.collection_id)
        tools = LibraryTools(LibraryRetriever(self.database), scope, served.append)
        found = tools.call("search_pages", {"query": "metal"})
        self.assertIn("[P1:1] Gold", found)
        self.assertNotIn("Silver", found + tools.call("list_papers", {}))
        self.assertEqual([(s.paper_id, s.page_number) for s in served], [(1, 0)])
        for name, arguments in (
            ("read_pages", {"paper_id": self.papers[1].paper_id, "first_page": 1}),
            ("read_pages", {"paper_id": 1, "first_page": 9}),
            ("read_pages", {"path": "/etc/passwd"}),
            ("terminal", {"command": "ls"}),
        ):
            with self.assertRaises(ToolError):
                tools.call(name, arguments)

    def test_protocol(self) -> None:
        tools = LibraryTools(LibraryRetriever(self.database), ChatScope())
        reply = handle_message({"id": 1, "method": "tools/list"}, tools)
        self.assertEqual(reply["result"]["tools"], TOOLS)
        self.assertIsNone(handle_message({"method": "notifications/initialized"}, tools))
        reply = handle_message(
            {"id": 2, "method": "tools/call", "params": {"name": "rm", "arguments": {}}}, tools
        )
        self.assertTrue(reply["result"]["isError"])
        self.assertIn("error", handle_message({"id": 3, "method": "resources/read"}, tools))

    def test_each_question_has_its_own_scope(self) -> None:
        request_path = self.directory / "request.json"
        tools = ToolsForCurrentQuestion(request_path)
        self.addCleanup(tools.close)
        with self.assertRaises(ToolError):
            tools.call("list_papers", {})
        request = {
            "library_directory": str(self.directory),
            "snapshot_path": str(self.directory / "library.sqlite3"),
            "served_path": str(self.directory / "served"),
            "scope_kind": "library",
            "scope_id": None,
        }
        request_path.write_text(json.dumps(request))
        self.assertIn("Silver", tools.call("list_papers", {}))
        request.update(scope_kind="collection", scope_id=self.collection.collection_id)
        request_path.write_text(json.dumps(request))
        self.assertNotIn("Silver", tools.call("list_papers", {}))


class CitationTagTests(unittest.TestCase):
    def test_only_pages_that_were_served_can_be_cited(self) -> None:
        sources = [Source(1, 6, "A", "A"), Source(2, 0, "B", "B")]
        self.assertEqual(
            page_tags_to_citations("X [P1:7]. Y [P2:1, P1:7]. Z [P1:9].", sources),
            "X [S1]. Y [S2, S1]. Z .",
        )


@unittest.skipIf(sys.platform == "win32", "the stand-in for Hermes is a script")
class AssistantTests(LibraryFixture):
    def _assistant(self, events: list[dict], exit_code: int = 0) -> HermesAssistant:
        """An assistant whose Hermes is a script that prints these events."""
        program = self.directory / "hermes"
        program.write_text(
            f"#!{sys.executable}\nimport json, os, sys\n"
            "prompt = sys.stdin.read()\n"
            "record = {'arguments': sys.argv[1:], 'environment': dict(os.environ), "
            "'prompt': prompt}\n"
            f"open({str(self.directory / 'seen.json')!r}, 'w').write(json.dumps(record))\n"
            f"for event in {events!r}:\n    print(json.dumps(event), flush=True)\n"
            f"sys.exit({exit_code})\n"
        )
        program.chmod(program.stat().st_mode | stat.S_IXUSR)
        for target, value in (("find_hermes", str(program)), ("resolve_model", "m")):
            patcher = mock.patch.object(hermes_assistant, target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        assistant = HermesAssistant(
            self.directory / "home", self.directory, self.database.database_path
        )
        self.addCleanup(assistant.close)
        return assistant

    def test_answer_and_private_setup(self) -> None:
        assistant = self._assistant([
            {"type": "text", "text": "Let me look."},
            {"type": "tool_use", "name": "mcp__shodhkosha__search_pages"},
            {"type": "tool_result", "name": "mcp__shodhkosha__search_pages"},
            {"type": "text", "text": "It is a metal."},
            {"type": "result", "exit_code": 0},
        ])
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "secret"}):
            pieces = list(assistant.stream(ChatRequest("What is gold?", [Source(1, 6, "A", "Au", "Shiny")]), ChatScope()))
        kinds = [kind for kind, _ in pieces]
        self.assertEqual(
            kinds, ["status", "sources", "text", "restart", "status", "sources", "text"]
        )
        seen = json.loads((self.directory / "seen.json").read_text())
        self.assertNotIn("OPENAI_API_KEY", seen["environment"])
        self.assertEqual(seen["environment"]["HERMES_HOME"], str(self.directory / "home"))
        self.assertIn("What is gold?", seen["prompt"])
        self.assertIn("[P1:7] Au (A), page 7\nShiny", seen["prompt"])
        self.assertNotIn("What is gold?", " ".join(seen["arguments"]))
        config = json.loads((self.directory / "home" / "config.yaml").read_text())
        self.assertEqual(config["platform_toolsets"], {"cli": ["shodhkosha"]})
        self.assertNotIn("11434", config["model"]["base_url"])  # through the gate, never direct

    def test_other_tools_and_failures_end_the_answer(self) -> None:
        for events, exit_code, expected in (
            ([{"type": "tool_use", "name": "terminal"}], 0, "terminal"),
            ([{"type": "result", "exit_code": 1, "error": "no model"}], 1, "no model"),
            ([], 3, "could not finish"),
        ):
            assistant = self._assistant(events, exit_code)
            with self.assertRaises(AiError) as raised:
                list(assistant.stream(ChatRequest("Q"), ChatScope()))
            self.assertIn(expected, str(raised.exception))


if __name__ == "__main__":
    unittest.main()
