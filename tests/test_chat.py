"""Tests for the chat: finding pages, prompting, citations, history and the panel."""

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shodhkosha.chat_history import ChatHistory, ChatMessage  # noqa: E402
from shodhkosha.library_chat import (  # noqa: E402
    ChatRequest,
    ChatTurn,
    build_messages,
    link_citations,
    page_tags_to_citations,
    recent_history,
    simplify_math,
    stream_answer,
)
from shodhkosha.library_database import LibraryDatabase, PageText  # noqa: E402
from shodhkosha.library_retrieval import (  # noqa: E402
    SCOPE_COLLECTION,
    SCOPE_PAPER,
    ChatScope,
    LibraryRetriever,
    Source,
    best_excerpt,
    search_words,
)
from shodhkosha.paper_analysis import AiUnavailableError  # noqa: E402

SOURCES = [Source(7, 3, "Lovelace 2023", "Light", "Gold is bright."), Source(8, 0, "Bohr 1913", "Atoms")]


class RetrievalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database = LibraryDatabase(":memory:")
        self.addCleanup(self.database.close)
        self.gold = self._add("Gold Particles", ["Introduction.", "Gold absorbs at 532 nm."])
        self.water = self._add("Water", ["Water is wet.", "Gold is not mentioned much."])
        self.retriever = LibraryRetriever(self.database)

    def _add(self, title: str, pages: list[str]):
        paper = self.database.add_paper(f"{title}.pdf", title, title=title, authors=["Ada Lovelace"])
        self.database.replace_page_texts(
            paper.paper_id, [PageText(n, text) for n, text in enumerate(pages)]
        )
        return paper

    def test_words(self) -> None:
        self.assertEqual(search_words("What is the thermo-optic effect?"), ["thermo-optic", "effect"])
        self.assertIn("β2", search_words("Which beta2 value?"))
        self.assertEqual(search_words("And why?", "Gold absorption"), ["gold", "absorption"])

    def test_scopes(self) -> None:
        def found(scope):
            return {(s.paper_id, s.page_number)
                    for s in self.retriever.find_sources(scope, ["gold", "absorbs"])}

        self.assertEqual(found(ChatScope()), {(self.gold.paper_id, 1), (self.water.paper_id, 1)})
        self.assertEqual(
            found(ChatScope(SCOPE_PAPER, self.gold.paper_id)),
            {(self.gold.paper_id, 0), (self.gold.paper_id, 1)},  # short, so given whole
        )
        parent = self.database.create_collection("Thesis")
        child = self.database.create_collection("Chapter", parent.collection_id)
        self.database.add_papers_to_collection(child.collection_id, [self.water.paper_id])
        self.assertEqual(
            found(ChatScope(SCOPE_COLLECTION, parent.collection_id)), {(self.water.paper_id, 1)}
        )

    def test_long_paper_stays_in_budget_and_keeps_the_matching_page(self) -> None:
        paper = self._add("Long", [f"filler {n} " * 300 for n in range(20)] + ["the zirconium page"])
        sources = self.retriever.find_sources(
            ChatScope(SCOPE_PAPER, paper.paper_id), ["zirconium"], budget=8000
        )
        self.assertLessEqual(sum(len(s.text) for s in sources), 8000)
        self.assertIn(20, [s.page_number for s in sources])
        self.assertIn(0, [s.page_number for s in sources])

    def test_page_with_more_of_the_words_comes_first(self) -> None:
        paper = self._add("Adam", ["beta " * 40, "A good default for beta is 0.999."])
        ranked = self.database.rank_pages(["default", "beta"], [paper.paper_id], 5)
        self.assertEqual(ranked[0], (paper.paper_id, 1))

    def test_markdown_is_preferred_and_excerpt_finds_the_words(self) -> None:
        retriever = LibraryRetriever(self.database, lambda _id: {1: "| gold | 532 |"})
        self.assertEqual(retriever.page_texts(self.gold.paper_id)[1], "| gold | 532 |")
        text = "x " * 3000 + "the needle here " + "y " * 3000
        self.assertIn("needle", best_excerpt(text, ["needle"], 500))
        self.assertLessEqual(len(best_excerpt(text, ["needle"], 500)), 502)

    def test_question_with_search_syntax_is_harmless(self) -> None:
        self.assertEqual(self.database.rank_pages(['x"y', "NEAR(", "*"], [self.gold.paper_id], 5), [])


class PromptTests(unittest.TestCase):
    def test_messages_and_history(self) -> None:
        history = [ChatTurn("user", "Old?"), ChatTurn("assistant", "Yes [S9].")]
        messages = build_messages(ChatRequest("Why?", SOURCES, "2 papers", history))
        self.assertEqual([m["role"] for m in messages], ["system", "user", "assistant", "user"])
        self.assertEqual(messages[2]["content"], "Yes .")
        self.assertIn("[S1] Light (Lovelace 2023), page 4\nGold is bright.", messages[3]["content"])
        long = [ChatTurn("user", "a" * 50), ChatTurn("assistant", "b" * 50), ChatTurn("user", "c")]
        self.assertEqual([t.content for t in recent_history(long, 60)], ["c"])

    def test_citations_become_links_and_invented_ones_vanish(self) -> None:
        self.assertEqual(
            link_citations("Bright [S1, S2].", SOURCES),
            "Bright ([Lovelace 2023, p. 4](cite:7/3); [Bohr 1913, p. 1](cite:8/0)).",
        )
        self.assertEqual(link_citations("Dark [S5] and [12].", SOURCES), "Dark  and [12].")

    def test_simple_formulas(self) -> None:
        self.assertEqual(simplify_math(r"$\beta_1 = 0.9$, $10^{-9}$"), "β₁ = 0.9, 10⁻⁹")
        self.assertEqual(simplify_math("10<sup>−9</sup> H<sub>2</sub>O"), "10⁻⁹ H₂O")
        self.assertEqual(simplify_math("It costs $5 or $6."), "It costs $5 or $6.")

    def test_stream(self) -> None:
        calls = []

        class Client:
            def chat(self, **arguments):
                calls.append(arguments)
                if arguments["think"]:
                    raise RuntimeError('"m" does not support thinking')
                yield {"message": {"content": "Hel"}}
                yield {"message": {"content": "lo"}}

        request = ChatRequest("Hi", model_name="m", think=True)
        self.assertEqual(list(stream_answer(request, Client())), [("text", "Hel"), ("text", "lo")])
        self.assertEqual([call["think"] for call in calls], [True, False])
        with self.assertRaises(AiUnavailableError):
            list(stream_answer(ChatRequest("Hi", model_name="big:cloud"), Client()))


class HistoryTests(unittest.TestCase):
    def test_chats_are_kept_per_library_without_page_text(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chats.sqlite3"
            history = ChatHistory(path, "/library/a")
            chat = history.create_chat("What   is gold?")
            history.add_message(chat.chat_id, ChatMessage("user", "What is gold?", "Whole library"))
            history.add_message(chat.chat_id, ChatMessage("assistant", "Metal [S1]", "m", SOURCES))
            history.close()
            self.assertNotIn(b"Gold is bright", path.read_bytes())
            other = ChatHistory(path, "/library/b")
            self.assertEqual(other.list_chats(), [])
            other.close()
            history = ChatHistory(path, "/library/a")
            self.assertEqual([c.title for c in history.list_chats()], ["What is gold?"])
            answer = history.list_messages(chat.chat_id)[1]
            self.assertEqual((answer.sources[0].paper_id, answer.sources[0].page_number), (7, 3))
            history.delete_chat(chat.chat_id)
            self.assertEqual(history.list_messages(chat.chat_id), [])
            history.close()


class ChatWidgetTests(unittest.TestCase):
    def setUp(self) -> None:
        from PyQt6.QtWidgets import QApplication

        from shodhkosha.chat_widget import ChatWidget

        self.application = QApplication.instance() or QApplication([])
        self.database = LibraryDatabase(":memory:")
        self.addCleanup(self.database.close)
        self.paper = self.database.add_paper("a.pdf", "a", title="Gold", authors=["Ada Lovelace"])
        self.database.replace_page_texts(self.paper.paper_id, [PageText(0, "Gold is yellow.")])
        self.history = ChatHistory(":memory:", "library")
        self.panel = ChatWidget(LibraryRetriever(self.database), self.history)
        self.addCleanup(self.panel.finish_background_work)

    def _wait(self, condition) -> None:
        deadline = time.monotonic() + 10
        while not condition() and time.monotonic() < deadline:
            self.application.processEvents()
            time.sleep(0.005)
        self.assertTrue(condition())

    def _ask(self, question: str, answer) -> None:
        self.panel._question_field.setPlainText(question)
        with mock.patch("shodhkosha.chat_widget.stream_answer", answer):
            self.panel.send_question()
            self._wait(lambda: self.panel.is_answering is False or answer.started.is_set())

    def test_answer_is_shown_stored_and_linked(self) -> None:
        def answer(_request):
            answer.started.set()
            yield "text", "It is **yellow** [S1]. <img src='x'>"

        answer.started = threading.Event()
        self._ask("What colour is gold?", answer)
        self._wait(lambda: not self.panel.is_answering)
        shown = self.panel._view.toPlainText()
        self.assertIn("It is yellow (Lovelace, p. 1)", shown)
        self.assertIn(f'href="cite:{self.paper.paper_id}/0"', self.panel._view.toHtml())
        clicked = []
        self.panel.page_requested.connect(lambda *place: clicked.append(place))
        from PyQt6.QtCore import QUrl

        self.panel._on_link_clicked(QUrl(f"cite:{self.paper.paper_id}/0"))
        self.panel._on_link_clicked(QUrl("https://example.com"))
        self.assertEqual(clicked, [(self.paper.paper_id, 0)])
        [chat] = self.history.list_chats()
        self.assertEqual(len(self.history.list_messages(chat.chat_id)), 2)

    def test_stop_keeps_the_partial_answer_and_ignores_the_rest(self) -> None:
        release = threading.Event()

        def answer(_request):
            yield "text", "First part."
            answer.started.set()
            release.wait(10)
            yield "text", " Second part."

        answer.started = threading.Event()
        self._ask("Tell me", answer)
        self._wait(lambda: bool(self.panel._answer))
        self.panel.stop_answer()
        self.assertFalse(self.panel.is_answering)
        release.set()
        self._wait(lambda: not self.panel._abandoned_workers)
        self.assertEqual(self.panel._messages[-1].content, "First part.")
        self.assertIn("stopped", self.panel._messages[-1].note)

    def test_bold_marks_inside_a_page_tag_are_understood(self) -> None:
        sources = [Source(2, 1, "Kingma 2015", "Adam")]
        for tag in ("[P2:2]", "[**P2:2]**", "[**P2:2**]", "**[P2:2**]", "[_P2:2_]"):
            self.assertEqual(page_tags_to_citations(f"0.999 {tag} yes", sources), "0.999 [S1] yes")
        self.assertEqual(page_tags_to_citations("**so [P2:2]**", sources), "**so [S1]**")

    def test_answer_without_a_real_page_is_marked(self) -> None:
        def answer(_request):
            answer.started.set()
            yield "text", "I just know it [P1:5] [S9]."

        answer.started = threading.Event()
        self._ask("What is gold made of?", answer)
        self._wait(lambda: not self.panel.is_answering)
        self.assertIn("cites no page", self.panel._messages[-1].note)
        self.assertNotIn("P1:5", self.panel._view.toPlainText())

    def test_failure_is_shown(self) -> None:
        def answer(_request):
            answer.started.set()
            raise AiUnavailableError("Ollama is not running.")
            yield

        answer.started = threading.Event()
        self._ask("Hello there", answer)
        self._wait(lambda: not self.panel.is_answering)
        self.assertIn("Ollama is not running.", self.panel._view.toPlainText())


if __name__ == "__main__":
    unittest.main()
