"""The user's chats, kept in their own profile and never in the shared library."""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence, Union

from shodhkosha.library_retrieval import Source

CHAT_HISTORY_FILE_NAME = "chats.sqlite3"
_MAXIMUM_TITLE_LENGTH = 60

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS chats (
    chat_id     INTEGER PRIMARY KEY,
    library     TEXT NOT NULL,
    title       TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    message_id    INTEGER PRIMARY KEY,
    chat_id       INTEGER NOT NULL REFERENCES chats(chat_id) ON DELETE CASCADE,
    role          TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content       TEXT NOT NULL,
    note          TEXT NOT NULL DEFAULT '',
    sources_json  TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS index_messages_chat ON messages(chat_id);
"""


@dataclass(frozen=True)
class Chat:
    chat_id: int
    title: str


@dataclass(frozen=True)
class ChatMessage:
    """``note`` says what a question covered, or which model answered."""

    role: str
    content: str
    note: str = ""
    sources: Sequence[Source] = ()


class ChatHistory:
    """Chats of one library. ``path`` may be ":memory:"."""

    def __init__(self, path: Union[str, Path], library_directory: Union[str, Path]) -> None:
        self._library = os.path.normcase(os.path.abspath(str(library_directory)))
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(str(path))
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.executescript(_SCHEMA_SQL)

    def close(self) -> None:
        self._connection.close()

    def list_chats(self) -> list[Chat]:
        """This library's chats, latest first."""
        rows = self._connection.execute(
            "SELECT chat_id, title FROM chats WHERE library = ? "
            "ORDER BY updated_at DESC, chat_id DESC",
            (self._library,),
        )
        return [Chat(row["chat_id"], row["title"]) for row in rows]

    def create_chat(self, first_question: str) -> Chat:
        title = " ".join(first_question.split())
        if len(title) > _MAXIMUM_TITLE_LENGTH:
            title = title[: _MAXIMUM_TITLE_LENGTH - 1].rstrip() + "\u2026"
        with self._connection:
            cursor = self._connection.execute(
                "INSERT INTO chats (library, title, updated_at) VALUES (?, ?, ?)",
                (self._library, title, self._now()),
            )
        return Chat(cursor.lastrowid, title)

    def add_message(self, chat_id: int, message: ChatMessage) -> None:
        # The text of the pages stays in the library; only where they are is kept.
        sources = [[s.paper_id, s.page_number, s.label, s.title] for s in message.sources]
        with self._connection:
            self._connection.execute(
                "INSERT INTO messages (chat_id, role, content, note, sources_json) "
                "VALUES (?, ?, ?, ?, ?)",
                (chat_id, message.role, message.content, message.note,
                 json.dumps(sources, ensure_ascii=False)),
            )
            self._connection.execute(
                "UPDATE chats SET updated_at = ? WHERE chat_id = ?", (self._now(), chat_id)
            )

    def list_messages(self, chat_id: int) -> list[ChatMessage]:
        rows = self._connection.execute(
            "SELECT * FROM messages WHERE chat_id = ? ORDER BY message_id", (chat_id,)
        )
        return [
            ChatMessage(
                row["role"], row["content"], row["note"],
                tuple(Source(*source) for source in json.loads(row["sources_json"])),
            )
            for row in rows
        ]

    def delete_chat(self, chat_id: int) -> None:
        with self._connection:
            self._connection.execute("DELETE FROM chats WHERE chat_id = ?", (chat_id,))

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()
