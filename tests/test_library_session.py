"""Two people opening one shared library folder, one editing at a time."""

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shodhkosha.library_database import (  # noqa: E402
    LibraryDatabase,
    LibraryDatabaseError,
    ReadOnlyLibraryError,
)
from shodhkosha.library_lock import LOCK_FILE_NAME, LibraryLock, list_backups  # noqa: E402
from shodhkosha.library_session import open_library_session  # noqa: E402


def _open(library: Path, name: str, **options):
    options.setdefault("confirmation_delay_seconds", 0)
    return open_library_session(library, name, **options)


class LibrarySessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._directory = tempfile.TemporaryDirectory()
        self.library = Path(self._directory.name) / "Shared Library"

    def tearDown(self) -> None:
        self._directory.cleanup()

    def test_first_opener_edits_second_reads(self) -> None:
        ada = _open(self.library, "Ada")
        self.assertFalse(ada.is_read_only)
        ada.database.add_paper(self.library / "papers" / "a.pdf", "hash-a", title="Shared paper")

        niels = _open(self.library, "Niels")
        try:
            self.assertTrue(niels.is_read_only)
            self.assertEqual(niels.lock_holder.owner_name, "Ada")
            self.assertEqual([p.title for p in niels.database.search_papers()], ["Shared paper"])
            with self.assertRaises(ReadOnlyLibraryError):
                niels.database.create_collection("Thesis")
            # Niels reads a snapshot, never the shared file itself.
            self.assertNotEqual(
                Path(niels.database.database_path).parent, self.library
            )
            # PDF locations still point into the shared library folder.
            self.assertEqual(
                Path(niels.database.search_papers()[0].file_path),
                self.library / "papers" / "a.pdf",
            )
        finally:
            snapshot_directory = niels.snapshot_directory
            niels.close()
        self.assertFalse(snapshot_directory.exists())
        self.assertTrue((self.library / LOCK_FILE_NAME).exists())  # Niels did not free Ada's lock

        ada.close()
        self.assertFalse((self.library / LOCK_FILE_NAME).exists())
        niels_again = _open(self.library, "Niels")
        self.assertFalse(niels_again.is_read_only)
        niels_again.close()

    def test_each_editing_session_makes_a_backup(self) -> None:
        _open(self.library, "Ada").close()  # creates the database; nothing to back up yet
        self.assertEqual(list_backups(self.library / "backups"), [])
        session = _open(self.library, "Ada")
        self.assertIsNotNone(session.backup_path)
        self.assertTrue(session.backup_path.exists())
        reader = _open(self.library, "Niels")
        self.assertIsNone(reader.backup_path)
        reader.close()
        session.close()
        self.assertEqual(len(list_backups(self.library / "backups")), 1)

    def test_stale_lock_is_taken_over_only_when_confirmed(self) -> None:
        self.library.mkdir(parents=True)
        LibraryDatabase(self.library / "library.sqlite3").close()
        # Ada's computer crashed long ago, leaving her lock behind.
        (self.library / LOCK_FILE_NAME).write_text(
            json.dumps({
                "owner_name": "Ada", "machine_name": "Ada-PC", "session_id": "old",
                "process_id": None, "claimed_at": "2000-01-01T00:00:00+00:00",
                "heartbeat_at": "2000-01-01T00:05:00+00:00",
            }),
            encoding="utf-8",
        )

        asked = []
        declined = _open(self.library, "Niels", confirm_take_over=lambda holder: asked.append(holder) or False)
        self.assertTrue(declined.is_read_only)
        self.assertEqual(asked[0].owner_name, "Ada")
        declined.close()

        accepted = _open(self.library, "Niels", confirm_take_over=lambda holder: True)
        self.assertFalse(accepted.is_read_only)
        accepted.close()

    def test_losing_the_claim_race_opens_read_only(self) -> None:
        LibraryDatabase(Path(self._make_library()) / "library.sqlite3").close()

        def rival_claims_during_wait(_seconds: float) -> None:
            LibraryLock(self.library, "Niels", machine_name="N-PC").take_over()

        session = _open(
            self.library, "Ada", confirmation_delay_seconds=2.5, sleep=rival_claims_during_wait
        )
        self.assertTrue(session.is_read_only)
        self.assertEqual(session.lock_holder.owner_name, "Niels")
        session.close()
        self.assertTrue((self.library / LOCK_FILE_NAME).exists())  # Niels's lock stays

    def test_reader_of_a_library_not_created_yet_gets_a_clear_error(self) -> None:
        self._make_library()
        LibraryLock(self.library, "Ada", machine_name="A").try_claim()
        with self.assertRaises(LibraryDatabaseError):
            _open(self.library, "Niels")

    def test_restore_on_close_puts_back_the_backup(self) -> None:
        session = _open(self.library, "Ada")
        session.database.create_collection("Before")
        session.close()
        session = _open(self.library, "Ada")
        backup = session.backup_path
        session.database.create_collection("After")
        session.close(restore_from=backup)

        reopened = _open(self.library, "Ada")
        self.assertEqual([c.name for c in reopened.database.list_collections()], ["Before"])
        reopened.close()

    def test_shared_database_uses_rollback_journal(self) -> None:
        session = _open(self.library, "Ada")
        session.database.create_collection("Thesis")
        session.close()
        connection = sqlite3.connect(self.library / "library.sqlite3")
        try:
            self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "delete")
        finally:
            connection.close()
        self.assertFalse((self.library / "library.sqlite3-wal").exists())

    def _make_library(self) -> Path:
        self.library.mkdir(parents=True, exist_ok=True)
        return self.library


if __name__ == "__main__":
    unittest.main()
