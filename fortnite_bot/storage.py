"""SQLite-opslag voor lockers en waargenomen shopprijzen."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS locker (
    user_id     INTEGER NOT NULL,
    cosmetic_id TEXT    NOT NULL,
    added_at    TEXT    NOT NULL,
    PRIMARY KEY (user_id, cosmetic_id)
);
CREATE TABLE IF NOT EXISTS prices (
    cosmetic_id TEXT PRIMARY KEY,
    price       INTEGER NOT NULL,
    last_seen   TEXT    NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class Storage:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.executescript(SCHEMA)
        self.db.commit()

    # ---- locker ----
    def add_items(self, user_id: int, cosmetic_ids: list[str]) -> int:
        now = datetime.now(timezone.utc).isoformat()
        cur = self.db.executemany(
            "INSERT OR IGNORE INTO locker (user_id, cosmetic_id, added_at) VALUES (?, ?, ?)",
            [(user_id, cid, now) for cid in cosmetic_ids],
        )
        self.db.commit()
        return cur.rowcount

    def remove_item(self, user_id: int, cosmetic_id: str) -> bool:
        cur = self.db.execute(
            "DELETE FROM locker WHERE user_id = ? AND cosmetic_id = ?", (user_id, cosmetic_id)
        )
        self.db.commit()
        return cur.rowcount > 0

    def clear_locker(self, user_id: int) -> int:
        cur = self.db.execute("DELETE FROM locker WHERE user_id = ?", (user_id,))
        self.db.commit()
        return cur.rowcount

    def get_locker(self, user_id: int) -> list[str]:
        rows = self.db.execute(
            "SELECT cosmetic_id FROM locker WHERE user_id = ? ORDER BY added_at", (user_id,)
        ).fetchall()
        return [r[0] for r in rows]

    # ---- prijzen ----
    def set_price(self, cosmetic_id: str, price: int, seen: str) -> None:
        self.db.execute(
            "INSERT INTO prices (cosmetic_id, price, last_seen) VALUES (?, ?, ?) "
            "ON CONFLICT(cosmetic_id) DO UPDATE SET price = excluded.price, last_seen = excluded.last_seen",
            (cosmetic_id, price, seen),
        )

    def get_price(self, cosmetic_id: str) -> int | None:
        row = self.db.execute(
            "SELECT price FROM prices WHERE cosmetic_id = ?", (cosmetic_id,)
        ).fetchone()
        return row[0] if row else None

    def commit(self) -> None:
        self.db.commit()

    # ---- meta ----
    def get_meta(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self.db.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        self.db.commit()
