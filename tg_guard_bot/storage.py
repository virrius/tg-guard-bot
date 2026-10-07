from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pending (
    chat_id              INTEGER NOT NULL,
    user_id              INTEGER NOT NULL,
    answer               INTEGER NOT NULL,
    attempts             INTEGER NOT NULL DEFAULT 0,
    created_ts           REAL    NOT NULL,
    deadline_ts          REAL    NOT NULL,
    ephemeral_message_id INTEGER,
    plain_message_id     INTEGER,
    via_request          INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, user_id)
);
CREATE INDEX IF NOT EXISTS pending_deadline ON pending (deadline_ts);

CREATE TABLE IF NOT EXISTS chats (
    chat_id    INTEGER PRIMARY KEY,
    title      TEXT    NOT NULL DEFAULT '',
    enabled    INTEGER NOT NULL DEFAULT 1,
    hide_join  INTEGER NOT NULL DEFAULT 1,
    hide_leave INTEGER NOT NULL DEFAULT 1,
    added_by   INTEGER,
    added_ts   REAL    NOT NULL,
    updated_ts REAL    NOT NULL
);

CREATE TABLE IF NOT EXISTS strikes (
    chat_id    INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    count      INTEGER NOT NULL,
    updated_ts REAL    NOT NULL,
    PRIMARY KEY (chat_id, user_id)
);
"""


@dataclass(frozen=True)
class Pending:
    chat_id: int
    user_id: int
    answer: int
    attempts: int
    created_ts: float
    deadline_ts: float
    ephemeral_message_id: int | None
    plain_message_id: int | None
    via_request: bool = False


CHAT_FLAGS = ("enabled", "hide_join", "hide_leave")


@dataclass(frozen=True)
class ChatEntry:
    chat_id: int
    title: str
    enabled: bool
    hide_join: bool
    hide_leave: bool
    added_by: int | None
    added_ts: float
    updated_ts: float


def _chat_row(row: aiosqlite.Row) -> ChatEntry:
    return ChatEntry(
        chat_id=row["chat_id"],
        title=row["title"],
        enabled=bool(row["enabled"]),
        hide_join=bool(row["hide_join"]),
        hide_leave=bool(row["hide_leave"]),
        added_by=row["added_by"],
        added_ts=row["added_ts"],
        updated_ts=row["updated_ts"],
    )


def _row(row: aiosqlite.Row) -> Pending:
    return Pending(
        chat_id=row["chat_id"],
        user_id=row["user_id"],
        answer=row["answer"],
        attempts=row["attempts"],
        created_ts=row["created_ts"],
        deadline_ts=row["deadline_ts"],
        ephemeral_message_id=row["ephemeral_message_id"],
        plain_message_id=row["plain_message_id"],
        via_request=bool(row["via_request"]),
    )


class Storage:
    def __init__(self, path: Path | str) -> None:
        self._path = str(path)
        self._db: aiosqlite.Connection | None = None

    async def open(self) -> None:
        self._db = await aiosqlite.connect(self._path)
        self._db.row_factory = aiosqlite.Row
        await self._db.execute("PRAGMA journal_mode=WAL")
        await self._db.executescript(_SCHEMA)
        await self._migrate()
        await self._db.commit()

    async def _migrate(self) -> None:
        """Базы, созданные до появления колонок, дополняем на месте."""
        for table, column, default in (
            ("chats", "hide_join", 1),
            ("chats", "hide_leave", 1),
            ("pending", "via_request", 0),
        ):
            async with self._db.execute(f"PRAGMA table_info({table})") as cursor:  # type: ignore[union-attr]
                columns = {row["name"] for row in await cursor.fetchall()}
            if column not in columns:
                await self._db.execute(  # type: ignore[union-attr]
                    f"ALTER TABLE {table} ADD COLUMN {column} INTEGER NOT NULL DEFAULT {default}"
                )

    async def close(self) -> None:
        if self._db is not None:
            await self._db.close()
            self._db = None

    @property
    def db(self) -> aiosqlite.Connection:
        if self._db is None:
            raise RuntimeError("Storage не открыт")
        return self._db

    async def put(
        self, chat_id: int, user_id: int, answer: int, timeout: float, *, via_request: bool = False
    ) -> Pending:
        now = time.time()
        pending = Pending(
            chat_id=chat_id,
            user_id=user_id,
            answer=answer,
            attempts=0,
            created_ts=now,
            deadline_ts=now + timeout,
            ephemeral_message_id=None,
            plain_message_id=None,
            via_request=via_request,
        )
        await self.db.execute(
            "INSERT OR REPLACE INTO pending "
            "(chat_id, user_id, answer, attempts, created_ts, deadline_ts,"
            " ephemeral_message_id, plain_message_id, via_request) "
            "VALUES (?, ?, ?, 0, ?, ?, NULL, NULL, ?)",
            (chat_id, user_id, answer, pending.created_ts, pending.deadline_ts, int(via_request)),
        )
        await self.db.commit()
        return pending

    async def attach_message(
        self,
        chat_id: int,
        user_id: int,
        *,
        ephemeral_message_id: int | None = None,
        plain_message_id: int | None = None,
    ) -> None:
        await self.db.execute(
            "UPDATE pending SET ephemeral_message_id = ?, plain_message_id = ? "
            "WHERE chat_id = ? AND user_id = ?",
            (ephemeral_message_id, plain_message_id, chat_id, user_id),
        )
        await self.db.commit()

    async def get(self, chat_id: int, user_id: int) -> Pending | None:
        async with self.db.execute(
            "SELECT * FROM pending WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)
        ) as cursor:
            row = await cursor.fetchone()
        return _row(row) if row else None

    async def bump_attempts(self, chat_id: int, user_id: int) -> int:
        await self.db.execute(
            "UPDATE pending SET attempts = attempts + 1 WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        await self.db.commit()
        async with self.db.execute(
            "SELECT attempts FROM pending WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)
        ) as cursor:
            row = await cursor.fetchone()
        return int(row["attempts"]) if row else 0

    async def drop(self, chat_id: int, user_id: int) -> None:
        await self.db.execute(
            "DELETE FROM pending WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)
        )
        await self.db.commit()

    async def add_strike(self, chat_id: int, user_id: int, ttl: float) -> int:
        """Провал капчи. Счётчик живёт между заходами, но протухает через ttl секунд."""
        now = time.time()
        async with self.db.execute(
            "SELECT count, updated_ts FROM strikes WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()

        stale = row is None or now - row["updated_ts"] > ttl
        count = 1 if stale else int(row["count"]) + 1
        await self.db.execute(
            "INSERT OR REPLACE INTO strikes (chat_id, user_id, count, updated_ts) VALUES (?, ?, ?, ?)",
            (chat_id, user_id, count, now),
        )
        await self.db.commit()
        return count

    async def strikes(self, chat_id: int, user_id: int) -> int:
        async with self.db.execute(
            "SELECT count FROM strikes WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)
        ) as cursor:
            row = await cursor.fetchone()
        return int(row["count"]) if row else 0

    async def reset_strikes(self, chat_id: int, user_id: int) -> None:
        await self.db.execute(
            "DELETE FROM strikes WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)
        )
        await self.db.commit()

    async def pendings(self, chat_id: int) -> list[Pending]:
        async with self.db.execute(
            "SELECT * FROM pending WHERE chat_id = ?", (chat_id,)
        ) as cursor:
            rows = await cursor.fetchall()
        return [_row(row) for row in rows]

    async def drop_pendings(self, chat_id: int) -> None:
        await self.db.execute("DELETE FROM pending WHERE chat_id = ?", (chat_id,))
        await self.db.commit()

    async def remember_chat(
        self,
        chat_id: int,
        title: str,
        added_by: int | None = None,
        *,
        hide_join: bool = True,
        hide_leave: bool = True,
    ) -> ChatEntry:
        """Регистрирует чат. Повторное добавление не сбрасывает настройки."""
        now = time.time()
        await self.db.execute(
            "INSERT INTO chats "
            "(chat_id, title, enabled, hide_join, hide_leave, added_by, added_ts, updated_ts) "
            "VALUES (?, ?, 1, ?, ?, ?, ?, ?) "
            "ON CONFLICT(chat_id) DO UPDATE SET title = excluded.title, "
            "updated_ts = excluded.updated_ts",
            (chat_id, title, int(hide_join), int(hide_leave), added_by, now, now),
        )
        await self.db.commit()
        entry = await self.chat(chat_id)
        if entry is None:  # pragma: no cover - строка только что вставлена
            raise RuntimeError(f"чат {chat_id} не записался")
        return entry

    async def forget_chat(self, chat_id: int) -> None:
        await self.db.execute("DELETE FROM chats WHERE chat_id = ?", (chat_id,))
        await self.db.commit()

    async def set_chat_flag(self, chat_id: int, flag: str, value: bool) -> None:
        if flag not in CHAT_FLAGS:
            raise ValueError(f"неизвестный флаг чата: {flag}")
        await self.db.execute(
            f"UPDATE chats SET {flag} = ?, updated_ts = ? WHERE chat_id = ?",
            (int(value), time.time(), chat_id),
        )
        await self.db.commit()

    async def chat(self, chat_id: int) -> ChatEntry | None:
        async with self.db.execute(
            "SELECT * FROM chats WHERE chat_id = ?", (chat_id,)
        ) as cursor:
            row = await cursor.fetchone()
        return _chat_row(row) if row else None

    async def chats(self) -> list[ChatEntry]:
        async with self.db.execute("SELECT * FROM chats ORDER BY added_ts") as cursor:
            rows = await cursor.fetchall()
        return [_chat_row(row) for row in rows]

    async def expired(self, now: float | None = None) -> list[Pending]:
        async with self.db.execute(
            "SELECT * FROM pending WHERE deadline_ts <= ?", (now if now is not None else time.time(),)
        ) as cursor:
            rows = await cursor.fetchall()
        return [_row(row) for row in rows]
