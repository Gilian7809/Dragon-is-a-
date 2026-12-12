"""Twitch-chat: !join-wachtrij in de chat van de streamer.

- Inloggen gaat via Twitch' eigen Device Code-login (python -m fortnite_bot.setup_twitch).
  De bot krijgt alleen: chat lezen, chat sturen en volgers bekijken.
- De chat loopt via Twitch' officiële chatserver (IRC over websocket).
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable

import aiohttp

from .epic import Vault
from .wachtrij import Wachtrij

log = logging.getLogger(__name__)

IRC_URL = "wss://irc-ws.chat.twitch.tv:443"
ID_URL = "https://id.twitch.tv/oauth2"
HELIX_URL = "https://api.twitch.tv/helix"
SCOPES = "chat:read chat:edit moderator:read:followers user:manage:whispers"


class TwitchError(Exception):
    pass


# ---------- tokens ----------
@dataclass
class TwitchToken:
    access: str
    refresh: str
    login: str = ""
    user_id: str = ""


class TokenStore:
    """Bewaart het Twitch-token in data/twitch_token.json (versleuteld als ENCRYPTION_KEY er is)."""

    def __init__(self, path: Path, vault: Vault | None):
        self.path = path
        self.vault = vault

    def load(self) -> TwitchToken | None:
        if not self.path.exists():
            return None
        raw = self.path.read_text("utf-8").strip()
        if raw.startswith("enc:"):
            if not self.vault:
                raise TwitchError("Het Twitch-token is versleuteld, maar ENCRYPTION_KEY ontbreekt.")
            raw = self.vault.decrypt(raw[4:])
        return TwitchToken(**json.loads(raw))

    def save(self, token: TwitchToken) -> None:
        raw = json.dumps(token.__dict__)
        if self.vault:
            raw = "enc:" + self.vault.encrypt(raw)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(raw, "utf-8")


class TwitchAuth:
    def __init__(self, session: aiohttp.ClientSession, client_id: str, store: TokenStore,
                 id_url: str = ID_URL):
        self.session = session
        self.client_id = client_id
        self.store = store
        self.id_url = id_url
        self.token: TwitchToken | None = None

    async def _post(self, path: str, data: dict) -> dict:
        async with self.session.post(f"{self.id_url}/{path}", data=data) as r:
            body = await r.json(content_type=None)
            if r.status >= 400:
                raise TwitchError(body.get("message") or f"HTTP {r.status}")
            return body

    # Device Code-login (alleen in setup_twitch.py)
    async def start_device_login(self) -> dict:
        return await self._post("device", {"client_id": self.client_id, "scopes": SCOPES})

    async def finish_device_login(self, device_code: str, interval: int, expires_in: int) -> TwitchToken:
        deadline = time.monotonic() + expires_in
        while time.monotonic() < deadline:
            await asyncio.sleep(interval)
            try:
                body = await self._post("token", {
                    "client_id": self.client_id, "scopes": SCOPES, "device_code": device_code,
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                })
            except TwitchError as e:
                if "pending" in str(e).lower():
                    continue
                raise
            token = TwitchToken(body["access_token"], body["refresh_token"])
            await self.validate(token)
            self.store.save(token)
            self.token = token
            return token
        raise TwitchError("De inlogcode is verlopen. Start opnieuw.")

    async def validate(self, token: TwitchToken) -> bool:
        async with self.session.get(f"{self.id_url}/validate",
                                    headers={"Authorization": f"OAuth {token.access}"}) as r:
            if r.status != 200:
                return False
            body = await r.json(content_type=None)
            token.login, token.user_id = body.get("login", ""), body.get("user_id", "")
            return True

    async def refresh(self) -> TwitchToken:
        assert self.token
        body = await self._post("token", {
            "client_id": self.client_id, "grant_type": "refresh_token", "refresh_token": self.token.refresh,
        })
        self.token = TwitchToken(body["access_token"], body.get("refresh_token", self.token.refresh),
                                 self.token.login, self.token.user_id)
        self.store.save(self.token)
        return self.token

    async def get(self) -> TwitchToken:
        """Een geldig token (vernieuwt het als het verlopen is)."""
        if self.token is None:
            self.token = self.store.load()
            if self.token is None:
                raise TwitchError("Nog niet ingelogd bij Twitch: draai python -m fortnite_bot.setup_twitch")
        if not await self.validate(self.token):
            await self.refresh()
            if not await self.validate(self.token):
                raise TwitchError("Twitch-login is niet meer geldig: draai setup_twitch opnieuw.")
        return self.token


# ---------- Helix (volgers, accountleeftijd) ----------
class Helix:
    def __init__(self, session: aiohttp.ClientSession, auth: TwitchAuth, url: str = HELIX_URL):
        self.session = session
        self.auth = auth
        self.url = url
        self.follow_check_ok = True  # uit als het token geen moderator is
        self._cache: dict[tuple[str, str], tuple[float, object]] = {}

    async def _get(self, path: str, params: dict) -> dict:
        token = await self.auth.get()
        headers = {"Client-Id": self.auth.client_id, "Authorization": f"Bearer {token.access}"}
        async with self.session.get(f"{self.url}/{path}", params=params, headers=headers) as r:
            if r.status == 401:
                await self.auth.refresh()
                raise TwitchError("401")
            if r.status >= 400:
                raise TwitchError(f"HTTP {r.status}")
            return await r.json(content_type=None)

    async def _cached(self, key: tuple[str, str], fn: Callable[[], Awaitable[object]],
                      cache_none: bool = True) -> object:
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < 600:
            return hit[1]
        value = await fn()
        if value is not None or cache_none:
            self._cache[key] = (time.monotonic(), value)
        return value

    async def whisper(self, to_user_id: str, message: str) -> None:
        """Fluisterbericht van het bot-account. Vereist een geverifieerd telefoonnummer op dat account;
        Twitch staat maar een beperkt aantal nieuwe ontvangers per dag toe."""
        token = await self.auth.get()
        headers = {"Client-Id": self.auth.client_id, "Authorization": f"Bearer {token.access}"}
        async with self.session.post(
            f"{self.url}/whispers", params={"from_user_id": token.user_id, "to_user_id": to_user_id},
            json={"message": message}, headers=headers,
        ) as r:
            if r.status not in (200, 204):
                body = await r.text()
                raise TwitchError(f"HTTP {r.status}: {body[:200]}")

    async def user_id(self, login: str) -> str | None:
        async def fn():
            data = (await self._get("users", {"login": login})).get("data") or []
            return data[0]["id"] if data else None
        return await self._cached(("login", login.lower()), fn)  # type: ignore[return-value]

    async def account_created(self, user_id: str) -> datetime | None:
        async def fn():
            data = (await self._get("users", {"id": user_id})).get("data") or []
            return _parse(data[0].get("created_at")) if data else None
        return await self._cached(("created", user_id), fn)  # type: ignore[return-value]

    async def followed_at(self, broadcaster_id: str, user_id: str) -> datetime | None:
        """Sinds wanneer iemand volgt (None = volgt niet). Vereist dat de bot moderator is."""
        async def fn():
            data = (await self._get("channels/followers",
                                    {"broadcaster_id": broadcaster_id, "user_id": user_id})).get("data") or []
            return _parse(data[0].get("followed_at")) if data else None
        # "Volgt niet" niet onthouden: wie net gaat volgen, kan het meteen opnieuw proberen
        return await self._cached(("follow", user_id), fn, cache_none=False)  # type: ignore[return-value]


def _parse(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


# ---------- IRC ----------
@dataclass
class ChatMessage:
    tags: dict[str, str]
    login: str
    channel: str
    text: str

    @property
    def user_id(self) -> str:
        return self.tags.get("user-id", self.login)

    @property
    def display(self) -> str:
        return self.tags.get("display-name") or self.login

    @property
    def badges(self) -> set[str]:
        return {b.split("/")[0] for b in self.tags.get("badges", "").split(",") if b}

    @property
    def is_mod(self) -> bool:
        return bool({"broadcaster", "moderator"} & self.badges) or self.tags.get("mod") == "1"

    @property
    def is_sub(self) -> bool:
        return self.tags.get("subscriber") == "1" or bool({"subscriber", "founder"} & self.badges)


def _unescape(v: str) -> str:
    return (v.replace("\\s", " ").replace("\\:", ";").replace("\\r", "\r")
             .replace("\\n", "\n").replace("\\\\", "\\"))


def parse_line(line: str) -> tuple[dict[str, str], str, str, list[str]]:
    """IRC-regel -> (tags, prefix, command, params). De laatste param mag spaties bevatten."""
    tags: dict[str, str] = {}
    if line.startswith("@"):
        raw, line = line[1:].split(" ", 1)
        for part in raw.split(";"):
            k, _, v = part.partition("=")
            tags[k] = _unescape(v)
    prefix = ""
    if line.startswith(":"):
        prefix, line = line[1:].split(" ", 1)
    trailing = None
    if " :" in line:
        line, trailing = line.split(" :", 1)
    parts = line.split()
    command, params = parts[0], parts[1:]
    if trailing is not None:
        params.append(trailing)
    return tags, prefix, command, params


class ChatClient:
    """Verbindt met de chat van één kanaal, leest berichten en stuurt (rustig) antwoorden."""

    def __init__(self, session: aiohttp.ClientSession, auth: TwitchAuth, channel: str,
                 on_message: Callable[[ChatMessage], Awaitable[None]], url: str = IRC_URL):
        self.session = session
        self.auth = auth
        self.channel = channel.lower().lstrip("#")
        self.on_message = on_message
        self.url = url
        self._out: asyncio.Queue[str] = asyncio.Queue(maxsize=30)
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self.connected = asyncio.Event()

    def say(self, text: str) -> None:
        """Bericht in de chat (max. ~1 per 1,6 s; bij drukte worden extra berichten overgeslagen)."""
        for chunk in _split(text, 480):
            try:
                self._out.put_nowait(chunk)
            except asyncio.QueueFull:
                log.info("Twitch: chat te druk, bericht overgeslagen")

    async def run(self) -> None:
        backoff = 2
        while True:
            try:
                await self._session_once()
                backoff = 2
            except asyncio.CancelledError:
                raise
            except TwitchError as e:
                log.error("Twitch: %s", e)
                backoff = 300  # inlogprobleem: niet blijven proberen
            except (aiohttp.ClientError, OSError, TimeoutError) as e:
                log.warning("Twitch: verbinding weg (%r), opnieuw over %s s", e, backoff)
            self.connected.clear()
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 300)

    async def _session_once(self) -> None:
        token = await self.auth.get()
        async with self.session.ws_connect(self.url, heartbeat=60) as ws:
            self._ws = ws
            await ws.send_str("CAP REQ :twitch.tv/tags twitch.tv/commands")
            await ws.send_str(f"PASS oauth:{token.access}")
            await ws.send_str(f"NICK {token.login}")
            await ws.send_str(f"JOIN #{self.channel}")
            sender = asyncio.create_task(self._sender(ws))
            try:
                async for msg in ws:
                    if msg.type != aiohttp.WSMsgType.TEXT:
                        break
                    for line in msg.data.split("\r\n"):
                        if line:
                            await self._handle(ws, line)
            finally:
                sender.cancel()
                self._ws = None

    async def _handle(self, ws, line: str) -> None:
        tags, prefix, command, params = parse_line(line)
        if command == "PING":
            await ws.send_str("PONG :" + (params[-1] if params else "tmi.twitch.tv"))
        elif command == "JOIN":
            if not self.connected.is_set():
                log.info("Twitch: verbonden met #%s", self.channel)
            self.connected.set()
        elif command == "NOTICE" and params and "authentication failed" in params[-1].lower():
            await self.auth.refresh()
            raise TwitchError("Inloggen bij de chat mislukt, token vernieuwd")
        elif command == "RECONNECT":
            await ws.close()
        elif command == "PRIVMSG" and len(params) >= 2:
            login = prefix.split("!", 1)[0]
            try:
                await self.on_message(ChatMessage(tags, login, params[0].lstrip("#"), params[1]))
            except Exception:
                log.exception("Twitch: fout bij verwerken van bericht")

    async def _sender(self, ws) -> None:
        while True:
            text = await self._out.get()
            await ws.send_str(f"PRIVMSG #{self.channel} :{text}")
            await asyncio.sleep(1.6)  # Twitch staat ~20 berichten per 30 s toe


def _split(text: str, size: int) -> list[str]:
    """Lange berichten splitsen op komma's/spaties."""
    out, cur = [], ""
    for word in text.split(" "):
        if len(cur) + len(word) + 1 > size and cur:
            out.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}".strip()
    if cur:
        out.append(cur)
    return out


# ---------- !join-commando's ----------
@dataclass
class JoinRules:
    min_follow_days: int = 0
    min_account_days: int = 0
    subs_only: bool = False


class TwitchJoinBot:
    """Verwerkt !join en de commando's voor moderators."""

    def __init__(self, wachtrij: Wachtrij, helix: Helix | None, channel: str, rules: JoinRules,
                 on_pick: Callable[[list], Awaitable[None]] | None = None,
                 on_link: Callable[[ChatMessage, str], Awaitable[str]] | None = None):
        self.wachtrij = wachtrij
        self.helix = helix
        self.channel = channel.lower().lstrip("#")
        self.rules = rules
        self.on_pick = on_pick
        self.on_link = on_link
        self.chat: ChatClient | None = None
        self.broadcaster_id: str | None = None
        self._joined_since = 0
        self.last_seen: dict[str, tuple[float, str]] = {}  # twitch_id -> (tijd, naam): wie kijkt er nu

    def active_viewers(self, minutes: int = 30) -> dict[str, str]:
        """Wie de afgelopen tijd iets in de chat heeft gezegd (twitch_id -> naam)."""
        limit = time.monotonic() - minutes * 60
        return {uid: name for uid, (t, name) in self.last_seen.items() if t >= limit}

    def say(self, text: str) -> None:
        if self.chat:
            self.chat.say(text)

    async def summary_loop(self) -> None:
        """Niet op elke !join antwoorden (spam), maar elke 20 s een samenvatting."""
        while True:
            await asyncio.sleep(20)
            if self._joined_since:
                n, self._joined_since = self._joined_since, 0
                self.say(f"✅ {n} nieuwe aanmelding(en). {self.wachtrij.size()} in de wachtrij. "
                         "Meedoen? Typ !join JouwEpicNaam")

    async def check_rules(self, m: ChatMessage) -> str | None:
        """Foutmelding, of None als iemand mag meedoen."""
        if m.is_mod:
            return None
        if self.rules.subs_only and not m.is_sub:
            return "alleen subs kunnen nu meedoen."
        if not self.helix:
            return None
        now = datetime.now(timezone.utc)
        try:
            if self.rules.min_account_days:
                created = await self.helix.account_created(m.user_id)
                if created and (now - created).days < self.rules.min_account_days:
                    return f"je Twitch-account moet minstens {self.rules.min_account_days} dagen oud zijn."
            if self.rules.min_follow_days and self.helix.follow_check_ok:
                if self.broadcaster_id is None:
                    self.broadcaster_id = await self.helix.user_id(self.channel)
                if self.broadcaster_id:
                    since = await self.helix.followed_at(self.broadcaster_id, m.user_id)
                    if since is None:
                        return "volg het kanaal eerst om mee te doen."
                    if (now - since).days < self.rules.min_follow_days:
                        return f"je moet minstens {self.rules.min_follow_days} dagen volgen om mee te doen."
        except TwitchError as e:
            if "403" in str(e):
                log.warning("Twitch: volgers bekijken mag niet (is het bot-account moderator?). Volgcheck staat uit.")
                self.helix.follow_check_ok = False
            else:
                log.info("Twitch: controle mislukt (%s), aanmelding toegestaan", e)
        except (aiohttp.ClientError, TimeoutError) as e:
            log.info("Twitch: controle mislukt (%r), aanmelding toegestaan", e)
        return None

    async def on_message(self, m: ChatMessage) -> None:
        self.last_seen[m.user_id] = (time.monotonic(), m.display)
        text = m.text.strip()
        if not text.startswith("!"):
            return
        cmd, _, rest = text.partition(" ")
        cmd = cmd.lower()
        rest = rest.strip()
        q = self.wachtrij

        if cmd == "!join":
            reg = q.registration_for_twitch(m.user_id)
            if not rest and not reg:
                self.say(f"@{m.display} typ !join JouwEpicNaam")
                return
            if not q.is_open:
                self.say(f"@{m.display} de wachtrij is nu dicht.")
                return
            problem = await self.check_rules(m)
            if problem:
                self.say(f"@{m.display} {problem}")
                return
            # Geregistreerd via Discord? Dan die (eventueel geverifieerde) naam gebruiken
            if reg and (not rest or rest.lower() == reg[0].lower()):
                name, verified = reg
            else:
                name, verified = rest, False
            result, epic = q.join("twitch", m.user_id, m.display, name, sub=m.is_sub, verified=verified)
            reply = {
                "invalid": "dat is geen geldige Epic-naam (3-16 tekens).",
                "unverified": "alleen geregistreerde spelers met een bevestigde Epic-naam kunnen meedoen. "
                              "Registreer je in onze Discord met /customs registreren.",
                "blocked": "je kunt niet meedoen.",
                "cooldown": "je hebt net gespeeld. Geef anderen ook een kans, de volgende keer weer!",
                "taken": "die Epic-naam staat al in de wachtrij.",
                "full": "de wachtrij is vol.",
                "updated": f"je Epic-naam is aangepast naar {epic}.",
                "closed": "de wachtrij is nu dicht.",
            }.get(result)
            if result == "joined":
                self._joined_since += 1
            elif reply:
                self.say(f"@{m.display} {reply}")
        elif cmd in ("!registreer", "!register"):
            if not rest:
                self.say(f"@{m.display} typ !registreer JouwEpicNaam. Dan sta je bij elke customs automatisch "
                         "in de wachtrij (als je in de chat actief bent).")
                return
            problem = await self.check_rules(m)
            if problem:
                self.say(f"@{m.display} {problem}")
                return
            epic = q.register_twitch(m.user_id, m.login, rest)
            if not epic:
                self.say(f"@{m.display} dat is geen geldige Epic-naam (3-16 tekens).")
                return
            self.say(f"@{m.display} geregistreerd als {epic}! Gaat de wachtrij open, dan sta je er automatisch in "
                     "zolang je in de chat actief bent. Of typ gewoon !join.")
            if q.is_open:
                q.join("twitch", m.user_id, m.display, epic, sub=m.is_sub)
        elif cmd in ("!uitschrijven", "!unregister"):
            if q.unregister_twitch(m.user_id):
                q.leave("twitch", m.user_id)
                self.say(f"@{m.display} je registratie is verwijderd.")
        elif cmd == "!registratie":
            reg = q.registration_for_twitch(m.user_id)
            if reg:
                self.say(f"@{m.display} je bent geregistreerd als {reg[0]}{' (bevestigd)' if reg[1] else ''}.")
            else:
                self.say(f"@{m.display} je bent niet geregistreerd. Typ !registreer JouwEpicNaam")
        elif cmd == "!koppel" and self.on_link:
            reply = await self.on_link(m, rest)
            self.say(f"@{m.display} {reply}")
        elif cmd in ("!leave", "!uit"):
            if q.leave("twitch", m.user_id):
                self.say(f"@{m.display} je bent uit de wachtrij.")
        elif cmd in ("!plek", "!wachtrij", "!queue"):
            e = q.get("twitch", m.user_id)
            status = "open" if q.is_open else "dicht"
            if e:
                self.say(f"@{m.display} je staat erin als {e.epic}. {q.size()} in de wachtrij (gekozen wordt willekeurig).")
            else:
                self.say(f"De wachtrij is {status}, {q.size()} aanmeldingen. Meedoen: !join JouwEpicNaam")
        elif m.is_mod:
            await self.mod_command(m, cmd, rest)

    async def mod_command(self, m: ChatMessage, cmd: str, rest: str) -> None:
        q = self.wachtrij
        if cmd == "!open":
            auto = q.open(self.active_viewers())
            extra = f" ({auto} geregistreerde spelers staan er al in)" if auto else ""
            self.say(f"🎮 De wachtrij is open!{extra} Meedoen: !join JouwEpicNaam")
        elif cmd in ("!dicht", "!close"):
            q.set_open(False)
            self.say(f"🔒 De wachtrij is dicht. {q.size()} aanmeldingen.")
        elif cmd in ("!kies", "!pick"):
            n = int(rest) if rest.isdigit() else 1
            chosen = q.pick(min(n, 100))
            if not chosen:
                self.say("De wachtrij is leeg.")
                return
            self.say(f"🎉 Gekozen ({len(chosen)}): " + ", ".join(e.mention for e in chosen)
                     + ". De custom key staat in je Discord-DM of Twitch-fluisterberichten (whispers).")
            if self.on_pick:
                await self.on_pick(chosen)
        elif cmd == "!nieuwestream":
            q.new_session()
            self.say("🔄 Nieuwe stream: iedereen heeft weer evenveel kans om gekozen te worden.")
        elif cmd in ("!leeg", "!clear"):
            n = q.clear()
            self.say(f"Wachtrij leeggemaakt ({n} weg).")
        elif cmd in ("!blokkeer", "!jqban") and rest:
            q.block("twitch", rest)
            self.say(f"{rest.lstrip('@')} kan niet meer meedoen.")
        elif cmd in ("!deblokkeer", "!jqunban") and rest:
            q.unblock("twitch", rest)
            self.say(f"{rest.lstrip('@')} kan weer meedoen.")
