"""The long Hinglish summary. No Ollama: the model is a stand-in."""

import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from shodhkosha.deep_summary import (  # noqa: E402
    MAXIMUM_PAPER_CHARACTERS,
    SECTIONS,
    DeepSummaryRequest,
    _without_references,
    link_pages,
    numbers_not_in_paper,
    stream_deep_summary,
    tidy_summary,
)
from shodhkosha.library_database import LibraryDatabase  # noqa: E402
from shodhkosha.paper_analysis import AiResponseError  # noqa: E402
from shodhkosha.summary_languages import ENGLISH, SUMMARY_LANGUAGES  # noqa: E402

PAGE = "Gold absorbs light at 532 nm and heats up. " * 20


class FakeClient:
    def __init__(self, answer="Gold 532 nm par garam hota hai [p. 1]."):
        self.answer = answer
        self.calls = []

    def list(self):
        return {"models": [{"model": "qwen3.5:9b"}]}

    def chat(self, **arguments):
        self.calls.append([dict(message) for message in arguments["messages"]])
        yield {"message": {"content": self.answer}}


class DeepSummaryTests(unittest.TestCase):
    def test_every_section_is_asked_for_in_one_conversation(self) -> None:
        client = FakeClient()
        pieces = list(stream_deep_summary(DeepSummaryRequest("Gold", {0: PAGE}), client))
        text = "".join(piece for kind, piece in pieces if kind == "text")
        self.assertEqual(len(client.calls), len(SECTIONS))
        for heading, _ in SECTIONS:
            self.assertIn(f"## {heading}", text)
        self.assertIn("[Page 1]", client.calls[0][1]["content"])
        # Later requests only add to the first, so the paper is read just once.
        self.assertEqual(client.calls[-1][: len(client.calls[0])], client.calls[0])

    def test_english_summary_asks_for_english_only(self) -> None:
        client = FakeClient("Gold heats up at 532 nm [p. 1].")
        request = DeepSummaryRequest("Gold", {0: PAGE}, language=ENGLISH)
        text = "".join(p for kind, p in stream_deep_summary(request, client) if kind == "text")
        self.assertIn("## Background and research gap", text)
        sent = " ".join(message["content"] for message in client.calls[-1])
        for hinglish in ("Hinglish", "bataya", "layak", "aur "):
            self.assertNotIn(hinglish, sent)
        self.assertEqual(len(client.calls), len(SECTIONS))

    def test_every_language_has_its_headings_and_is_asked_for(self) -> None:
        for key, language in SUMMARY_LANGUAGES.items():
            with self.subTest(key):
                client = FakeClient()
                request = DeepSummaryRequest("Gold", {0: PAGE}, language=key)
                pieces = list(stream_deep_summary(request, client))
                text = "".join(piece for kind, piece in pieces if kind == "text")
                self.assertEqual(len(set(language.headings)), len(SECTIONS))
                for heading in language.headings:
                    self.assertIn(f"## {heading}\n", text)
                self.assertIn(language.english_name, client.calls[0][0]["content"])
                self.assertIn(language.english_name, client.calls[-1][-1]["content"])

    def test_long_paper_is_read_in_parts_to_the_last_page(self) -> None:
        client = FakeClient()
        page = "word " * 2500
        pages = {number: f"start{number} {page}" for number in range(10)}
        self.assertGreater(sum(map(len, pages.values())), MAXIMUM_PAPER_CHARACTERS)
        list(stream_deep_summary(DeepSummaryRequest("Long", pages), client))
        note_calls = client.calls[: -len(SECTIONS)]
        read = " ".join(call[0]["content"] for call in note_calls)
        for number in range(10):
            self.assertIn(f"start{number} ", read)

    def test_too_little_text_and_empty_answers_are_errors(self) -> None:
        with self.assertRaises(AiResponseError):
            list(stream_deep_summary(DeepSummaryRequest("Scan", {0: "x"}), FakeClient()))
        with self.assertRaises(AiResponseError):
            list(stream_deep_summary(DeepSummaryRequest("Gold", {0: PAGE}), FakeClient("")))

    def test_reference_list_is_left_out_but_an_appendix_is_kept(self) -> None:
        references = "\n".join(f"[{n}] A. Author. Title. Journal, 20{n:02}." for n in range(10, 40))
        pages = {
            0: "Intro. We list references later.",
            1: f"Conclusion.\nReferences\n{references}",
            2: references,
            3: "Appendix A. More detail about the samples.",
        }
        kept = dict(_without_references(pages))
        self.assertEqual(kept[1], "Conclusion.")
        self.assertEqual(sorted(kept), [0, 1, 3])

    def test_page_tags_are_checked_and_linked(self) -> None:
        text = tidy_summary("A [p. 2], b (pages 1, 9) c [p. 3\u20134] d [p. 12].", 5)
        self.assertEqual(text, "A [p. 2], b [p. 1] c [p. 3\u20134] d .")
        self.assertEqual(tidy_summary("\u91d1\u3010p. 2\u3011\uff08p. 3\uff09", 5), "\u91d1[p. 2][p. 3]")
        self.assertEqual(tidy_summary(r"$\hat{m}_t \leftarrow m_{t-1}$", 5), "m\u0302\u209c \u2190 m\u209c\u208b\u2081")
        self.assertEqual(tidy_summary(r"$v_{t}^\hat + x^{\bar}$", 5), "v\u0302\u209c + x\u0304")
        self.assertEqual(link_pages("[p. 1, 2]", 7), "(p. [1](cite:7/0), [2](cite:7/1))")

    def test_unknown_numbers_are_listed(self) -> None:
        pages = {0: "BLEU 28.4 with 1,000 steps, \u03b2 = 0. 98, _\u03b1_ = 0 _._ 001"}
        self.assertEqual(
            numbers_not_in_paper("28.4, 1000, 0.001, 0.98 aur 41.8 [p. 77], 3 cheezein", pages), ["41.8"]
        )


class DeepSummaryWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from shodhkosha.deep_summary_widget import DeepSummaryWidget

        self.database = LibraryDatabase(":memory:")
        self.addCleanup(self.database.close)
        self.paper = self.database.add_paper(None, None, title="Gold")
        self.panel = DeepSummaryWidget(self.database, lambda _paper_id: {0: PAGE, 1: "more"})
        self.addCleanup(self.panel.finish_background_work)
        self.panel.set_paper(self.paper)

    def _write(self, pieces) -> None:
        with mock.patch(
            "shodhkosha.deep_summary_widget.stream_deep_summary", lambda _request: iter(pieces)
        ), mock.patch.object(
            QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes
        ):
            self.panel.write_or_stop()
            deadline = time.time() + 5
            while self.panel.is_writing and time.time() < deadline:
                self.application.processEvents()
                time.sleep(0.005)

    def test_summary_is_saved_and_its_links_open_pages(self) -> None:
        self._write([("text", "## A\n\nGold 532 nm par [p. 1], 777 bhi [p. 9]")])
        stored = self.database.get_deep_summary(self.paper.paper_id).content
        self.assertEqual(stored, "## A\n\nGold 532 nm par [p. 1], 777 bhi")
        shown = self.panel._view.toPlainText()
        self.assertIn("Check these numbers", shown)
        self.assertIn("777", shown)
        opened = []
        self.panel.page_requested.connect(lambda *target: opened.append(target))
        from PyQt6.QtCore import QUrl

        self.panel._view.anchorClicked.emit(QUrl(f"cite:{self.paper.paper_id}/0"))
        self.assertEqual(opened, [(self.paper.paper_id, 0)])

    def test_each_language_has_its_own_summary(self) -> None:
        chosen = []
        self.panel.language_changed.connect(chosen.append)
        self.database.set_deep_summary(self.paper.paper_id, "Purana saar")
        self.panel.set_paper(self.paper)
        self.panel._language_field.setCurrentIndex(self.panel._language_field.findData(ENGLISH))
        self.assertEqual(chosen, [ENGLISH])
        self.assertIn("summary in English", self.panel._view.toPlainText())
        self.assertEqual(self.panel._write_button.text(), "Write Summary")
        self._write([("text", "New one")])
        paper_id = self.paper.paper_id
        self.assertEqual(self.database.get_deep_summary(paper_id, ENGLISH).content, "New one")
        self.assertEqual(self.database.get_deep_summary(paper_id).content, "Purana saar")
        self.panel._language_field.setCurrentIndex(0)
        self.assertIn("Purana saar", self.panel._view.toPlainText())

    def test_failure_keeps_the_old_summary(self) -> None:
        self.database.set_deep_summary(self.paper.paper_id, "Purana")

        def fail():
            yield "text", "half"
            raise AiResponseError("Ollama stopped")

        self._write(fail())
        self.assertEqual(self.database.get_deep_summary(self.paper.paper_id).content, "Purana")
        self.assertIn("Purana", self.panel._view.toPlainText())
        self.assertEqual(self.panel._status_label.text(), "Ollama stopped")


if __name__ == "__main__":
    unittest.main()
