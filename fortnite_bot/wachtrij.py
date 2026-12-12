"""!join-wachtrij voor custom games: kijkers melden zich aan via Twitch-chat of Discord,
de host kiest er willekeurig een aantal uit.

Dit bestand bevat alleen de regels (aanmelden, blokkeren, kiezen). Twitch-chat staat in
twitch.py, de Discord-commando's in joinqueue.py.
"""
from __future__ import annotations

import random
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone

from .storage import Storage

# Epic-namen: 3-16 tekens, letters, cijfers, spatie, punt, streepje, underscore
EPIC_NAME_RE = re.compile(r"^[\w .\-]{3,16}$", re.UNICODE)


@dataclass
class Entry:
    platform: str
    user_id: str
    display: str
    epic: str
    sub: bool
    joined_at: str

    @property
    def mention(self) -> str:
        return f"<@{self.user_id}>" if self.platform == "discord" else f"@{self.display}"


KEY_CHARS = "abcdefghjkmnpqrstuvwxyz23456789"  # geen 0/o, 1/l/i: makkelijk over te typen


def new_key(length: int = 8) -> str:
    """Willekeurige custom key, bijv. 'k7mq2xra'."""
    return "".join(secrets.choice(KEY_CHARS) for _ in range(length))


def clean_epic_name(text: str) -> str | None:
    name = " ".join(text.split())
    return name if EPIC_NAME_RE.match(name) else None


class Wachtrij:
    def __init__(self, storage: Storage, cooldown_rounds: int = 1, max_size: int = 1000,
                 sub_weight: int = 1):
        self.storage = storage
        self.db = storage.db
        self.cooldown_rounds = max(0, cooldown_rounds)
        self.max_size = max_size
        self.sub_weight = max(1, sub_weight)

    # ---------- open / dicht / ronde ----------
    @property
    def is_open(self) -> bool:
        return self.storage.get_meta("jq_open") == "1"

    def set_open(self, value: bool) -> None:
        self.storage.set_meta("jq_open", "1" if value else "0")

    @property
    def round(self) -> int:
        return int(self.storage.get_meta("jq_round") or 0)

    # ---------- blokkeren ----------
    def block(self, kind: str, value: str) -> bool:
        cur = self.db.execute(
            "INSERT OR IGNORE INTO jq_blocked VALUES (?, ?, ?)",
            (kind, value.strip().lstrip("@").lower(), datetime.now(timezone.utc).isoformat()),
        )
        # Wie geblokkeerd wordt, gaat ook meteen uit de wachtrij
        if kind == "epic":
            self.db.execute("DELETE FROM jq_entries WHERE lower(epic) = ?", (value.strip().lower(),))
        else:
            v = value.strip().lstrip("@").lower()
            self.db.execute(
                "DELETE FROM jq_entries WHERE platform = ? AND (user_id = ? OR lower(display) = ?)", (kind, v, v)
            )
        self.db.commit()
        return cur.rowcount > 0

    def unblock(self, kind: str, value: str) -> bool:
        cur = self.db.execute(
            "DELETE FROM jq_blocked WHERE kind = ? AND value = ?", (kind, value.strip().lstrip("@").lower())
        )
        self.db.commit()
        return cur.rowcount > 0

    def blocked(self) -> list[tuple[str, str]]:
        return self.db.execute("SELECT kind, value FROM jq_blocked ORDER BY kind, value").fetchall()

    def is_blocked(self, platform: str, user_id: str, display: str, epic: str) -> bool:
        checks = [(platform, user_id.lower()), (platform, display.lower()), ("epic", epic.lower())]
        return any(
            self.db.execute("SELECT 1 FROM jq_blocked WHERE kind = ? AND value = ?", c).fetchone()
            for c in checks
        )

    # ---------- aanmelden ----------
    def join(self, platform: str, user_id: str, display: str, epic_text: str, sub: bool = False) -> tuple[str, str | None]:
        """Geeft (resultaat, epic-naam). Resultaat: joined, updated, closed, invalid, blocked, cooldown, taken, full."""
        if not self.is_open:
            return "closed", None
        epic = clean_epic_name(epic_text)
        if not epic:
            return "invalid", None
        if self.is_blocked(platform, user_id, display, epic):
            return "blocked", epic
        played = self.db.execute(
            "SELECT round FROM jq_played WHERE platform = ? AND user_id = ?", (platform, user_id)
        ).fetchone()
        if played and self.round - played[0] < self.cooldown_rounds:
            return "cooldown", epic
        # Eén Epic-naam mag maar één keer in de wachtrij (tegen dubbel aanmelden via Twitch én Discord)
        other = self.db.execute(
            "SELECT 1 FROM jq_entries WHERE lower(epic) = ? AND NOT (platform = ? AND user_id = ?)",
            (epic.lower(), platform, user_id),
        ).fetchone()
        if other:
            return "taken", epic
        exists = self.db.execute(
            "SELECT 1 FROM jq_entries WHERE platform = ? AND user_id = ?", (platform, user_id)
        ).fetchone()
        if not exists and self.size() >= self.max_size:
            return "full", epic
        self.db.execute(
            "INSERT INTO jq_entries VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(platform, user_id) DO UPDATE SET "
            "display = excluded.display, epic = excluded.epic, sub = excluded.sub",
            (platform, user_id, display, epic, int(sub), datetime.now(timezone.utc).isoformat()),
        )
        self.db.commit()
        return ("updated" if exists else "joined"), epic

    def leave(self, platform: str, user_id: str) -> bool:
        cur = self.db.execute("DELETE FROM jq_entries WHERE platform = ? AND user_id = ?", (platform, user_id))
        self.db.commit()
        return cur.rowcount > 0

    def get(self, platform: str, user_id: str) -> Entry | None:
        row = self.db.execute(
            "SELECT platform, user_id, display, epic, sub, joined_at FROM jq_entries "
            "WHERE platform = ? AND user_id = ?", (platform, user_id),
        ).fetchone()
        return Entry(*row[:4], bool(row[4]), row[5]) if row else None

    def entries(self) -> list[Entry]:
        rows = self.db.execute(
            "SELECT platform, user_id, display, epic, sub, joined_at FROM jq_entries ORDER BY joined_at"
        ).fetchall()
        return [Entry(*r[:4], bool(r[4]), r[5]) for r in rows]

    def size(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM jq_entries").fetchone()[0]

    def clear(self) -> int:
        cur = self.db.execute("DELETE FROM jq_entries")
        self.db.commit()
        return cur.rowcount

    # ---------- kiezen ----------
    def pick(self, n: int, rng: random.Random | None = None) -> list[Entry]:
        """Kies willekeurig n spelers (subs eventueel met meer kans). Gekozen spelers gaan uit de wachtrij."""
        rng = rng or random.SystemRandom()
        pool = self.entries()
        chosen: list[Entry] = []
        while pool and len(chosen) < n:
            weights = [self.sub_weight if e.sub else 1 for e in pool]
            e = rng.choices(pool, weights=weights, k=1)[0]
            pool.remove(e)
            chosen.append(e)
        if not chosen:
            return []
        new_round = self.round + 1
        self.storage.set_meta("jq_round", str(new_round))
        for e in chosen:
            self.db.execute("DELETE FROM jq_entries WHERE platform = ? AND user_id = ?", (e.platform, e.user_id))
            self.db.execute(
                "INSERT INTO jq_played VALUES (?, ?, ?) ON CONFLICT(platform, user_id) DO UPDATE SET round = excluded.round",
                (e.platform, e.user_id, new_round),
            )
        self.db.commit()
        return chosen

    # ---------- custom key van de huidige ronde ----------
    def set_key(self, key: str) -> None:
        self.storage.set_meta("jq_key", key)
        self.storage.set_meta("jq_key_round", str(self.round))

    def current_key(self) -> str | None:
        """De key, maar alleen als die bij de laatste ronde hoort."""
        if self.storage.get_meta("jq_key_round") != str(self.round):
            return None
        return self.storage.get_meta("jq_key") or None

    def picked_this_round(self, platform: str, user_id: str) -> bool:
        row = self.db.execute(
            "SELECT round FROM jq_played WHERE platform = ? AND user_id = ?", (platform, user_id)
        ).fetchone()
        return bool(row) and row[0] == self.round and self.round > 0

    # ---------- Twitch <-> Discord ----------
    def link_twitch(self, twitch_id: str, twitch_login: str, discord_id: int) -> None:
        self.db.execute(
            "INSERT INTO jq_links VALUES (?, ?, ?, ?) ON CONFLICT(twitch_id) DO UPDATE SET "
            "twitch_login = excluded.twitch_login, discord_id = excluded.discord_id, linked_at = excluded.linked_at",
            (twitch_id, twitch_login, discord_id, datetime.now(timezone.utc).isoformat()),
        )
        self.db.commit()

    def unlink_twitch(self, discord_id: int) -> bool:
        cur = self.db.execute("DELETE FROM jq_links WHERE discord_id = ?", (discord_id,))
        self.db.commit()
        return cur.rowcount > 0

    def discord_for_twitch(self, twitch_id: str) -> int | None:
        row = self.db.execute("SELECT discord_id FROM jq_links WHERE twitch_id = ?", (twitch_id,)).fetchone()
        return row[0] if row else None

    def twitch_for_discord(self, discord_id: int) -> list[tuple[str, str]]:
        """[(twitch_id, twitch_login)]"""
        return self.db.execute(
            "SELECT twitch_id, twitch_login FROM jq_links WHERE discord_id = ?", (discord_id,)
        ).fetchall()
