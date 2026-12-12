"""SQLite-opslag voor lockers en waargenomen shopprijzen."""
from __future__ import annotations

import json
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
CREATE TABLE IF NOT EXISTS epic_links (
    user_id      INTEGER NOT NULL,
    account_id   TEXT NOT NULL,
    display_name TEXT NOT NULL,
    device_id    TEXT NOT NULL,
    secret_enc   TEXT NOT NULL,
    linked_at    TEXT NOT NULL,
    is_main      INTEGER NOT NULL DEFAULT 0,  -- hoofdaccount: gebruikt voor /locker, /stw, creator code
    PRIMARY KEY (user_id, account_id)
);
CREATE TABLE IF NOT EXISTS premium (
    user_id    INTEGER PRIMARY KEY,
    until      TEXT,              -- NULL = voor altijd
    granted_by INTEGER NOT NULL,
    granted_at TEXT NOT NULL,
    note       TEXT
);
CREATE TABLE IF NOT EXISTS account_stats (
    user_id    INTEGER PRIMARY KEY,
    data       TEXT NOT NULL,      -- JSON
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sac_watch (
    user_id    INTEGER PRIMARY KEY,
    seen       TEXT NOT NULL DEFAULT '[]',  -- JSON-lijst van al geziene aankoop-ID's
    baseline   INTEGER NOT NULL DEFAULT 0,  -- 1 zodra de bestaande aankopen zijn ingelezen
    total      INTEGER NOT NULL DEFAULT 0,  -- V-bucks uitgegeven met de code (via de bot gezien)
    created_at TEXT NOT NULL,
    enabled      INTEGER NOT NULL DEFAULT 1,  -- 0 = afgemeld (punten blijven bewaard)
    points_spent INTEGER NOT NULL DEFAULT 0,  -- ingewisselde punten
    points_bonus INTEGER NOT NULL DEFAULT 0   -- handmatig door de eigenaar gegeven/afgepakt
);
CREATE TABLE IF NOT EXISTS sac_purchases (
    user_id      INTEGER NOT NULL,
    purchase_id  TEXT NOT NULL,
    vbucks       INTEGER NOT NULL,
    purchased_at TEXT,              -- ISO-tijd van de aankoop (kan ontbreken)
    refunded_at  TEXT,              -- gezet zodra de bot ziet dat hij is teruggestuurd
    PRIMARY KEY (user_id, purchase_id)
);
CREATE TABLE IF NOT EXISTS jq_entries (       -- !join-wachtrij
    platform  TEXT NOT NULL,                     -- 'twitch' of 'discord'
    user_id   TEXT NOT NULL,
    display   TEXT NOT NULL,
    epic      TEXT NOT NULL,
    sub       INTEGER NOT NULL DEFAULT 0,
    joined_at TEXT NOT NULL,
    verified  INTEGER NOT NULL DEFAULT 0,        -- Epic-naam bevestigd via een Epic-koppeling
    PRIMARY KEY (platform, user_id)
);
CREATE TABLE IF NOT EXISTS jq_registered (     -- vaste registratie voor de customs (zoals bij Yunite)
    discord_id    INTEGER PRIMARY KEY,
    display       TEXT NOT NULL,
    epic          TEXT NOT NULL,
    verified      INTEGER NOT NULL DEFAULT 0,
    auto_join     INTEGER NOT NULL DEFAULT 1,    -- automatisch in de wachtrij als die opengaat
    registered_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jq_blocked (
    kind     TEXT NOT NULL,                      -- 'twitch', 'discord' of 'epic'
    value    TEXT NOT NULL,                      -- naam/ID in kleine letters
    added_at TEXT NOT NULL,
    PRIMARY KEY (kind, value)
);
CREATE TABLE IF NOT EXISTS jq_links (         -- Twitch-account gekoppeld aan Discord (voor key per DM)
    twitch_id    TEXT PRIMARY KEY,
    twitch_login TEXT NOT NULL,
    discord_id   INTEGER NOT NULL,
    linked_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jq_registered_twitch (  -- registratie via de Twitch-chat (zonder Discord)
    twitch_id     TEXT PRIMARY KEY,
    login         TEXT NOT NULL,
    epic          TEXT NOT NULL,
    auto_join     INTEGER NOT NULL DEFAULT 1,
    registered_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jq_games (         -- hoe vaak iemand deze stream al gekozen is
    session  TEXT NOT NULL,
    platform TEXT NOT NULL,
    user_id  TEXT NOT NULL,
    games    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (session, platform, user_id)
);
CREATE TABLE IF NOT EXISTS jq_played (
    platform TEXT NOT NULL,
    user_id  TEXT NOT NULL,
    round    INTEGER NOT NULL,                   -- in welke ronde iemand het laatst gekozen is
    PRIMARY KEY (platform, user_id)
);
CREATE TABLE IF NOT EXISTS wishlist (
    user_id     INTEGER NOT NULL,
    cosmetic_id TEXT    NOT NULL,
    added_at    TEXT    NOT NULL,
    PRIMARY KEY (user_id, cosmetic_id)
);
CREATE TABLE IF NOT EXISTS wishlist_settings (
    user_id INTEGER PRIMARY KEY,
    notify  INTEGER NOT NULL DEFAULT 1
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
        self._migrate()
        self.db.commit()

    def _migrate(self) -> None:
        """Databases van een oudere versie bijwerken."""
        # Oude tabel (één account per gebruiker) overzetten naar epic_links
        old = self.db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='epic_accounts'"
        ).fetchone()
        if old:
            self.db.execute(
                "INSERT OR IGNORE INTO epic_links "
                "SELECT user_id, account_id, display_name, device_id, secret_enc, linked_at, 1 FROM epic_accounts"
            )
            self.db.execute("DROP TABLE epic_accounts")
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(jq_entries)")}
        if "verified" not in cols:
            self.db.execute("ALTER TABLE jq_entries ADD COLUMN verified INTEGER NOT NULL DEFAULT 0")
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(sac_watch)")}
        for name in ("enabled", "points_spent", "points_bonus"):
            if name not in cols:
                default = 1 if name == "enabled" else 0
                self.db.execute(f"ALTER TABLE sac_watch ADD COLUMN {name} INTEGER NOT NULL DEFAULT {default}")

    # ---- locker ----
    def add_items(self, user_id: int, cosmetic_ids: list[str]) -> int:
        now = datetime.now(timezone.utc).isoformat()
        cur = self.db.executemany(
            "INSERT OR IGNORE INTO locker (user_id, cosmetic_id, added_at) VALUES (?, ?, ?)",
            [(user_id, cid, now) for cid in cosmetic_ids],
        )
        self.db.commit()
        return cur.rowcount

    def replace_locker(self, user_id: int, cosmetic_ids: list[str]) -> int:
        self.db.execute("DELETE FROM locker WHERE user_id = ?", (user_id,))
        return self.add_items(user_id, cosmetic_ids)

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

    def set_account_stats(self, user_id: int, data: dict) -> None:
        self.db.execute(
            "INSERT INTO account_stats VALUES (?, ?, ?) ON CONFLICT(user_id) DO UPDATE SET "
            "data=excluded.data, updated_at=excluded.updated_at",
            (user_id, json.dumps(data), datetime.now(timezone.utc).isoformat()),
        )
        self.db.commit()

    def get_account_stats(self, user_id: int) -> tuple[dict, datetime] | None:
        row = self.db.execute(
            "SELECT data, updated_at FROM account_stats WHERE user_id = ?", (user_id,)
        ).fetchone()
        return (json.loads(row[0]), datetime.fromisoformat(row[1])) if row else None

    # ---- verlanglijstjes ----
    def wishlist_add(self, user_id: int, cosmetic_id: str) -> bool:
        cur = self.db.execute(
            "INSERT OR IGNORE INTO wishlist VALUES (?, ?, ?)",
            (user_id, cosmetic_id, datetime.now(timezone.utc).isoformat()),
        )
        self.db.commit()
        return cur.rowcount > 0

    def wishlist_remove(self, user_id: int, cosmetic_id: str) -> bool:
        cur = self.db.execute(
            "DELETE FROM wishlist WHERE user_id = ? AND cosmetic_id = ?", (user_id, cosmetic_id)
        )
        self.db.commit()
        return cur.rowcount > 0

    def wishlist_get(self, user_id: int) -> list[str]:
        rows = self.db.execute(
            "SELECT cosmetic_id FROM wishlist WHERE user_id = ? ORDER BY added_at", (user_id,)
        ).fetchall()
        return [r[0] for r in rows]

    def wishlist_watchers(self, cosmetic_ids: list[str]) -> dict[int, list[str]]:
        """Per gebruiker (met meldingen aan) welke van deze items op zijn lijst staan."""
        if not cosmetic_ids:
            return {}
        marks = ",".join("?" * len(cosmetic_ids))
        rows = self.db.execute(
            f"SELECT w.user_id, w.cosmetic_id FROM wishlist w "
            f"LEFT JOIN wishlist_settings s ON s.user_id = w.user_id "
            f"WHERE w.cosmetic_id IN ({marks}) AND COALESCE(s.notify, 1) = 1 "
            f"ORDER BY w.user_id, w.added_at",
            cosmetic_ids,
        ).fetchall()
        out: dict[int, list[str]] = {}
        for uid, cid in rows:
            out.setdefault(uid, []).append(cid)
        return out

    def wishlist_set_notify(self, user_id: int, on: bool) -> None:
        self.db.execute(
            "INSERT INTO wishlist_settings VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET notify = excluded.notify",
            (user_id, int(on)),
        )
        self.db.commit()

    def wishlist_notify(self, user_id: int) -> bool:
        row = self.db.execute("SELECT notify FROM wishlist_settings WHERE user_id = ?", (user_id,)).fetchone()
        return bool(row[0]) if row else True

    # ---- Support-A-Creator ----
    def sac_enable(self, user_id: int) -> bool:
        """Aanmelden (of opnieuw aanmelden: punten en totaal blijven staan)."""
        existed = self.db.execute("SELECT enabled FROM sac_watch WHERE user_id = ?", (user_id,)).fetchone()
        if existed:
            self.db.execute("UPDATE sac_watch SET enabled = 1, baseline = 0 WHERE user_id = ?", (user_id,))
        else:
            self.db.execute(
                "INSERT INTO sac_watch (user_id, created_at) VALUES (?, ?)",
                (user_id, datetime.now(timezone.utc).isoformat()),
            )
        self.db.commit()
        return not existed or not existed[0]

    def sac_disable(self, user_id: int) -> bool:
        """Afmelden: de bot kijkt niet meer mee, maar punten en totaal blijven bewaard."""
        cur = self.db.execute("UPDATE sac_watch SET enabled = 0 WHERE user_id = ? AND enabled = 1", (user_id,))
        self.db.commit()
        return cur.rowcount > 0

    def sac_users(self) -> list[int]:
        return [r[0] for r in self.db.execute("SELECT user_id FROM sac_watch WHERE enabled = 1").fetchall()]

    def sac_get(self, user_id: int) -> tuple[list[str], bool, int] | None:
        """(geziene aankoop-ID's, baseline gedaan, totaal V-bucks) of None als niet aangemeld."""
        row = self.db.execute(
            "SELECT seen, baseline, total FROM sac_watch WHERE user_id = ? AND enabled = 1", (user_id,)
        ).fetchone()
        return (json.loads(row[0]), bool(row[1]), row[2]) if row else None

    def sac_points(self, user_id: int, per_point: int) -> tuple[int, int]:
        """(totaal uitgegeven V-bucks, puntensaldo). Ook als iemand afgemeld is."""
        row = self.db.execute(
            "SELECT total, points_bonus, points_spent FROM sac_watch WHERE user_id = ?", (user_id,)
        ).fetchone()
        if not row:
            return 0, 0
        total, bonus, spent = row
        # Kan negatief worden als iemand punten uitgaf en daarna een aankoop terugstuurde
        return total, total // per_point + bonus - spent

    def sac_spend_points(self, user_id: int, amount: int, per_point: int) -> bool:
        """Punten afschrijven als het saldo genoeg is (in één keer, dus niet dubbel uit te geven)."""
        cur = self.db.execute(
            "UPDATE sac_watch SET points_spent = points_spent + ? "
            "WHERE user_id = ? AND total / ? + points_bonus - points_spent >= ?",
            (amount, user_id, per_point, amount),
        )
        self.db.commit()
        return cur.rowcount > 0

    def sac_add_bonus(self, user_id: int, amount: int) -> None:
        """Eigenaar geeft (of met een negatief getal: pakt) punten."""
        self.db.execute(
            "INSERT INTO sac_watch (user_id, created_at, enabled) VALUES (?, ?, 0) ON CONFLICT(user_id) DO NOTHING",
            (user_id, datetime.now(timezone.utc).isoformat()),
        )
        self.db.execute("UPDATE sac_watch SET points_bonus = points_bonus + ? WHERE user_id = ?", (amount, user_id))
        self.db.commit()

    def sac_update(self, user_id: int, seen: list[str], add_total: int = 0) -> None:
        self.db.execute(
            "UPDATE sac_watch SET seen = ?, baseline = 1, total = total + ? WHERE user_id = ?",
            (json.dumps(seen[-500:]), add_total, user_id),
        )
        self.db.commit()

    def sac_count_purchase(self, user_id: int, purchase_id: str, vbucks: int,
                           purchased_at: datetime | None) -> bool:
        """Aankoop optellen bij het totaal. False als hij al geteld was (nooit dubbel)."""
        cur = self.db.execute(
            "INSERT OR IGNORE INTO sac_purchases (user_id, purchase_id, vbucks, purchased_at) VALUES (?, ?, ?, ?)",
            (user_id, purchase_id, vbucks, purchased_at.isoformat() if purchased_at else None),
        )
        if cur.rowcount:
            self.db.execute("UPDATE sac_watch SET total = total + ? WHERE user_id = ?", (vbucks, user_id))
        self.db.commit()
        return cur.rowcount > 0

    def sac_counted(self, user_id: int, since: datetime) -> list[tuple[str, int, datetime | None]]:
        """Getelde, nog niet teruggestuurde aankopen sinds `since`: (id, V-bucks, datum)."""
        rows = self.db.execute(
            "SELECT purchase_id, vbucks, purchased_at FROM sac_purchases "
            "WHERE user_id = ? AND refunded_at IS NULL AND (purchased_at IS NULL OR purchased_at >= ?)",
            (user_id, since.isoformat()),
        ).fetchall()
        return [(pid, vb, datetime.fromisoformat(at) if at else None) for pid, vb, at in rows]

    def sac_refund(self, user_id: int, purchase_id: str) -> int:
        """Aankoop als teruggestuurd markeren en van het totaal aftrekken. Geeft de V-bucks terug (0 = al gedaan)."""
        row = self.db.execute(
            "SELECT vbucks FROM sac_purchases WHERE user_id = ? AND purchase_id = ? AND refunded_at IS NULL",
            (user_id, purchase_id),
        ).fetchone()
        if not row:
            return 0
        self.db.execute(
            "UPDATE sac_purchases SET refunded_at = ? WHERE user_id = ? AND purchase_id = ?",
            (datetime.now(timezone.utc).isoformat(), user_id, purchase_id),
        )
        self.db.execute("UPDATE sac_watch SET total = MAX(0, total - ?) WHERE user_id = ?", (row[0], user_id))
        self.db.commit()
        return row[0]

    def sac_top(self, limit: int = 10) -> list[tuple[int, int]]:
        return self.db.execute(
            "SELECT user_id, total FROM sac_watch WHERE total > 0 ORDER BY total DESC LIMIT ?", (limit,)
        ).fetchall()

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

    # ---- Epic-koppelingen ----
    def link_epic(self, user_id: int, account_id: str, display_name: str,
                  device_id: str, secret_enc: str) -> None:
        """Account toevoegen (of bijwerken). Het eerste account wordt het hoofdaccount."""
        has_main = self.db.execute(
            "SELECT 1 FROM epic_links WHERE user_id = ? AND is_main = 1 AND account_id != ?", (user_id, account_id)
        ).fetchone()
        self.db.execute(
            "INSERT INTO epic_links VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(user_id, account_id) DO UPDATE SET "
            "display_name=excluded.display_name, device_id=excluded.device_id, "
            "secret_enc=excluded.secret_enc, linked_at=excluded.linked_at",
            (user_id, account_id, display_name, device_id, secret_enc,
             datetime.now(timezone.utc).isoformat(), 0 if has_main else 1),
        )
        if not has_main:
            self.db.execute("UPDATE epic_links SET is_main = (account_id = ?) WHERE user_id = ?", (account_id, user_id))
        self.db.commit()

    def get_epic(self, user_id: int) -> tuple[str, str, str, str] | None:
        """Hoofdaccount: (account_id, display_name, device_id, secret_enc) of None."""
        return self.db.execute(
            "SELECT account_id, display_name, device_id, secret_enc FROM epic_links "
            "WHERE user_id = ? ORDER BY is_main DESC, linked_at LIMIT 1",
            (user_id,),
        ).fetchone()

    def list_epic(self, user_id: int) -> list[tuple[str, str, str, str, bool]]:
        """Alle gekoppelde accounts: (account_id, display_name, device_id, secret_enc, is_main)."""
        rows = self.db.execute(
            "SELECT account_id, display_name, device_id, secret_enc, is_main FROM epic_links "
            "WHERE user_id = ? ORDER BY is_main DESC, linked_at",
            (user_id,),
        ).fetchall()
        return [(a, n, d, sec, bool(m)) for a, n, d, sec, m in rows]

    def unlink_epic(self, user_id: int, account_id: str | None = None) -> bool:
        """Eén account (of zonder account_id: alle accounts) ontkoppelen."""
        if account_id is None:
            cur = self.db.execute("DELETE FROM epic_links WHERE user_id = ?", (user_id,))
        else:
            cur = self.db.execute(
                "DELETE FROM epic_links WHERE user_id = ? AND account_id = ?", (user_id, account_id)
            )
        # Hoofdaccount weg? Dan wordt het oudste overgebleven account het hoofdaccount
        if not self.db.execute("SELECT 1 FROM epic_links WHERE user_id = ? AND is_main = 1", (user_id,)).fetchone():
            self.db.execute(
                "UPDATE epic_links SET is_main = 1 WHERE rowid = "
                "(SELECT rowid FROM epic_links WHERE user_id = ? ORDER BY linked_at LIMIT 1)",
                (user_id,),
            )
        self.db.commit()
        return cur.rowcount > 0

    def set_main_epic(self, user_id: int, account_id: str) -> bool:
        if not self.db.execute(
            "SELECT 1 FROM epic_links WHERE user_id = ? AND account_id = ?", (user_id, account_id)
        ).fetchone():
            return False
        self.db.execute("UPDATE epic_links SET is_main = (account_id = ?) WHERE user_id = ?", (account_id, user_id))
        self.db.commit()
        return True

    # ---- premium ----
    def grant_premium(self, user_id: int, until: datetime | None, granted_by: int,
                      note: str | None = None) -> None:
        self.db.execute(
            "INSERT INTO premium VALUES (?, ?, ?, ?, ?) ON CONFLICT(user_id) DO UPDATE SET "
            "until=excluded.until, granted_by=excluded.granted_by, granted_at=excluded.granted_at, "
            "note=excluded.note",
            (user_id, until.isoformat() if until else None, granted_by,
             datetime.now(timezone.utc).isoformat(), note),
        )
        self.db.commit()


    def revoke_premium(self, user_id: int) -> bool:
        cur = self.db.execute("DELETE FROM premium WHERE user_id = ?", (user_id,))
        self.db.commit()
        return cur.rowcount > 0


    def premium_until(self, user_id: int) -> tuple[bool, datetime | None]:
        """(heeft premium, einddatum of None voor altijd)."""
        row = self.db.execute("SELECT until FROM premium WHERE user_id = ?", (user_id,)).fetchone()
        if row is None:
            return False, None
        if row[0] is None:
            return True, None
        until = datetime.fromisoformat(row[0])
        return until > datetime.now(timezone.utc), until


    def list_premium(self) -> list[tuple[int, datetime | None, str | None]]:
        rows = self.db.execute("SELECT user_id, until, note FROM premium ORDER BY granted_at").fetchall()
        return [(u, datetime.fromisoformat(t) if t else None, n) for u, t, n in rows]

