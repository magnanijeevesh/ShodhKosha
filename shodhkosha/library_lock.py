"""One editor at a time: the library check-out lock, and automatic backups.

A library folder can be shared through OneDrive, Dropbox or a network drive.
Only one person may change it at a time. Whoever opens it first writes
``library.lock`` into the folder::

    {"owner_name": "Ada", "machine_name": "LAB-PC", "session_id": "...",
     "process_id": 1234, "claimed_at": "...", "heartbeat_at": "..."}

and refreshes ``heartbeat_at`` every minute while the library is open. Anyone
else who opens the library sees the lock and gets a read-only view. A lock
whose heartbeat is older than ``stale_after`` (10 minutes by default) was left
behind by a computer that crashed or went offline, and may be taken over.

Sync services copy files with a delay, so two people can claim a free lock
within the same few seconds. After claiming, the caller waits briefly and
calls :meth:`LibraryLock.confirm_ownership`; whoever's claim did not survive
falls back to read-only.

This module has no Qt dependency so all of it can be unit-tested.
"""

from __future__ import annotations

import json
import os
import re
import socket
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Callable, Optional, Union

LOCK_FILE_NAME = "library.lock"
BACKUP_DIRECTORY_NAME = "backups"
DEFAULT_STALE_AFTER = timedelta(minutes=10)
HEARTBEAT_INTERVAL_SECONDS = 60
OWNERSHIP_CONFIRMATION_DELAY_SECONDS = 2.5
DEFAULT_BACKUPS_KEPT = 10

_UNKNOWN_OWNER = "someone"
_BACKUP_NAME_PATTERN = re.compile(r"^library-(\d{8})-(\d{6})(?:-(\d+))?\.sqlite3$")

Clock = Callable[[], datetime]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_timestamp(text: object) -> Optional[datetime]:
    if not isinstance(text, str):
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _process_is_running(process_id: int) -> Optional[bool]:
    """True/False when it can be told, None when this computer cannot say."""
    try:
        import psutil  # optional; installed with the application
    except ImportError:
        return None
    try:
        return bool(psutil.pid_exists(process_id))
    except Exception:
        return None


# ------------------------------------------------------------------------- lock


class LockState(Enum):
    CLAIMED = "claimed"  # this session holds the lock: open read-write
    HELD_BY_OTHER = "held_by_other"  # someone is editing right now: open read-only
    STALE = "stale"  # a lock was left behind: it may be taken over


@dataclass(frozen=True)
class LockInfo:
    """What a lock file says about who is editing."""

    owner_name: str
    machine_name: str
    session_id: str
    process_id: Optional[int]
    claimed_at: datetime
    heartbeat_at: datetime

    def to_json(self) -> str:
        return json.dumps(
            {
                "owner_name": self.owner_name,
                "machine_name": self.machine_name,
                "session_id": self.session_id,
                "process_id": self.process_id,
                "claimed_at": self.claimed_at.isoformat(timespec="seconds"),
                "heartbeat_at": self.heartbeat_at.isoformat(timespec="seconds"),
            },
            ensure_ascii=False,
            indent=2,
        )

    @property
    def description(self) -> str:
        """'Ada (on LAB-PC)' for messages."""
        if self.machine_name:
            return f"{self.owner_name} (on {self.machine_name})"
        return self.owner_name


@dataclass(frozen=True)
class LockAttempt:
    state: LockState
    holder: Optional[LockInfo] = None  # the other session's lock, when not claimed

    @property
    def is_claimed(self) -> bool:
        return self.state is LockState.CLAIMED


class LibraryLock:
    """The check-out lock of one library folder, as seen by one app session."""

    def __init__(
        self,
        library_directory: Union[str, Path],
        owner_name: str,
        *,
        machine_name: Optional[str] = None,
        stale_after: timedelta = DEFAULT_STALE_AFTER,
        clock: Clock = _utc_now,
    ) -> None:
        self.lock_path = Path(library_directory) / LOCK_FILE_NAME
        self.owner_name = owner_name
        self.machine_name = socket.gethostname() if machine_name is None else machine_name
        self.stale_after = stale_after
        self.session_id = uuid.uuid4().hex
        self._clock = clock
        self._claimed_at: Optional[datetime] = None

    # ------------------------------------------------------------------ reading

    def read(self) -> Optional[LockInfo]:
        """The current lock, or None when the library is free.

        A lock file that cannot be understood (for example one that is only
        half synced) counts as a lock by an unknown person, dated by the
        file's modification time, so it goes stale like any other.
        """
        try:
            text = self.lock_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError:
            text = ""
        try:
            raw = json.loads(text)
        except ValueError:
            raw = None
        if isinstance(raw, dict):
            heartbeat_at = _parse_timestamp(raw.get("heartbeat_at"))
            claimed_at = _parse_timestamp(raw.get("claimed_at")) or heartbeat_at
            if heartbeat_at is not None and claimed_at is not None:
                process_id = raw.get("process_id")
                return LockInfo(
                    owner_name=str(raw.get("owner_name") or _UNKNOWN_OWNER),
                    machine_name=str(raw.get("machine_name") or ""),
                    session_id=str(raw.get("session_id") or ""),
                    process_id=process_id if isinstance(process_id, int) else None,
                    claimed_at=claimed_at,
                    heartbeat_at=heartbeat_at,
                )
        try:
            modified_at = datetime.fromtimestamp(self.lock_path.stat().st_mtime, timezone.utc)
        except OSError:
            return None  # vanished while being read
        return LockInfo(_UNKNOWN_OWNER, "", "", None, modified_at, modified_at)

    def is_stale(self, lock: LockInfo) -> bool:
        """A lock nobody is keeping alive any more."""
        if self._clock() - lock.heartbeat_at > self.stale_after:
            return True
        # Left behind by a crash of this same computer: no need to wait.
        if lock.machine_name == self.machine_name and lock.process_id is not None:
            if lock.process_id != os.getpid() and _process_is_running(lock.process_id) is False:
                return True
        return False

    @property
    def is_owned(self) -> bool:
        """Whether the lock file currently names this session."""
        lock = self.read()
        return lock is not None and lock.session_id == self.session_id

    # ------------------------------------------------------------------ writing

    def _own_lock(self) -> LockInfo:
        now = self._clock()
        if self._claimed_at is None:
            self._claimed_at = now
        return LockInfo(
            owner_name=self.owner_name,
            machine_name=self.machine_name,
            session_id=self.session_id,
            process_id=os.getpid(),
            claimed_at=self._claimed_at,
            heartbeat_at=now,
        )

    def _write_atomically(self) -> None:
        temporary_path = self.lock_path.with_name(f"{LOCK_FILE_NAME}.{self.session_id}.tmp")
        temporary_path.write_text(self._own_lock().to_json(), encoding="utf-8")
        os.replace(temporary_path, self.lock_path)

    def try_claim(self) -> LockAttempt:
        """Claim the lock if the library is free.

        Returns CLAIMED, HELD_BY_OTHER (with the holder) or STALE (with the
        holder, whom :meth:`take_over` would displace). Claiming is not final
        until :meth:`confirm_ownership` agrees.
        """
        for _attempt in range(2):
            holder = self.read()
            if holder is None:
                try:
                    descriptor = os.open(
                        self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY
                    )
                except FileExistsError:
                    continue  # claimed by someone else a moment ago; look again
                with os.fdopen(descriptor, "w", encoding="utf-8") as lock_file:
                    lock_file.write(self._own_lock().to_json())
                return LockAttempt(LockState.CLAIMED)
            if holder.session_id == self.session_id:
                return LockAttempt(LockState.CLAIMED)
            state = LockState.STALE if self.is_stale(holder) else LockState.HELD_BY_OTHER
            return LockAttempt(state, holder)
        return LockAttempt(LockState.HELD_BY_OTHER, self.read())

    def take_over(self) -> None:
        """Replace a stale lock with this session's own."""
        self._claimed_at = None
        self._write_atomically()

    def confirm_ownership(self) -> bool:
        """Re-read the lock after a short wait; False if another claim won."""
        return self.is_owned

    def refresh_heartbeat(self) -> bool:
        """Keep the lock alive. Returns False if this session no longer holds it."""
        if not self.is_owned:
            return False
        try:
            self._write_atomically()
        except OSError:
            # The folder is unreachable right now (network or sync hiccup);
            # the lock is still ours, the next heartbeat will try again.
            return True
        return True

    def release(self) -> None:
        """Remove the lock, but only if this session holds it."""
        if not self.is_owned:
            return
        try:
            self.lock_path.unlink()
        except FileNotFoundError:
            pass
        self._claimed_at = None


# ---------------------------------------------------------------------- backups


@dataclass(frozen=True)
class BackupFile:
    path: Path
    created_at: datetime  # local time, from the file name

    @property
    def label(self) -> str:
        return self.created_at.strftime("%Y-%m-%d %H:%M:%S")


def copy_database(source_path: Union[str, Path], destination_path: Union[str, Path]) -> None:
    """Copy a SQLite database consistently, even if it is in use."""
    source = sqlite3.connect(str(source_path))
    try:
        destination = sqlite3.connect(str(destination_path))
        try:
            source.backup(destination)
        finally:
            destination.close()
    finally:
        source.close()


def list_backups(backup_directory: Union[str, Path]) -> list[BackupFile]:
    """Backups in the folder, newest first."""
    directory = Path(backup_directory)
    if not directory.is_dir():
        return []
    backups = []
    for path in directory.iterdir():
        match = _BACKUP_NAME_PATTERN.match(path.name)
        if match is None or not path.is_file():
            continue
        try:
            created_at = datetime.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M%S")
        except ValueError:
            continue
        backups.append((created_at, int(match.group(3) or 1), path))
    backups.sort(reverse=True)
    return [BackupFile(path, created_at) for created_at, _counter, path in backups]


def prune_backups(backup_directory: Union[str, Path], keep: int = DEFAULT_BACKUPS_KEPT) -> list[Path]:
    """Delete all but the newest ``keep`` backups. Returns what was deleted."""
    removed = []
    for backup in list_backups(backup_directory)[max(keep, 0):]:
        try:
            backup.path.unlink()
        except OSError:
            continue  # locked by a sync client; it will go next time
        removed.append(backup.path)
    return removed


def create_backup(
    database_path: Union[str, Path],
    backup_directory: Union[str, Path],
    *,
    keep: int = DEFAULT_BACKUPS_KEPT,
    now: Optional[datetime] = None,
) -> Optional[Path]:
    """Save ``backups/library-YYYYMMDD-HHMMSS.sqlite3`` and keep the newest ``keep``.

    Returns the new backup, or None when there is no database yet.
    """
    source_path = Path(database_path)
    if not source_path.is_file():
        return None
    directory = Path(backup_directory)
    directory.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    destination = directory / f"library-{stamp}.sqlite3"
    counter = 2
    while destination.exists():
        destination = directory / f"library-{stamp}-{counter}.sqlite3"
        counter += 1
    copy_database(source_path, destination)
    prune_backups(directory, keep)
    return destination


def restore_backup(
    backup_path: Union[str, Path],
    database_path: Union[str, Path],
    backup_directory: Union[str, Path],
    *,
    keep: int = DEFAULT_BACKUPS_KEPT,
) -> Optional[Path]:
    """Replace the library database with a backup.

    The current database is backed up first, so a restore can itself be
    undone. Returns that safety backup. The database must not be open.
    """
    source = Path(backup_path)
    if not source.is_file():
        raise FileNotFoundError(f"Backup not found: {source}")
    # keep + 1 so the safety copy never pushes out the backup being restored.
    safety_backup = create_backup(database_path, backup_directory, keep=keep + 1)
    copy_database(source, Path(database_path))
    return safety_backup
