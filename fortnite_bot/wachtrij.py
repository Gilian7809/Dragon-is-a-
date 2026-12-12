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
from datetime import datetime, timedelta, timezone

from .storage import Storage

SESSION_GAP = timedelta(hours=8)  # zo lang niets gekozen = nieuwe stream (tellers op 0)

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
    verified: bool = False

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
                 sub_weight: int = 1, verified_only: bool = False):
        self.storage = storage
        self.db = storage.db
        self.cooldown_rounds = max(0, cooldown_rounds)
        self.max_size = max_size
        self.sub_weight = max(1, sub_weight)
        self.verified_only = verified_only  # alleen spelers met een bevestigde Epic-naam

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
    def join(self, platform: str, user_id: str, display: str, epic_text: str, sub: bool = False,
             verified: bool = False) -> tuple[str, str | None]:
        """Geeft (resultaat, epic-naam).
        Resultaat: joined, updated, closed, invalid, unverified, blocked, cooldown, taken, full."""
        if not self.is_open:
            return "closed", None
        epic = clean_epic_name(epic_text)
        if not epic:
            return "invalid", None
        if self.verified_only and not verified:
            return "unverified", epic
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
            "INSERT INTO jq_entries (platform, user_id, display, epic, sub, joined_at, verified) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(platform, user_id) DO UPDATE SET "
            "display = excluded.display, epic = excluded.epic, sub = excluded.sub, verified = excluded.verified",
            (platform, user_id, display, epic, int(sub), datetime.now(timezone.utc).isoformat(), int(verified)),
        )
        self.db.commit()
        return ("updated" if exists else "joined"), epic

    def leave(self, platform: str, user_id: str) -> bool:
        cur = self.db.execute("DELETE FROM jq_entries WHERE platform = ? AND user_id = ?", (platform, user_id))
        self.db.commit()
        return cur.rowcount > 0

    def get(self, platform: str, user_id: str) -> Entry | None:
        row = self.db.execute(
            "SELECT platform, user_id, display, epic, sub, joined_at, verified FROM jq_entries "
            "WHERE platform = ? AND user_id = ?", (platform, user_id),
        ).fetchone()
        return Entry(*row[:4], bool(row[4]), row[5], bool(row[6])) if row else None

    def entries(self) -> list[Entry]:
        rows = self.db.execute(
            "SELECT platform, user_id, display, epic, sub, joined_at, verified FROM jq_entries ORDER BY joined_at"
        ).fetchall()
        return [Entry(*r[:4], bool(r[4]), r[5], bool(r[6])) for r in rows]

    def size(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM jq_entries").fetchone()[0]

    def clear(self) -> int:
        cur = self.db.execute("DELETE FROM jq_entries")
        self.db.commit()
        return cur.rowcount

    # ---------- sessie (één stream) ----------
    def session(self) -> str:
        """Huidige sessie. Na 8 uur zonder keuze begint vanzelf een nieuwe (nieuwe stream)."""
        sid = self.storage.get_meta("jq_session")
        last = self.storage.get_meta("jq_last_pick")
        stale = last and datetime.now(timezone.utc) - datetime.fromisoformat(last) > SESSION_GAP
        if not sid or stale:
            sid = self.new_session()
        return sid

    def new_session(self) -> str:
        sid = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S") + "-" + secrets.token_hex(3)
        self.storage.set_meta("jq_session", sid)
        self.storage.set_meta("jq_last_pick", datetime.now(timezone.utc).isoformat())
        return sid

    def games(self, platform: str, user_id: str, session: str | None = None) -> int:
        row = self.db.execute(
            "SELECT games FROM jq_games WHERE session = ? AND platform = ? AND user_id = ?",
            (session or self.session(), platform, user_id),
        ).fetchone()
        return row[0] if row else 0

    # ---------- kiezen ----------
    def pick(self, n: int, rng: random.Random | None = None) -> list[Entry]:
        """Kies eerlijk willekeurig n spelers: eerst wie deze stream het minst heeft gespeeld,
        daarbinnen willekeurig (subs eventueel met meer kans). Gekozen spelers gaan uit de wachtrij."""
        rng = rng or random.SystemRandom()
        session = self.session()
        pool = self.entries()
        played = {(e.platform, e.user_id): self.games(e.platform, e.user_id, session) for e in pool}
        chosen: list[Entry] = []
        while pool and len(chosen) < n:
            fewest = min(played[(e.platform, e.user_id)] for e in pool)
            group = [e for e in pool if played[(e.platform, e.user_id)] == fewest]
            weights = [self.sub_weight if e.sub else 1 for e in group]
            e = rng.choices(group, weights=weights, k=1)[0]
            pool.remove(e)
            chosen.append(e)
        if not chosen:
            return []
        new_round = self.round + 1
        self.storage.set_meta("jq_round", str(new_round))
        self.storage.set_meta("jq_last_pick", datetime.now(timezone.utc).isoformat())
        for e in chosen:
            self.db.execute(
                "INSERT INTO jq_games VALUES (?, ?, ?, 1) ON CONFLICT(session, platform, user_id) "
                "DO UPDATE SET games = games + 1", (session, e.platform, e.user_id),
            )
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

    # ---------- vaste registratie (zoals bij Yunite) ----------
    def register(self, discord_id: int, display: str, epic_text: str, verified: bool) -> str | None:
        """Registreren of bijwerken. Geeft de Epic-naam, of None als die ongeldig is."""
        epic = clean_epic_name(epic_text)
        if not epic:
            return None
        self.db.execute(
            "INSERT INTO jq_registered (discord_id, display, epic, verified, registered_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(discord_id) DO UPDATE SET display = excluded.display, epic = excluded.epic, "
            "verified = excluded.verified, registered_at = excluded.registered_at",
            (discord_id, display, epic, int(verified), datetime.now(timezone.utc).isoformat()),
        )
        self.db.commit()
        return epic

    def unregister(self, discord_id: int) -> bool:
        cur = self.db.execute("DELETE FROM jq_registered WHERE discord_id = ?", (discord_id,))
        self.db.commit()
        return cur.rowcount > 0

    def registration(self, discord_id: int) -> tuple[str, bool, bool] | None:
        """(epic, verified, auto_join) of None."""
        row = self.db.execute(
            "SELECT epic, verified, auto_join FROM jq_registered WHERE discord_id = ?", (discord_id,)
        ).fetchone()
        return (row[0], bool(row[1]), bool(row[2])) if row else None

    def set_auto_join(self, discord_id: int, value: bool) -> bool:
        cur = self.db.execute("UPDATE jq_registered SET auto_join = ? WHERE discord_id = ?", (int(value), discord_id))
        self.db.commit()
        return cur.rowcount > 0

    def registrations(self) -> list[tuple[int, str, str, bool, bool]]:
        """[(discord_id, display, epic, verified, auto_join)]"""
        rows = self.db.execute(
            "SELECT discord_id, display, epic, verified, auto_join FROM jq_registered ORDER BY registered_at"
        ).fetchall()
        return [(d, n, e, bool(v), bool(a)) for d, n, e, v, a in rows]

    def registration_for_twitch(self, twitch_id: str) -> tuple[str, bool] | None:
        """Geregistreerde Epic-naam van een Twitch-kijker: via een gekoppeld Discord-account
        (eventueel bevestigd), of anders via !registreer in de chat (niet bevestigd)."""
        row = self.db.execute(
            "SELECT r.epic, r.verified FROM jq_links l JOIN jq_registered r ON r.discord_id = l.discord_id "
            "WHERE l.twitch_id = ?", (twitch_id,),
        ).fetchone()
        if row:
            return row[0], bool(row[1])
        row = self.db.execute("SELECT epic FROM jq_registered_twitch WHERE twitch_id = ?", (twitch_id,)).fetchone()
        return (row[0], False) if row else None

    # ---------- registratie via de Twitch-chat ----------
    def register_twitch(self, twitch_id: str, login: str, epic_text: str) -> str | None:
        epic = clean_epic_name(epic_text)
        if not epic:
            return None
        self.db.execute(
            "INSERT INTO jq_registered_twitch (twitch_id, login, epic, registered_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(twitch_id) DO UPDATE SET login = excluded.login, epic = excluded.epic",
            (twitch_id, login, epic, datetime.now(timezone.utc).isoformat()),
        )
        self.db.commit()
        return epic

    def unregister_twitch(self, twitch_id: str) -> bool:
        cur = self.db.execute("DELETE FROM jq_registered_twitch WHERE twitch_id = ?", (twitch_id,))
        self.db.commit()
        return cur.rowcount > 0

    def twitch_registrations(self) -> list[tuple[str, str, str, bool]]:
        """[(twitch_id, login, epic, auto_join)]"""
        rows = self.db.execute(
            "SELECT twitch_id, login, epic, auto_join FROM jq_registered_twitch ORDER BY registered_at"
        ).fetchall()
        return [(t, lg, e, bool(a)) for t, lg, e, a in rows]

    def set_twitch_auto_join(self, twitch_id: str, value: bool) -> bool:
        cur = self.db.execute("UPDATE jq_registered_twitch SET auto_join = ? WHERE twitch_id = ?",
                              (int(value), twitch_id))
        self.db.commit()
        return cur.rowcount > 0

    def open(self, active_twitch: dict[str, str] | None = None) -> int:
        """Wachtrij openzetten en geregistreerde spelers met 'automatisch meedoen' erin zetten.
        Discord-leden altijd; Twitch-kijkers (zonder Discord) alleen als ze net in de chat actief waren
        (active_twitch: twitch_id -> weergavenaam), zodat er geen plekken naar afwezigen gaan.
        Geeft het aantal dat automatisch is toegevoegd."""
        self.set_open(True)
        added = 0
        for discord_id, display, epic, verified, auto in self.registrations():
            if auto and self.join("discord", str(discord_id), display, epic, verified=verified)[0] == "joined":
                added += 1
        for twitch_id, login, epic, auto in self.twitch_registrations():
            if auto and active_twitch and twitch_id in active_twitch:
                if self.join("twitch", twitch_id, active_twitch[twitch_id], epic)[0] == "joined":
                    added += 1
        return added
