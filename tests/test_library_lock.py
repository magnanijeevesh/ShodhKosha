"""Tests for the check-out lock and automatic backups."""

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shodhkosha import library_lock  # noqa: E402
from shodhkosha.library_lock import (  # noqa: E402
    LOCK_FILE_NAME,
    LibraryLock,
    LockState,
    create_backup,
    list_backups,
    prune_backups,
    restore_backup,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 11, 28, 9, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta) -> None:
        self.now += timedelta(**delta)


class LibraryLockTests(unittest.TestCase):
    def setUp(self) -> None:
        self._directory = tempfile.TemporaryDirectory()
        self.library = Path(self._directory.name)
        self.clock = FakeClock()

    def tearDown(self) -> None:
        self._directory.cleanup()

    def _lock(self, name: str, machine: str = "") -> LibraryLock:
        return LibraryLock(self.library, name, machine_name=machine or f"{name}-PC", clock=self.clock)

    def test_free_library_is_claimed(self) -> None:
        ada = self._lock("Ada")
        attempt = ada.try_claim()
        self.assertIs(attempt.state, LockState.CLAIMED)
        self.assertTrue(ada.confirm_ownership())
        content = json.loads((self.library / LOCK_FILE_NAME).read_text(encoding="utf-8"))
        self.assertEqual(content["owner_name"], "Ada")
        self.assertEqual(content["machine_name"], "Ada-PC")
        self.assertIn("heartbeat_at", content)
        # Claiming again from the same session is harmless.
        self.assertIs(ada.try_claim().state, LockState.CLAIMED)

    def test_second_person_sees_who_is_editing(self) -> None:
        ada, niels = self._lock("Ada"), self._lock("Niels")
        ada.try_claim()
        attempt = niels.try_claim()
        self.assertIs(attempt.state, LockState.HELD_BY_OTHER)
        self.assertEqual(attempt.holder.owner_name, "Ada")
        self.assertEqual(attempt.holder.description, "Ada (on Ada-PC)")
        self.assertFalse(niels.is_owned)

    def test_release_frees_the_lock_only_for_its_owner(self) -> None:
        ada, niels = self._lock("Ada"), self._lock("Niels")
        ada.try_claim()
        niels.release()  # not Niels's lock: nothing happens
        self.assertTrue((self.library / LOCK_FILE_NAME).exists())
        ada.release()
        self.assertFalse((self.library / LOCK_FILE_NAME).exists())
        self.assertIs(niels.try_claim().state, LockState.CLAIMED)

    def test_stale_lock_can_be_taken_over(self) -> None:
        ada, niels = self._lock("Ada"), self._lock("Niels")
        ada.try_claim()
        self.clock.advance(minutes=9)
        self.assertIs(niels.try_claim().state, LockState.HELD_BY_OTHER)
        self.clock.advance(minutes=2)
        attempt = niels.try_claim()
        self.assertIs(attempt.state, LockState.STALE)
        self.assertEqual(attempt.holder.owner_name, "Ada")

        niels.take_over()
        self.assertTrue(niels.confirm_ownership())
        # Ada's computer wakes up: her heartbeat notices the lock is gone.
        self.assertFalse(ada.refresh_heartbeat())
        ada.release()  # must not remove Niels's lock
        self.assertTrue(niels.is_owned)

    def test_heartbeat_keeps_lock_fresh(self) -> None:
        ada, niels = self._lock("Ada"), self._lock("Niels")
        ada.try_claim()
        for _minute in range(30):
            self.clock.advance(minutes=1)
            self.assertTrue(ada.refresh_heartbeat())
        self.assertIs(niels.try_claim().state, LockState.HELD_BY_OTHER)

    def test_unreadable_lock_file_counts_as_unknown_holder(self) -> None:
        (self.library / LOCK_FILE_NAME).write_text("{half synced", encoding="utf-8")
        niels = LibraryLock(self.library, "Niels", machine_name="N")  # real clock
        attempt = niels.try_claim()
        self.assertIs(attempt.state, LockState.HELD_BY_OTHER)
        self.assertEqual(attempt.holder.owner_name, "someone")

        old = (datetime.now() - timedelta(hours=1)).timestamp()
        os.utime(self.library / LOCK_FILE_NAME, (old, old))
        self.assertIs(niels.try_claim().state, LockState.STALE)

    def test_lock_left_by_crashed_process_on_same_computer_is_stale(self) -> None:
        crashed = self._lock("Ada", machine="LAB-PC")
        crashed.try_claim()
        content = json.loads((self.library / LOCK_FILE_NAME).read_text(encoding="utf-8"))
        content["process_id"] = os.getpid() + 100000
        (self.library / LOCK_FILE_NAME).write_text(json.dumps(content), encoding="utf-8")

        restarted = self._lock("Ada", machine="LAB-PC")
        with mock.patch.object(library_lock, "_process_is_running", return_value=False):
            self.assertIs(restarted.try_claim().state, LockState.STALE)
        with mock.patch.object(library_lock, "_process_is_running", return_value=True):
            self.assertIs(restarted.try_claim().state, LockState.HELD_BY_OTHER)

    def test_lost_race_is_detected_by_confirmation(self) -> None:
        ada, niels = self._lock("Ada"), self._lock("Niels")
        ada.try_claim()
        # A sync service delivers Niels's simultaneous claim over Ada's.
        niels.take_over()
        self.assertFalse(ada.confirm_ownership())
        self.assertTrue(niels.confirm_ownership())


def _make_database(path: Path, value: str) -> None:
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE IF NOT EXISTS item (value TEXT)")
    connection.execute("DELETE FROM item")
    connection.execute("INSERT INTO item VALUES (?)", (value,))
    connection.commit()
    connection.close()


def _read_value(path: Path) -> str:
    connection = sqlite3.connect(path)
    try:
        return connection.execute("SELECT value FROM item").fetchone()[0]
    finally:
        connection.close()


class BackupTests(unittest.TestCase):
    def setUp(self) -> None:
        self._directory = tempfile.TemporaryDirectory()
        self.library = Path(self._directory.name)
        self.database_path = self.library / "library.sqlite3"
        self.backups = self.library / "backups"

    def tearDown(self) -> None:
        self._directory.cleanup()

    def test_no_database_means_no_backup(self) -> None:
        self.assertIsNone(create_backup(self.database_path, self.backups))
        self.assertEqual(list_backups(self.backups), [])

    def test_backup_is_named_by_time_and_is_a_working_copy(self) -> None:
        _make_database(self.database_path, "original")
        backup = create_backup(self.database_path, self.backups, now=datetime(2026, 11, 28, 14, 5, 9))
        self.assertEqual(backup.name, "library-20261128-140509.sqlite3")
        self.assertEqual(_read_value(backup), "original")
        second = create_backup(self.database_path, self.backups, now=datetime(2026, 11, 28, 14, 5, 9))
        self.assertEqual(second.name, "library-20261128-140509-2.sqlite3")
        self.assertEqual([b.path for b in list_backups(self.backups)], [second, backup])

    def test_only_the_newest_backups_are_kept(self) -> None:
        _make_database(self.database_path, "v")
        start = datetime(2026, 1, 1, 8, 0, 0)
        made = [
            create_backup(self.database_path, self.backups, keep=3, now=start + timedelta(hours=h))
            for h in range(6)
        ]
        remaining = [backup.path for backup in list_backups(self.backups)]
        self.assertEqual(remaining, list(reversed(made[-3:])))
        (self.backups / "notes.txt").write_text("not a backup", encoding="utf-8")
        self.assertEqual(prune_backups(self.backups, keep=1), remaining[1:])
        self.assertTrue((self.backups / "notes.txt").exists())

    def test_restore_replaces_database_and_keeps_a_safety_copy(self) -> None:
        _make_database(self.database_path, "old")
        backup = create_backup(self.database_path, self.backups, now=datetime(2026, 1, 1, 8, 0, 0))
        _make_database(self.database_path, "new")

        safety_copy = restore_backup(backup, self.database_path, self.backups)
        self.assertEqual(_read_value(self.database_path), "old")
        self.assertEqual(_read_value(safety_copy), "new")
        with self.assertRaises(FileNotFoundError):
            restore_backup(self.backups / "missing.sqlite3", self.database_path, self.backups)


if __name__ == "__main__":
    unittest.main()
