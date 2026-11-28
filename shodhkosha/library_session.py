"""Opening a library: claim the lock, back up, and open the database.

Whoever holds the lock opens the library database itself, read-write, after
saving a backup. Everyone else reads a private snapshot of it in a temporary
folder, so a read-only viewer never keeps the shared file open (an open file
can stop OneDrive or Dropbox from bringing in the editor's newest changes).
"Reopen Library" takes a fresh snapshot, or claims the lock if it is free.

No Qt here: questions for the user are passed in as callbacks.
"""

from __future__ import annotations

import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Union

from shodhkosha.library_database import LibraryDatabase, LibraryDatabaseError
from shodhkosha.library_lock import (
    BACKUP_DIRECTORY_NAME,
    OWNERSHIP_CONFIRMATION_DELAY_SECONDS,
    LibraryLock,
    LockInfo,
    LockState,
    copy_database,
    create_backup,
    restore_backup,
)
from shodhkosha.library_storage import LibraryStorage


@dataclass
class LibrarySession:
    """An open library, read-write (holding the lock) or read-only."""

    library_directory: Path
    storage: LibraryStorage
    database: LibraryDatabase
    lock: LibraryLock
    lock_holder: Optional[LockInfo] = None  # who is editing, when read-only
    snapshot_directory: Optional[Path] = None
    backup_path: Optional[Path] = None  # the backup made when this session opened
    _is_closed: bool = field(default=False, repr=False)

    @property
    def is_read_only(self) -> bool:
        return self.database.read_only

    @property
    def backup_directory(self) -> Path:
        return self.library_directory / BACKUP_DIRECTORY_NAME

    def database_modified_time(self) -> Optional[float]:
        """Modification time of the shared database file, to notice new changes."""
        try:
            return self.storage.database_path.stat().st_mtime
        except OSError:
            return None

    def close(self, restore_from: Optional[Union[str, Path]] = None) -> None:
        """Close the database and release the lock.

        With ``restore_from``, the library database is replaced by that backup
        while the lock is still held (only possible when editing).
        """
        if self._is_closed:
            return
        self._is_closed = True
        was_editing = not self.database.read_only and self.lock.is_owned
        self.database.close()
        try:
            if restore_from is not None and was_editing:
                restore_backup(restore_from, self.storage.database_path, self.backup_directory)
        finally:
            if was_editing or self.lock.is_owned:
                self.lock.release()
            if self.snapshot_directory is not None:
                shutil.rmtree(self.snapshot_directory, ignore_errors=True)


def _open_read_only(
    library_directory: Path,
    storage: LibraryStorage,
    lock: LibraryLock,
    lock_holder: Optional[LockInfo],
) -> LibrarySession:
    database_path = storage.database_path
    if not database_path.is_file():
        raise LibraryDatabaseError(
            "This library has not been created yet. Open it again once the person "
            "editing it has finished and their changes have synced."
        )
    snapshot_directory = Path(tempfile.mkdtemp(prefix="shodhkosha-snapshot-"))
    try:
        snapshot_path = snapshot_directory / database_path.name
        copy_database(database_path, snapshot_path)
        database = LibraryDatabase(
            snapshot_path, read_only=True, library_directory=library_directory
        )
    except BaseException:
        shutil.rmtree(snapshot_directory, ignore_errors=True)
        raise
    return LibrarySession(
        library_directory, storage, database, lock, lock_holder, snapshot_directory
    )


def open_library_session(
    library_directory: Union[str, Path],
    display_name: str,
    *,
    confirm_take_over: Callable[[LockInfo], bool] = lambda _holder: False,
    confirmation_delay_seconds: float = OWNERSHIP_CONFIRMATION_DELAY_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    lock: Optional[LibraryLock] = None,
) -> LibrarySession:
    """Open a library for editing if nobody else is, otherwise read-only.

    ``confirm_take_over`` is asked whether to take over a stale lock.
    Raises LibraryDatabaseError (or OSError) if the library cannot be opened.
    """
    directory = Path(library_directory)
    storage = LibraryStorage(directory)
    lock = lock or LibraryLock(directory, display_name)

    attempt = lock.try_claim()
    if attempt.state is LockState.STALE and attempt.holder is not None:
        if confirm_take_over(attempt.holder):
            lock.take_over()
            attempt = lock.try_claim()

    if attempt.is_claimed:
        # A sync service may deliver someone else's claim a moment later.
        if confirmation_delay_seconds > 0:
            sleep(confirmation_delay_seconds)
        if not lock.confirm_ownership():
            return _open_read_only(directory, storage, lock, lock.read())
        try:
            backup_path = create_backup(storage.database_path, directory / BACKUP_DIRECTORY_NAME)
        except Exception:  # a failed backup (disk full, locked file) must not stop opening
            backup_path = None
        try:
            database = LibraryDatabase(storage.database_path)
        except BaseException:
            lock.release()
            raise
        return LibrarySession(directory, storage, database, lock, backup_path=backup_path)

    return _open_read_only(directory, storage, lock, attempt.holder)
