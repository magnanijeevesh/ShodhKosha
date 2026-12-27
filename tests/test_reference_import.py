"""Reading .bib and .ris files, importing them, and finding duplicates. No network."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf  # noqa: E402

from shodhkosha.bibliography_import import (  # noqa: E402
    latex_to_text,
    parse_bibtex,
    parse_ris,
    read_bibliography,
    split_names,
)
from shodhkosha.bibtex_formatter import (  # noqa: E402
    export_bibtex,
    format_bibtex_entry,
    parse_author_name,
)
from shodhkosha.library_check import (  # noqa: E402
    check_references,
    find_duplicate_groups,
    pair_key,
)
from shodhkosha.library_database import (  # noqa: E402
    AnnotationDraft,
    LibraryDatabase,
    PaperFilter,
)
from shodhkosha.library_storage import LibraryStorage  # noqa: E402
from shodhkosha.reference_import import import_references  # noqa: E402

BIB = r"""
Text between entries, me@example.org, is ignored.
@string{prl = "Phys. Rev. Lett."}
@Article{muller:2020,
  author = "M{\"u}ller, J{\'e}r{\^o}me and {The Gold Collaboration} and Erd\H{o}s, Paul",
  title  = {{Gold \& $\beta_2$ {\O}rsted effects in small particles}},
  journal = prl # " B", year = 2020, month = feb, pages = {1--9},
  doi = {https://doi.org/10.1103/ABC.1}, abstract = {A 5{\%} change of zirconia},
  ranking = {rank4}, readstatus = {read}, file = {:gold.pdf:PDF}, owner = {me}
}
@comment{jabref-meta: databaseType:bibtex;}
@article{broken, title = {never closed
@inproceedings(conf19, title={A Conference Paper of Some Length}, booktitle={Proc. {IEEE} X},
  author={Ada Lovelace}, year={2019}, editor={B. Editor}, series={LNCS})
"""

RIS = """TY  - JOUR
AU  - Lovelace, Ada
AU  - Babbage, Charles
TI  - Notes on the Analytical Engine
  and its uses
JO  - Taylor's Memoirs
VL  - 3
IS  - 2
SP  - 666
EP  - 731
PY  - 1843/09//
DO  - 10.1000/engine
KW  - engines
KW  - numbers_theory
ER  - 
"""


class ReadingTests(unittest.TestCase):
    def test_bibtex(self) -> None:
        parsed = parse_bibtex(BIB)
        self.assertEqual([r.citation_key for r in parsed.references], ["muller:2020", "conf19"])
        self.assertEqual(len(parsed.problems), 1)
        self.assertIn("closing brace", parsed.problems[0])
        gold, conference = parsed.references
        self.assertEqual(
            gold.authors, ["M\u00fcller, J\u00e9r\u00f4me", "{The Gold Collaboration}", "Erd\u0151s, Paul"]
        )
        self.assertEqual(gold.title, "Gold & \u03b2\u2082 \u00d8rsted effects in small particles")
        self.assertEqual(gold.journal, "Phys. Rev. Lett. B")
        self.assertEqual(gold.doi, "10.1103/ABC.1")
        self.assertEqual((gold.rating, gold.reading_status), (4, "read"))
        self.assertEqual(gold.extra_fields["month"], "February")
        self.assertNotIn("owner", gold.extra_fields)
        self.assertEqual(conference.journal, "Proc. IEEE X")
        self.assertEqual(conference.extra_fields, {"editor": "B. Editor", "series": "LNCS"})

    def test_names_and_latex(self) -> None:
        self.assertEqual(split_names("A B and {C and D} and others"), ["A B", "{C and D}"])
        self.assertEqual(latex_to_text(r"\c{C}elik~\& \v{S}\'{\i}p \aa{}b"), "\u00c7elik & \u0160\u00edp \u00e5b")
        self.assertEqual(latex_to_text(r"100\% \_x \{y\}"), "100% _x {y}")

    def test_ris(self) -> None:
        [reference] = parse_ris(RIS).references
        self.assertEqual(reference.title, "Notes on the Analytical Engine and its uses")
        self.assertEqual(reference.pages, "666\u2013731")
        self.assertEqual(reference.publication_year, 1843)
        self.assertEqual(reference.extra_fields["keywords"], r"engines, numbers\_theory")

    def test_junk_does_not_crash(self) -> None:
        for text in ("", "@", "@article", "@article{", "@article{a", "@article{a,b", "@a{b,c=}",
                     "@article{x, title=\"unclosed", "@string{a}", "@comment{", "}{@@{"):
            parse_bibtex(text)
        self.assertEqual(parse_ris("not a ris file").references, [])


class ImportTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.storage = LibraryStorage(self.directory / "library")
        self.database = LibraryDatabase(self.storage.database_path)
        self.addCleanup(self.database.close)
        document = pymupdf.open()
        document.new_page().insert_text((72, 72), "gold")
        document.save(self.directory / "gold.pdf")
        document.close()
        (self.directory / "refs.bib").write_text(BIB, encoding="utf-8")

    def _import(self, name="refs.bib"):
        parsed = read_bibliography(self.directory / name)
        return import_references(self.database, self.storage, parsed.references)

    def test_import_twice_adds_nothing_the_second_time(self) -> None:
        first = self._import()
        self.assertEqual((len(first.added_ids), len(first.attached_ids)), (2, 1))
        gold = self.database.get_paper(first.added_ids[0])
        self.assertEqual((gold.citation_key, gold.rating), ("muller:2020", 4))
        self.assertTrue(Path(gold.file_path).is_file())
        self.assertTrue((self.directory / "gold.pdf").is_file())  # copied, not moved
        self.assertEqual(
            len(self.database.search_papers(PaperFilter(search_text="zirconia"))), 1
        )
        second = self._import()
        self.assertEqual((second.added_ids, second.completed_ids), ([], []))
        self.assertEqual(len(second.unchanged_ids), 2)

    def test_existing_details_are_only_completed(self) -> None:
        paper = self.database.add_paper(
            None, None, title="My own title", doi="10.1103/abc.1", journal="PRL"
        )
        self.database.set_citation_key(paper.paper_id, "mine")
        report = self._import()
        self.assertEqual(report.completed_ids, [paper.paper_id])
        updated = self.database.get_paper(paper.paper_id)
        self.assertEqual((updated.title, updated.journal, updated.citation_key),
                         ("My own title", "PRL", "mine"))
        self.assertEqual(updated.publication_year, 2020)

    def test_taken_key_is_changed_and_reported(self) -> None:
        other = self.database.add_paper(None, None, title="Unrelated")
        self.database.set_citation_key(other.paper_id, "CONF19")
        report = self._import()
        self.assertEqual(report.changed_keys, [("conf19", "lovelace2019conference")])

    def test_exported_file_reads_back_the_same(self) -> None:
        self._import()
        papers = self.database.search_papers()
        exported = export_bibtex(papers)
        self.assertIn("booktitle", exported)
        self.assertIn("{The Gold Collaboration}", exported)
        again = parse_bibtex(exported)
        self.assertEqual(again.problems, [])
        for paper, reference in zip(papers, again.references):
            self.assertEqual(reference.citation_key, paper.citation_key)
            self.assertEqual(reference.entry_type, paper.entry_type)
            self.assertEqual(reference.title, paper.title)
            self.assertEqual(
                [parse_author_name(name) for name in reference.authors],
                [parse_author_name(name) for name in paper.authors],
            )
            self.assertEqual(reference.extra_fields, dict(paper.extra_fields))

    def test_unbalanced_extra_field_cannot_break_the_file(self) -> None:
        paper = self.database.add_paper(None, None, title="T", extra_fields={"note": "a } b"})
        self.assertNotIn("note", format_bibtex_entry(paper))


class DuplicateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database = LibraryDatabase(":memory:")
        self.addCleanup(self.database.close)

    def _add(self, title, file_name=None, **details):
        return self.database.add_paper(file_name, file_name, title=title, **details)

    def _groups(self, ignored=()):
        groups = find_duplicate_groups(self.database.search_papers(), ignored)
        return [sorted(paper.title for paper in group) for group in groups]

    def test_groups(self) -> None:
        ada = {"authors": ["Ada Lovelace"], "publication_year": 2020}
        self._add("Photothermal imaging of gold nanoparticles", **ada)
        self._add("Photo-thermal Imaging of Gold Nanoparticle", authors=["Lovelace, Ada"])
        self._add("A long title about something, part I", **ada)
        self._add("A long title about something, part II", **ada)
        self._add("Editorial")
        self._add("Editorial")
        self.assertEqual(len(self._groups()), 1)
        ids = [p.paper_id for g in find_duplicate_groups(self.database.search_papers()) for p in g]
        self.assertEqual(self._groups({pair_key(*ids)}), [])

    def test_merge_keeps_everything_worth_keeping(self) -> None:
        kept = self._add("Gold", "a.pdf", tag_names=["x"])
        other = self._add("Gold!", "b.pdf", tag_names=["y"], extra_fields={"note": "n"})
        self.database.replace_annotations(kept.paper_id, [AnnotationDraft(0, "note", note_text="hi")])
        self.database.set_citation_key(kept.paper_id, "old")
        self.database.set_citation_key(other.paper_id, "used")
        self.database.set_deep_summary(other.paper_id, "saar")
        self.database.set_rating([other.paper_id], 5)
        collection = self.database.create_collection("Thesis")
        self.database.add_papers_to_collection(collection.collection_id, [other.paper_id])
        merged = self.database.merge_papers(
            kept.paper_id, [other.paper_id], title="Gold!", citation_key="used"
        )
        self.assertEqual(self.database.count_papers(), 1)
        self.assertEqual((merged.title, merged.tags, merged.rating), ("Gold!", ["x", "y"], 5))
        self.assertEqual(merged.citation_key, "used")
        self.assertEqual(merged.extra_fields, {"note": "n", "ids": "old"})
        self.assertEqual(self.database.get_deep_summary(kept.paper_id).content, "saar")
        self.assertEqual(self.database.list_annotations(kept.paper_id)[0].note_text, "hi")
        self.assertEqual(len(self.database.list_collection_papers(collection.collection_id)), 1)

    def test_checks(self) -> None:
        self._add("Fine Paper", authors=["Ada Lovelace"], publication_year=2020, journal="J")
        self._add("SHOUTING TITLE IN CAPITALS", authors=["Bohr1 and Someone"], journal="J",
                  doi="doi 5", pages="90-10")
        messages = [problem.message for problem in check_references(self.database.search_papers())]
        self.assertEqual(len(messages), 5, messages)


if __name__ == "__main__":
    unittest.main()
