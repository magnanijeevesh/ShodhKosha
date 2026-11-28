"""Tests for collections and exporting a collection as a .bib file."""

import re
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shodhkosha import library_database  # noqa: E402
from shodhkosha.bibtex_formatter import bibtex_key, export_bibtex  # noqa: E402
from shodhkosha.library_database import (  # noqa: E402
    DuplicateNameError,
    InvalidCollectionMoveError,
    LibraryDatabase,
    PaperFilter,
    RecordNotFoundError,
)


class CollectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database = LibraryDatabase(":memory:")
        self.papers = [
            self.database.add_paper(
                f"papers/p{index}.pdf",
                f"hash{index}",
                title=f"Thermal boundary conductance study number {index}",
                authors=[f"Author{index} Family{index}"],
                publication_year=2000 + index,
                journal="Physical Review B",
            )
            for index in range(12)
        ]

    def tearDown(self) -> None:
        self.database.close()

    def _names(self) -> list[str]:
        return [collection.name for collection in self.database.list_collections()]

    def test_collections_nest_and_list_parents_first(self) -> None:
        thesis = self.database.create_collection("Thesis")
        chapter_3 = self.database.create_collection("Ch. 3", thesis.collection_id)
        chapter_1 = self.database.create_collection("Ch. 1", thesis.collection_id)
        self.database.create_collection("Appendix", chapter_3.collection_id)
        self.database.create_collection("Grant proposal")

        self.assertEqual(self._names(), ["Grant proposal", "Thesis", "Ch. 1", "Ch. 3", "Appendix"])
        self.assertEqual(chapter_1.parent_id, thesis.collection_id)
        self.assertEqual(
            len(self.database.collection_descendant_ids(thesis.collection_id)), 3
        )

    def test_names_are_unique_among_siblings_only(self) -> None:
        thesis = self.database.create_collection("Thesis")
        paper = self.database.create_collection("Paper draft")
        self.database.create_collection("Figures", thesis.collection_id)
        self.database.create_collection("Figures", paper.collection_id)  # allowed
        with self.assertRaises(DuplicateNameError):
            self.database.create_collection("figures", thesis.collection_id)
        with self.assertRaises(DuplicateNameError):
            self.database.create_collection("THESIS")
        with self.assertRaises(DuplicateNameError):
            self.database.rename_collection(paper.collection_id, "thesis")
        with self.assertRaises(ValueError):
            self.database.create_collection("   ")
        with self.assertRaises(RecordNotFoundError):
            self.database.create_collection("Orphan", parent_id=999)

    def test_rename_and_move(self) -> None:
        thesis = self.database.create_collection("Thesis")
        chapter = self.database.create_collection("Chapter", thesis.collection_id)
        section = self.database.create_collection("Section", chapter.collection_id)
        self.database.rename_collection(chapter.collection_id, "Ch. 3")
        self.assertEqual(self.database.get_collection(chapter.collection_id).name, "Ch. 3")

        self.database.move_collection(section.collection_id, None)
        self.assertIsNone(self.database.get_collection(section.collection_id).parent_id)
        self.database.move_collection(section.collection_id, thesis.collection_id)
        self.assertEqual(
            self.database.get_collection(section.collection_id).parent_id, thesis.collection_id
        )

    def test_a_collection_cannot_move_inside_itself(self) -> None:
        thesis = self.database.create_collection("Thesis")
        chapter = self.database.create_collection("Chapter", thesis.collection_id)
        section = self.database.create_collection("Section", chapter.collection_id)
        for target in (thesis, section):
            with self.assertRaises(InvalidCollectionMoveError):
                self.database.move_collection(thesis.collection_id, target.collection_id)
        other = self.database.create_collection("Chapter")
        with self.assertRaises(DuplicateNameError):
            self.database.move_collection(other.collection_id, thesis.collection_id)

    def test_delete_removes_subcollections_but_keeps_papers(self) -> None:
        thesis = self.database.create_collection("Thesis")
        chapter = self.database.create_collection("Chapter", thesis.collection_id)
        self.database.add_papers_to_collection(chapter.collection_id, [self.papers[0].paper_id])
        self.database.delete_collection(thesis.collection_id)
        self.assertEqual(self._names(), [])
        self.assertEqual(self.database.count_papers(), 12)
        self.assertEqual(self.database.list_paper_collection_ids(self.papers[0].paper_id), [])

    def test_paper_can_be_in_many_collections(self) -> None:
        thesis = self.database.create_collection("Thesis")
        review = self.database.create_collection("Review article")
        paper_id = self.papers[3].paper_id
        self.assertEqual(self.database.add_papers_to_collection(thesis.collection_id, [paper_id]), 1)
        self.assertEqual(self.database.add_papers_to_collection(review.collection_id, [paper_id]), 1)
        # Adding again, or adding a paper that does not exist, changes nothing.
        self.assertEqual(
            self.database.add_papers_to_collection(thesis.collection_id, [paper_id, 9999]), 0
        )
        self.assertEqual(
            self.database.list_paper_collection_ids(paper_id),
            sorted([thesis.collection_id, review.collection_id]),
        )
        self.assertEqual(self.database.get_collection(thesis.collection_id).paper_count, 1)

        self.assertEqual(
            self.database.remove_papers_from_collection(thesis.collection_id, [paper_id]), 1
        )
        self.assertEqual(self.database.list_paper_collection_ids(paper_id), [review.collection_id])
        self.assertEqual(self.database.count_papers(), 12)

    def test_deleting_a_paper_removes_it_from_collections(self) -> None:
        thesis = self.database.create_collection("Thesis")
        self.database.add_papers_to_collection(thesis.collection_id, [self.papers[0].paper_id])
        self.database.delete_paper(self.papers[0].paper_id)
        self.assertEqual(self.database.list_collection_papers(thesis.collection_id), [])

    def test_filter_lists_only_direct_members_and_combines_with_search(self) -> None:
        thesis = self.database.create_collection("Thesis")
        chapter = self.database.create_collection("Ch. 3", thesis.collection_id)
        self.database.add_papers_to_collection(thesis.collection_id, [self.papers[0].paper_id])
        self.database.add_papers_to_collection(
            chapter.collection_id, [self.papers[1].paper_id, self.papers[2].paper_id]
        )
        in_thesis = self.database.search_papers(PaperFilter(collection_id=thesis.collection_id))
        self.assertEqual([p.paper_id for p in in_thesis], [self.papers[0].paper_id])
        searched = self.database.search_papers(
            PaperFilter(search_text="2002", collection_id=chapter.collection_id)
        )
        self.assertEqual([p.paper_id for p in searched], [self.papers[2].paper_id])

    def test_export_contains_exactly_the_collections_references(self) -> None:
        chapter = self.database.create_collection("Thesis Ch. 3")
        chosen = self.papers[:10]
        self.database.add_papers_to_collection(
            chapter.collection_id, [paper.paper_id for paper in chosen]
        )
        bib_text = export_bibtex(self.database.list_collection_papers(chapter.collection_id))

        exported_keys = re.findall(r"^@\w+\{([^,]+),", bib_text, flags=re.MULTILINE)
        self.assertEqual(sorted(exported_keys), sorted(bibtex_key(paper) for paper in chosen))
        for left_out in self.papers[10:]:
            self.assertNotIn(left_out.title, bib_text)
        self.assertEqual(bib_text.count("{"), bib_text.count("}"))  # well-formed for LaTeX

    def test_version_two_library_gains_collections(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "library.sqlite3"
            connection = sqlite3.connect(database_path)
            connection.executescript(
                library_database._SCHEMA_SQL
                + library_database._SCHEMA_V2_SQL
                + "PRAGMA user_version = 2;"
            )
            connection.close()
            with LibraryDatabase(database_path) as upgraded:
                collection = upgraded.create_collection("Thesis")
                self.assertEqual(upgraded.get_collection(collection.collection_id).name, "Thesis")


if __name__ == "__main__":
    unittest.main()
