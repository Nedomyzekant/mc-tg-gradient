from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ActivePack:
    pack_name: str
    pack_index: int
    sticker_count: int


class TileCacheStore:
    """Persistent SQLite store mapping rendered tile hashes to Telegram custom_emoji_ids and packs."""

    def __init__(self, db_path: str | Path = "mc_tg_gradient_cache.db") -> None:
        self._db_path = str(db_path)
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._init_schema()

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tiles (
                    content_hash TEXT PRIMARY KEY,
                    custom_emoji_id TEXT NOT NULL,
                    pack_name TEXT NOT NULL,
                    fmt TEXT NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS packs (
                    pack_name TEXT PRIMARY KEY,
                    prefix TEXT NOT NULL,
                    bot_username TEXT NOT NULL,
                    pack_index INTEGER NOT NULL,
                    sticker_count INTEGER NOT NULL
                )
                """
            )

    def close(self) -> None:
        self._conn.close()

    def get_emoji_id(self, content_hash: str) -> str | None:
        row = self._conn.execute(
            "SELECT custom_emoji_id FROM tiles WHERE content_hash = ?",
            (content_hash,),
        ).fetchone()
        return row[0] if row else None

    def get_many_emoji_ids(self, hashes: list[str]) -> dict[str, str]:
        if not hashes:
            return {}
        unique = list(dict.fromkeys(hashes))
        placeholders = ",".join("?" for _ in unique)
        rows = self._conn.execute(
            f"SELECT content_hash, custom_emoji_id FROM tiles WHERE content_hash IN ({placeholders})",
            unique,
        ).fetchall()
        return {r[0]: r[1] for r in rows}

    def put_tiles(self, entries: list[tuple[str, str, str, str]]) -> None:
        """Store (content_hash, custom_emoji_id, pack_name, fmt) tuples."""
        if not entries:
            return
        now = time.time()
        with self._conn:
            self._conn.executemany(
                """
                INSERT OR REPLACE INTO tiles (content_hash, custom_emoji_id, pack_name, fmt, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                [(h, eid, pack, fmt, now) for (h, eid, pack, fmt) in entries],
            )

    def get_active_pack(self, prefix: str, bot_username: str, max_stickers: int = 200) -> ActivePack | None:
        row = self._conn.execute(
            """
            SELECT pack_name, pack_index, sticker_count
            FROM packs
            WHERE prefix = ? AND bot_username = ?
            ORDER BY pack_index DESC
            LIMIT 1
            """,
            (prefix, bot_username.lower()),
        ).fetchone()
        if not row:
            return None
        return ActivePack(pack_name=row[0], pack_index=row[1], sticker_count=row[2])

    def upsert_pack(
        self,
        pack_name: str,
        prefix: str,
        bot_username: str,
        pack_index: int,
        sticker_count: int,
    ) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO packs (pack_name, prefix, bot_username, pack_index, sticker_count)
                VALUES (?, ?, ?, ?, ?)
                """,
                (pack_name, prefix, bot_username.lower(), pack_index, sticker_count),
            )
