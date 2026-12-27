"""Formatted citations. Expected texts follow each style guide's own patterns."""

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shodhkosha.citation_styles import (  # noqa: E402
    STYLES,
    _initials,
    bibliography_html,
    bibliography_text,
    in_text_citation,
    style_named,
)
from shodhkosha.library_database import LibraryDatabase  # noqa: E402

ARTICLE = {
    "APA (7th edition)": "Gaiduk, A., Ruijgrok, P. V., & Orrit, M. (2010). Detection limits. "
    "Chemical Science, 1(3), 343\u2013350. https://doi.org/10.1039/c0",
    "IEEE": "A. Gaiduk, P. V. Ruijgrok, and M. Orrit, \u201cDetection limits,\u201d Chemical "
    "Science, vol. 1, no. 3, pp. 343\u2013350, 2010, doi: 10.1039/c0.",
    "Nature": "Gaiduk, A., Ruijgrok, P. V. & Orrit, M. Detection limits. Chemical Science 1, "
    "343\u2013350 (2010).",
    "ACS": "Gaiduk, A.; Ruijgrok, P. V.; Orrit, M. Detection limits. Chemical Science 2010, 1 (3), "
    "343\u2013350. https://doi.org/10.1039/c0.",
    "Vancouver": "Gaiduk A, Ruijgrok PV, Orrit M. Detection limits. Chemical Science. "
    "2010;1(3):343-350. doi:10.1039/c0",
    "MLA (9th edition)": "Gaiduk, Alexander, et al. \u201cDetection limits.\u201d Chemical Science, "
    "vol. 1, no. 3, 2010, pp. 343\u2013350, https://doi.org/10.1039/c0.",
    "Chicago (author-date)": "Gaiduk, Alexander, Paul V. Ruijgrok, and Michel Orrit. 2010. "
    "\u201cDetection limits.\u201d Chemical Science 1 (3): 343\u2013350. https://doi.org/10.1039/c0.",
}


class CitationStyleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database = LibraryDatabase(":memory:")
        self.addCleanup(self.database.close)
        self.article = self._add(
            title="Detection limits", authors=["Alexander Gaiduk", "Ruijgrok, Paul V.", "Michel Orrit"],
            publication_year=2010, journal="Chemical Science", volume="1", issue="3",
            pages="343-350", doi="10.1039/c0",
        )

    def _add(self, **details):
        return self.database.add_paper(None, None, **details)

    def test_article_in_every_style(self) -> None:
        self.assertEqual(set(ARTICLE), {style.name for style in STYLES})
        for style in STYLES:
            self.assertEqual(bibliography_text([self.article], style), ARTICLE[style.name])

    def test_html_keeps_italics_and_is_escaped(self) -> None:
        paper = self._add(title="A <b> & c", journal="J & K", volume="2", publication_year=2000)
        text = bibliography_html([paper], style_named("Nature"))
        self.assertIn("A &lt;b&gt; &amp; c. <i>J &amp; K</i> <b>2</b> (2000).", text)

    def test_books_and_organisations(self) -> None:
        book = self._add(
            title="Gold", authors=["{The Gold Group}", "Jean-Pierre Serre"], publication_year=1999,
            publisher="Springer", entry_type="book",
        )
        self.assertEqual(
            bibliography_text([book], style_named("APA (7th edition)")),
            "The Gold Group, & Serre, J.-P. (1999). Gold. Springer.",
        )
        self.assertEqual(
            bibliography_text([book], style_named("IEEE")),
            "The Gold Group and J.-P. Serre, Gold. Springer, 1999.",
        )

    def test_lists_are_numbered_or_sorted(self) -> None:
        other = self._add(title="Zinc", authors=["Ada Aab"], publication_year=2001, journal="J")
        papers = [self.article, other]
        self.assertTrue(bibliography_text(papers, style_named("IEEE")).startswith("[1] A. Gaiduk"))
        self.assertTrue(bibliography_text(papers, style_named("APA")).startswith("Aab, A."))
        self.assertEqual(
            in_text_citation(papers, style_named("APA")), "(Aab, 2001; Gaiduk et al., 2010)"
        )
        self.assertEqual(in_text_citation(papers, style_named("IEEE")), "")

    def test_missing_details_leave_no_stray_marks(self) -> None:
        paper = self._add(title="Only a title")
        for style in STYLES:
            text = bibliography_text([paper], style)
            for mark in ("..", " .", ",,", "( ", "()", "None"):
                self.assertNotIn(mark, text, style.name)

    def test_initials(self) -> None:
        self.assertEqual(_initials("Paul V."), "P. V.")
        self.assertEqual(_initials("J.-P."), "J.-P.")
        self.assertEqual(_initials("SI"), "S. I.")
        self.assertEqual(_initials("\u00c9mile"), "\u00c9.")

    def test_window_copies_text_and_html(self) -> None:
        from PyQt6.QtWidgets import QApplication

        application = QApplication.instance() or QApplication([])
        from shodhkosha.citation_dialog import CitationDialog

        dialog = CitationDialog([self.article], "Nature")
        chosen = []
        dialog.style_chosen.connect(chosen.append)
        dialog.copy_references()
        data = application.clipboard().mimeData()
        self.assertEqual(data.text(), ARTICLE["Nature"])
        self.assertIn("<b>1</b>", data.html())
        dialog._style_box.setCurrentText("IEEE")
        self.assertEqual(chosen, ["IEEE"])
        self.assertFalse(dialog._in_text_button.isEnabled())


if __name__ == "__main__":
    unittest.main()
