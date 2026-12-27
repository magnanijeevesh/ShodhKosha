"""Identifiers, online search and its window. No network: replies are canned."""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from shodhkosha import online_lookup  # noqa: E402
from shodhkosha.doi_lookup import BibliographicRecord, DoiLookupError  # noqa: E402
from shodhkosha.online_lookup import (  # noqa: E402
    download_pdf,
    find_arxiv_number,
    identify,
    look_up_identifier,
    search_online,
)

ARXIV = b"""<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
<entry><id>http://arxiv.org/abs/1706.03762v7</id><title>Attention Is
 All You Need</title><published>2017-06-12T00:00:00Z</published>
<summary>The 100% attention_model.</summary><author><name>Ashish Vaswani</name></author>
<arxiv:primary_category term="cs.CL"/></entry></feed>"""

PUBMED = b"""<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>12</PMID><Article>
<Journal><JournalIssue><Volume>5</Volume><Issue>2</Issue><PubDate><Year>2021</Year></PubDate>
</JournalIssue><Title>Bone Journal</Title></Journal><ArticleTitle>About <i>E. coli</i> cells.</ArticleTitle>
<Pagination><MedlinePgn>1-9</MedlinePgn></Pagination><Abstract><AbstractText>A.</AbstractText>
</Abstract><AuthorList><Author><LastName>Morita</LastName><ForeName>Kaoru</ForeName></Author>
<Author><CollectiveName>The Study Group</CollectiveName></Author></AuthorList></Article>
</MedlineCitation><PubmedData><ArticleIdList><ArticleId IdType="doi">10.1/x</ArticleId>
</ArticleIdList></PubmedData></PubmedArticle></PubmedArticleSet>"""


class LookupTests(unittest.TestCase):
    def test_identify(self) -> None:
        for text, expected in {
            "10.1021/acsnano.2c09212": ("doi", "10.1021/acsnano.2c09212"),
            "https://doi.org/10.1021/a": ("doi", "https://doi.org/10.1021/a"),
            "arXiv:1706.03762v5": ("arxiv", "1706.03762v5"),
            "https://arxiv.org/pdf/1706.03762.pdf": ("arxiv", "1706.03762"),
            "10.48550/arXiv.1706.03762": ("arxiv", "1706.03762"),
            "hep-th/9901001": ("arxiv", "hep-th/9901001"),
            "PMID: 33139868": ("pubmed", "33139868"),
            "978-0-13-110362-7": ("isbn", "9780131103627"),
            "ISBN 0-13-110362-8": ("isbn", "0131103628"),
            "978-0-13-110362-8": None,  # wrong check digit
            "33139868": None,
            "gold nanoparticles 2020": None,
        }.items():
            self.assertEqual(identify(text), expected, text)
        self.assertEqual(find_arxiv_number("arXiv:1412.6980v9 [cs.LG] 30 Jan 2017"), "1412.6980v9")

    def test_arxiv_and_pubmed_records(self) -> None:
        with mock.patch.object(online_lookup, "fetch", return_value=ARXIV):
            record = look_up_identifier("arXiv:1706.03762")
        self.assertEqual(record.title, "Attention Is All You Need")
        self.assertEqual(record.doi, "10.48550/arXiv.1706.03762")
        self.assertEqual(record.extra_fields["eprint"], "1706.03762")
        self.assertEqual(record.extra_fields["abstract"], r"The 100\% attention\_model.")
        with mock.patch.object(online_lookup, "fetch", return_value=PUBMED):
            record = look_up_identifier("PMID:12")
        self.assertEqual(record.title, "About E. coli cells")
        self.assertEqual(record.authors, ["Kaoru Morita", "{The Study Group}"])
        self.assertEqual((record.volume, record.pages, record.doi), ("5", "1-9", "10.1/x"))

    def test_published_arxiv_paper_gets_the_journal_details(self) -> None:
        reply = ARXIV.replace(b"<arxiv:primary", b"<arxiv:doi>10.1/pub</arxiv:doi><arxiv:primary")
        published = BibliographicRecord("10.1/pub", "Attention", journal="J", entry_type="article")
        with mock.patch.object(online_lookup, "fetch", return_value=reply), mock.patch.object(
            online_lookup, "look_up_doi", return_value=published
        ):
            record = look_up_identifier("1706.03762")
        self.assertEqual((record.journal, record.entry_type), ("J", "article"))
        self.assertEqual(record.extra_fields["eprint"], "1706.03762")

    def test_search_survives_a_service_that_is_down_and_drops_repeats(self) -> None:
        crossref = {"message": {"items": [
            {"DOI": "10.1/x", "title": ["About E. coli cells"], "type": "journal-article"},
            {"DOI": "10.1/x.s1", "title": ["Supplement"], "type": "component"},
        ]}}

        def fetch(url, service, *_args):
            if service == "arXiv":
                raise DoiLookupError("Could not reach arXiv.")
            if "esearch" in url:
                return json.dumps({"esearchresult": {"idlist": ["12"]}}).encode()
            return PUBMED if service == "PubMed" else json.dumps(crossref).encode()

        with mock.patch.object(online_lookup, "fetch", side_effect=fetch):
            records, problems = search_online("coli", ["Crossref", "arXiv", "PubMed"])
        self.assertEqual([record.source for record in records], ["Crossref"])
        self.assertEqual(problems, ["Could not reach arXiv."])

    def test_pdfs_come_only_from_arxiv_and_are_pdfs(self) -> None:
        with mock.patch.object(online_lookup, "fetch", return_value=b"<html>") as fetch:
            with self.assertRaises(DoiLookupError):
                download_pdf(BibliographicRecord("d", pdf_url="https://evil.example/a.pdf"))
            fetch.assert_not_called()
            with self.assertRaises(DoiLookupError):
                download_pdf(BibliographicRecord("d", pdf_url="https://arxiv.org/pdf/1"))


class SearchWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.application = QApplication.instance() or QApplication([])

    def test_result_is_added_with_its_pdf(self) -> None:
        from PyQt6.QtCore import QSettings

        from shodhkosha.library_database import LibraryDatabase
        from shodhkosha.library_storage import LibraryStorage
        from shodhkosha.main_window import MainWindow

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(
            QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(directory / "settings")
        )
        storage = LibraryStorage(directory / "library")
        database = LibraryDatabase(storage.database_path)
        self.addCleanup(database.close)
        database.set_setting("automatic_markdown", "0")
        window = MainWindow(database, storage)
        window._ai_queue.enqueue = lambda _ids: None
        self.addCleanup(window.close)
        document = pymupdf.open()
        document.new_page().insert_text((72, 72), "attention")
        pdf = document.tobytes()
        document.close()
        record = BibliographicRecord(
            "10.48550/arXiv.1706.03762", "Attention Is All You Need", ["Ashish Vaswani"], 2017,
            entry_type="misc", extra_fields={"eprint": "1706.03762"}, source="arXiv",
            pdf_url="https://arxiv.org/pdf/1706.03762",
        )
        window._find_online()
        dialog = window._online_dialog

        def wait() -> None:
            deadline = time.time() + 5
            while dialog.is_busy and time.time() < deadline:
                self.application.processEvents()
                time.sleep(0.005)

        with mock.patch(
            "shodhkosha.online_search_dialog.search_online", return_value=([record], [])
        ), mock.patch("shodhkosha.online_search_dialog.download_pdf", return_value=pdf):
            dialog._query_field.setText("attention")
            dialog.search()
            wait()
            self.assertEqual(dialog._table.item(0, 4).text(), "arXiv \u00b7 PDF")
            dialog.add_selected(True)
            wait()
        [paper] = database.search_papers()
        self.assertTrue(paper.has_pdf and paper.metadata_verified)
        self.assertEqual(paper.citation_key, "vaswani2017attention")
        self.assertEqual(paper.extra_fields, {"eprint": "1706.03762"})
        self.assertIn("in library", dialog._table.item(0, 4).text())
        self.assertIn("1 added", dialog._status.text())
        # Saving the details form keeps the fields it does not show.
        window._inspector.save_details()
        self.assertEqual(database.get_paper(paper.paper_id).extra_fields, {"eprint": "1706.03762"})


if __name__ == "__main__":
    unittest.main()
