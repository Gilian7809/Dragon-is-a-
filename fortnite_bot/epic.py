"""Client voor Epic's (onofficiële) Fortnite-API: inloggen, Save the World en founders codes.

Let op: dit zijn interne endpoints van Epic. Ze kunnen zonder waarschuwing veranderen.
Inloggen gaat via "device auth": een sleutel die aan één account gekoppeld is en die de
gebruiker zelf aanmaakt door in te loggen op Epic's eigen inlogpagina. De bot ziet nooit
een e-mailadres of wachtwoord.
"""
from __future__ import annotations

import asyncio
import base64
import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import aiohttp
from cryptography.fernet import Fernet, InvalidToken

log = logging.getLogger(__name__)

ACCOUNT_URL = "https://account-public-service-prod.ol.epicgames.com/account/api"
FORTNITE_URL = "https://fngw-mcp-gc-livefn.ol.epicgames.com/fortnite/api"

# Publiek bekende client van de Fortnite Android-app (zelfde als community-libraries gebruiken).
# Te overschrijven via .env als Epic dit ooit wijzigt.
DEFAULT_CLIENT_ID = "3f69e56c7649492c8cc29f1af08a8a12"
DEFAULT_CLIENT_SECRET = "b51ee9cb12234f50a69efa67ef53812e"


def client_credentials() -> tuple[str, str]:
    return (
        os.getenv("EPIC_CLIENT_ID") or DEFAULT_CLIENT_ID,
        os.getenv("EPIC_CLIENT_SECRET") or DEFAULT_CLIENT_SECRET,
    )


def login_url() -> str:
    """Pagina waar de gebruiker (ingelogd bij Epic) een eenmalige authorization code krijgt."""
    return f"https://www.epicgames.com/id/api/redirect?clientId={client_credentials()[0]}&responseType=code"


def extract_code(text: str) -> str | None:
    """Haal de 32-tekens authorization code uit wat de gebruiker plakt (code of hele JSON)."""
    m = re.search(r'"authorizationCode"\s*:\s*"([0-9a-f]{32})"', text)
    if m:
        return m.group(1)
    m = re.fullmatch(r"\s*([0-9a-f]{32})\s*", text)
    return m.group(1) if m else None


class EpicError(Exception):
    def __init__(self, message: str, code: str | None = None, status: int | None = None):
        super().__init__(message)
        self.code = code
        self.status = status


@dataclass
class DeviceAuth:
    """Inloggegevens voor één account.

    Blijvend: device_id + secret (versleuteld opgeslagen).
    Eenmalig: alleen een tijdelijke access token in het geheugen (device_id/secret leeg).
    """
    account_id: str
    device_id: str
    secret: str
    display_name: str = ""
    temp_token: str | None = None
    temp_expires: float = 0.0

    @property
    def is_temp(self) -> bool:
        return self.temp_token is not None

    @property
    def temp_expired(self) -> bool:
        return self.is_temp and time.time() >= self.temp_expires


TEMP_EXPIRED = "bot.temp_session_expired"


# ---------- versleuteling van device auths ----------
class Vault:
    """Versleutelt geheimen met Fernet (AES). De sleutel staat in .env (ENCRYPTION_KEY)."""

    def __init__(self, key: str | bytes):
        self.f = Fernet(key)

    @staticmethod
    def new_key() -> str:
        return Fernet.generate_key().decode()

    def encrypt(self, text: str) -> str:
        return self.f.encrypt(text.encode()).decode()

    def decrypt(self, token: str) -> str:
        try:
            return self.f.decrypt(token.encode()).decode()
        except InvalidToken as e:
            raise EpicError("Kan opgeslagen login niet ontsleutelen (andere ENCRYPTION_KEY?)") from e


# ---------- HTTP ----------
@dataclass
class _Token:
    access_token: str
    expires_at: float
    account_id: str
    display_name: str = ""


class EpicClient:
    def __init__(self, session: aiohttp.ClientSession):
        self.session = session
        self._tokens: dict[str, _Token] = {}  # per account_id
        self._locks: dict[str, asyncio.Lock] = {}

    @staticmethod
    def _basic() -> str:
        cid, secret = client_credentials()
        return "basic " + base64.b64encode(f"{cid}:{secret}".encode()).decode()

    async def _request(self, method: str, url: str, **kw: Any) -> Any:
        async with self.session.request(
            method, url, timeout=aiohttp.ClientTimeout(total=30), **kw
        ) as resp:
            if resp.status == 204:
                return None
            data = await resp.json(content_type=None)
            if resp.status >= 400:
                data = data or {}
                raise EpicError(
                    data.get("errorMessage") or f"HTTP {resp.status}",
                    code=data.get("errorCode"),
                    status=resp.status,
                )
            return data

    async def _oauth(self, form: dict[str, str]) -> _Token:
        data = await self._request(
            "POST", f"{ACCOUNT_URL}/oauth/token",
            headers={"Authorization": self._basic()}, data={**form, "token_type": "eg1"},
        )
        return _Token(
            access_token=data["access_token"],
            expires_at=time.time() + int(data.get("expires_in", 7200)) - 120,
            account_id=data["account_id"],
            display_name=data.get("displayName", ""),
        )

    # ---- inloggen ----
    async def create_device_auth(self, authorization_code: str) -> DeviceAuth:
        """Wissel een eenmalige authorization code in voor een blijvende device auth."""
        tok = await self._oauth({"grant_type": "authorization_code", "code": authorization_code})
        data = await self._request(
            "POST", f"{ACCOUNT_URL}/public/account/{tok.account_id}/deviceAuth",
            headers={"Authorization": f"bearer {tok.access_token}"},
            json={},  # Epic eist Content-Type: application/json, ook zonder inhoud
        )
        self._tokens[tok.account_id] = tok
        return DeviceAuth(tok.account_id, data["deviceId"], data["secret"], tok.display_name)

    async def start_temp_session(self, authorization_code: str, max_minutes: int) -> DeviceAuth:
        """Eenmalig: wissel de code in voor een tijdelijke token. Er wordt niets blijvends aangemaakt."""
        tok = await self._oauth({"grant_type": "authorization_code", "code": authorization_code})
        expires = min(tok.expires_at, time.time() + max_minutes * 60)
        return DeviceAuth(tok.account_id, "", "", tok.display_name, tok.access_token, expires)

    async def end_temp_session(self, auth: DeviceAuth) -> None:
        """Trek de tijdelijke token in bij Epic."""
        if auth.temp_token:
            await self._request(
                "DELETE", f"{ACCOUNT_URL}/oauth/sessions/kill/{auth.temp_token}",
                headers={"Authorization": f"bearer {auth.temp_token}"},
            )

    async def token(self, auth: DeviceAuth) -> str:
        if auth.is_temp:
            if auth.temp_expired:
                raise EpicError("Eenmalige sessie verlopen", code=TEMP_EXPIRED)
            return auth.temp_token  # type: ignore[return-value]
        lock = self._locks.setdefault(auth.account_id, asyncio.Lock())
        async with lock:
            tok = self._tokens.get(auth.account_id)
            if tok is None or tok.expires_at < time.time():
                tok = await self._oauth({
                    "grant_type": "device_auth",
                    "account_id": auth.account_id,
                    "device_id": auth.device_id,
                    "secret": auth.secret,
                })
                self._tokens[auth.account_id] = tok
            return tok.access_token

    async def delete_device_auth(self, auth: DeviceAuth) -> None:
        tok = await self.token(auth)
        await self._request(
            "DELETE",
            f"{ACCOUNT_URL}/public/account/{auth.account_id}/deviceAuth/{auth.device_id}",
            headers={"Authorization": f"bearer {tok}"},
        )
        self._tokens.pop(auth.account_id, None)

    async def _authed(self, auth: DeviceAuth, method: str, url: str, **kw: Any) -> Any:
        headers = {"Authorization": f"bearer {await self.token(auth)}"}
        return await self._request(method, url, headers=headers, **kw)

    # ---- Fortnite ----
    async def world_info(self, auth: DeviceAuth) -> dict:
        return await self._authed(auth, "GET", f"{FORTNITE_URL}/game/v2/world/info")

    async def query_profile(self, auth: DeviceAuth, profile_id: str) -> dict:
        data = await self._authed(
            auth, "POST",
            f"{FORTNITE_URL}/game/v2/profile/{auth.account_id}/client/QueryProfile",
            params={"profileId": profile_id, "rvn": "-1"}, json={},
        )
        changes = data.get("profileChanges") or []
        return changes[0].get("profile", {}) if changes else {}

    async def account_names(self, auth: DeviceAuth, account_ids: list[str]) -> dict[str, str]:
        """Epic-namen bij account-ID's (bv. de ontvanger van een cadeau)."""
        if not account_ids:
            return {}
        data = await self._authed(
            auth, "GET", f"{ACCOUNT_URL}/public/account",
            params=[("accountId", a) for a in account_ids[:100]],
        )
        return {d["id"]: d.get("displayName", "") for d in data or [] if d.get("id")}

    async def friend_codes(self, auth: DeviceAuth, platform: str = "epic") -> list[dict]:
        """Ongebruikte founders codes. platform: "epic" (pc) of "xbox"."""
        data = await self._authed(
            auth, "GET", f"{FORTNITE_URL}/game/v2/friendcodes/{auth.account_id}/{platform}"
        )
        return [{**c, "platform": platform} for c in data or []]

    async def all_friend_codes(self, auth: DeviceAuth) -> list[dict]:
        """Codes voor Epic én Xbox. Een fout bij Xbox telt niet als geheel mislukt."""
        codes = await self.friend_codes(auth, "epic")
        try:
            codes += await self.friend_codes(auth, "xbox")
        except EpicError as e:
            log.info("Xbox-codes ophalen mislukt: %s %s", e.status, e.code)
        return codes


# ---------- Save the World: missies ----------
MISSION_TYPES = {
    "1gate": "Fight the Storm", "2gate": "Fight the Storm", "3gate": "Fight the Storm",
    "4gate": "Fight the Storm", "cat1": "Fight the Category 1 Storm",
    "cat2": "Fight the Category 2 Storm", "cat3": "Fight the Category 3 Storm",
    "cat4": "Fight the Category 4 Storm", "evacuateshelter": "Evacuate the Shelter",
    "retrievethedata": "Retrieve the Data", "launchtherocket": "Launch the Rocket",
    "deliverthebomb": "Deliver the Bomb",
    "ridethelightning": "Ride the Lightning", "repairtheshelter": "Repair the Shelter",
    "resupply": "Resupply", "eliminateandcollect": "Eliminate and Collect",
    "refuelthebase": "Refuel the Homebase", "buildtheradargrid": "Build the Radar Grid",
    "destroytheencampments": "Destroy the Encampments", "datacollection": "Data Collection",
    "rescuethesurvivors": "Rescue the Survivors", "huntthetitan": "Hunt the Titan",
    "buildoffbase": "Build off Base",
}

REWARD_NAMES = {
    "accountresource:currency_mtxswap": "V-bucks",
    "accountresource:eventcurrency_scaling": "Gold",
    "accountresource:voucher_basicpack": "Upgrade Llama-ticket",
    "accountresource:reagent_c_t01": "Pure Drop of Rain",
    "accountresource:reagent_c_t02": "Lightning in a Bottle",
    "accountresource:reagent_c_t03": "Eye of the Storm",
    "accountresource:reagent_c_t04": "Storm Shard",
    "accountresource:reagent_evolverarity_r": "Rare Flux",
    "accountresource:reagent_evolverarity_vr": "Epic Flux",
    "accountresource:reagent_evolverarity_sr": "Legendary Flux",
    "accountresource:reagent_alteration_upgrade_uc": "Uncommon PERK-UP!",
    "accountresource:reagent_alteration_upgrade_r": "Rare PERK-UP!",
    "accountresource:reagent_alteration_upgrade_vr": "Epic PERK-UP!",
    "accountresource:reagent_alteration_upgrade_sr": "Legendary PERK-UP!",
    "accountresource:reagent_alteration_generic": "RE-PERK!",
    "accountresource:reagent_alteration_ele_fire": "Fire-UP!",
    "accountresource:reagent_alteration_ele_water": "Frost-UP!",
    "accountresource:reagent_alteration_ele_nature": "Amp-UP!",
    "accountresource:currency_xrayllama": "X-Ray-ticket",
    "accountresource:reagent_people": "Training Manual",
    "accountresource:reagent_weapons": "Weapon Designs",
    "accountresource:reagent_traps": "Trap Designs",
    "accountresource:heroxp": "Hero XP",
    "accountresource:schematicxp": "Schematic XP",
    "accountresource:personnelxp": "Survivor XP",
}


def mission_type(generator: str | None) -> str:
    if not generator:
        return "Missie"
    g = generator.lower().rsplit("/", 1)[-1]
    g = g.split(".")[0].removeprefix("missiongen_").replace("_new", "").replace("_", "")
    for key, name in MISSION_TYPES.items():
        if key.lower() in g:
            return name
    return g or "Missie"


def reward_name(item_type: str) -> str:
    t = item_type.lower()
    if t in REWARD_NAMES:
        return REWARD_NAMES[t]
    # bv. "Hero:hid_commando_007_sr_t01" -> "Hero (sr)"
    kind, _, rest = item_type.partition(":")
    rarity = next((r for r in ("_sr_", "_vr_", "_r_", "_uc_", "_c_") if r in rest.lower() + "_"), "")
    rarity_txt = {"_sr_": "Legendary", "_vr_": "Epic", "_r_": "Rare", "_uc_": "Uncommon", "_c_": "Common"}.get(rarity, "")
    return f"{rarity_txt} {kind}".strip()


@dataclass
class MissionAlert:
    theater: str
    mission: str
    difficulty: str
    rewards: list[tuple[str, int]]
    available_until: datetime | None

    @property
    def vbucks(self) -> int:
        return sum(q for n, q in self.rewards if n == "V-bucks")


def _parse_time(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def difficulty_label(row: str | None) -> str:
    """'Theater_Hard_Zone5' -> 'Hard 5'. Echte power levels staan in een datatabel van de game."""
    if not row:
        return ""
    m = re.search(r"Theater_([A-Za-z]+?)_?Zone(\d+)", row)
    if m:
        return f"{m.group(1)} {m.group(2)}"
    return row.replace("Theater_", "").replace("_", " ")


def parse_mission_alerts(world: dict) -> list[MissionAlert]:
    theaters: dict[str, str] = {}
    for t in world.get("theaters") or []:
        theaters[t.get("uniqueId", "")] = (t.get("displayName") or {}).get("en") or "Onbekend"

    # (theater, tile) -> missie
    missions: dict[tuple[str, int], dict] = {}
    for m in world.get("missions") or []:
        for am in m.get("availableMissions") or []:
            missions[(m.get("theaterId", ""), am.get("tileIndex", -1))] = am

    alerts: list[MissionAlert] = []
    for group in world.get("missionAlerts") or []:
        theater_id = group.get("theaterId", "")
        theater = theaters.get(theater_id, "Onbekend")
        for a in group.get("availableMissionAlerts") or []:
            mission = missions.get((theater_id, a.get("tileIndex", -1)), {})
            items = (a.get("missionAlertRewards") or {}).get("items") or []
            rewards = [(reward_name(i.get("itemType", "")), int(i.get("quantity", 1))) for i in items]
            alerts.append(MissionAlert(
                theater=theater,
                mission=mission_type(mission.get("missionGenerator")),
                difficulty=difficulty_label((mission.get("missionDifficultyInfo") or {}).get("rowName")),
                rewards=rewards,
                available_until=_parse_time(a.get("availableUntil")),
            ))
    return alerts


# ---------- Save the World: profiel ----------
@dataclass
class CampaignSummary:
    has_stw: bool
    commander_level: int = 0
    collection_book_level: int = 0
    research: dict[str, int] = field(default_factory=dict)
    heroes: int = 0
    schematics: int = 0
    survivors: int = 0
    daily_quests: list[str] = field(default_factory=list)
    daily_reward_days: int = 0


def summarize_campaign(profile: dict) -> CampaignSummary:
    items: dict[str, dict] = profile.get("items") or {}
    attrs = (profile.get("stats") or {}).get("attributes") or {}
    if not items and not attrs:
        return CampaignSummary(has_stw=False)
    s = CampaignSummary(
        has_stw=True,
        commander_level=int(attrs.get("level") or 0),
        collection_book_level=int(
            (attrs.get("collection_book") or {}).get("maxBookXpLevelAchieved") or 0
        ),
        research={k: int(v) for k, v in (attrs.get("research_levels") or {}).items()},
        daily_reward_days=int((attrs.get("daily_rewards") or {}).get("totalDaysLoggedIn") or 0),
    )
    for it in items.values():
        tid = (it.get("templateId") or "").lower()
        if tid.startswith("hero:"):
            s.heroes += 1
        elif tid.startswith("schematic:"):
            s.schematics += 1
        elif tid.startswith("worker:"):
            s.survivors += 1
        elif tid.startswith("quest:daily_") and (it.get("attributes") or {}).get("quest_state") == "Active":
            s.daily_quests.append(tid.split(":", 1)[1].removeprefix("daily_").replace("_", " "))
    return s


MATERIALS = {
    "worlditem:wooditemdata": "wood",
    "worlditem:stoneitemdata": "stone",
    "worlditem:metalitemdata": "metal",
}


def building_materials(theater0: dict) -> dict[str, int]:
    """Hout, steen en metaal in je STW-rugzak (theater0-profiel)."""
    mats = {"wood": 0, "stone": 0, "metal": 0}
    for it in (theater0.get("items") or {}).values():
        key = MATERIALS.get((it.get("templateId") or "").lower())
        if key:
            mats[key] += int(it.get("quantity") or 0)
    return mats


# Volgorde en emoji voor /stw grondstoffen
RESOURCE_ORDER = [
    ("accountresource:eventcurrency_scaling", "🪙"),
    ("accountresource:currency_xrayllama", "🎫"),
    ("accountresource:reagent_people", "📘"),
    ("accountresource:reagent_weapons", "🔫"),
    ("accountresource:reagent_traps", "🪤"),
    ("accountresource:reagent_c_t01", "💧"),
    ("accountresource:reagent_c_t02", "⚡"),
    ("accountresource:reagent_c_t03", "👁️"),
    ("accountresource:reagent_c_t04", "💎"),
    ("accountresource:reagent_evolverarity_r", "🔷"),
    ("accountresource:reagent_evolverarity_vr", "🟣"),
    ("accountresource:reagent_evolverarity_sr", "🟠"),
    ("accountresource:reagent_alteration_upgrade_uc", "⬆️"),
    ("accountresource:reagent_alteration_upgrade_r", "⬆️"),
    ("accountresource:reagent_alteration_upgrade_vr", "⬆️"),
    ("accountresource:reagent_alteration_upgrade_sr", "⬆️"),
    ("accountresource:reagent_alteration_generic", "🔄"),
    ("accountresource:reagent_alteration_ele_fire", "🔥"),
    ("accountresource:reagent_alteration_ele_water", "❄️"),
    ("accountresource:reagent_alteration_ele_nature", "🌿"),
    ("accountresource:heroxp", "🦸"),
    ("accountresource:schematicxp", "📐"),
    ("accountresource:personnelxp", "👥"),
]


def account_resources(campaign: dict) -> list[tuple[str, str, int]]:
    """STW-grondstoffen uit het campaign-profiel: [(emoji, naam, aantal)], alleen wat je hebt."""
    totals: dict[str, int] = {}
    for it in (campaign.get("items") or {}).values():
        t = (it.get("templateId") or "").lower()
        if t.startswith("accountresource:"):
            totals[t] = totals.get(t, 0) + int(it.get("quantity") or 0)
    return [
        (emoji, REWARD_NAMES[t], totals[t])
        for t, emoji in RESOURCE_ORDER
        if totals.get(t)
    ]


def mask_name(name: str) -> str:
    """'Speler123' -> 'S*******3', zodat de naam niet zomaar openbaar te zien is."""
    if len(name) <= 2:
        return name[:1] + "*" * (len(name) - 1)
    return name[0] + "*" * (len(name) - 2) + name[-1]


# ---------- Battle Royale-locker ----------
def locker_item_ids(athena: dict) -> list[str]:
    """Cosmetic-ID's uit het athena-profiel, bv. 'AthenaCharacter:CID_028_...' -> 'CID_028_...'."""
    ids = []
    for it in (athena.get("items") or {}).values():
        kind, _, cid = (it.get("templateId") or "").partition(":")
        if kind.startswith("Athena") and cid:
            ids.append(cid)
    return ids


def favorite_outfit(athena: dict) -> str | None:
    """ID van de favoriete/gekozen outfit, als die in het profiel staat."""
    attrs = (athena.get("stats") or {}).get("attributes") or {}
    fav = attrs.get("favorite_character") or ""
    if fav and ":" not in fav:  # soms een item-GUID
        fav = ((athena.get("items") or {}).get(fav) or {}).get("templateId", "")
    kind, _, cid = fav.partition(":")
    return cid if kind == "AthenaCharacter" and cid else None


@dataclass
class AccountStats:
    vbucks_packs: list[tuple[int, int]] = field(default_factory=list)  # (aantal V-bucks, keer gekocht)
    vbucks_balance: int = 0

    @property
    def purchased_total(self) -> int:
        return sum(a * n for a, n in self.vbucks_packs)


def account_stats(common_core: dict) -> AccountStats:
    """Gekochte V-bucks-pakketten (echt geld) en huidig V-bucks-saldo."""
    attrs = (common_core.get("stats") or {}).get("attributes") or {}
    counts = (attrs.get("in_app_purchases") or {}).get("fulfillmentCounts") or {}
    packs: dict[int, int] = {}
    for key, n in counts.items():
        m = re.fullmatch(r"FN_(\d+)_POINTS(?:_\w+)?", key, re.IGNORECASE)
        if m and int(n) > 0:
            amount = int(m.group(1))
            packs[amount] = packs.get(amount, 0) + int(n)
    balance = sum(
        int(it.get("quantity") or 0)
        for it in (common_core.get("items") or {}).values()
        if (it.get("templateId") or "").lower().startswith("currency:mtx")
    )
    return AccountStats(sorted(packs.items()), balance)


# ---------- Support-A-Creator ----------
@dataclass
class Purchase:
    id: str
    date: datetime | None
    vbucks: int
    items: list[str]  # templateIds, bv. "AthenaCharacter:cid_028"
    gift_to: str | None = None  # account-ID van de ontvanger
    refunded: bool = False  # teruggestuurd (refund / "ongedaan maken")


def creator_code(common_core: dict) -> str | None:
    """De creator code die dit account nu steunt (of None)."""
    attrs = (common_core.get("stats") or {}).get("attributes") or {}
    return attrs.get("mtx_affiliate") or None


def purchases(common_core: dict) -> list[Purchase]:
    """Aankopen met V-bucks: winkelaankopen én cadeaus (als Epic die meestuurt)."""
    attrs = (common_core.get("stats") or {}).get("attributes") or {}
    result: list[Purchase] = []
    for p in (attrs.get("mtx_purchase_history") or {}).get("purchases") or []:
        pid = p.get("purchaseId")
        if not pid:
            continue
        result.append(Purchase(
            id=pid,
            date=_parse_time(p.get("purchaseDate")),
            vbucks=int(p.get("totalMtxPaid") or 0),
            items=[i.get("itemType", "") for i in p.get("lootResult") or [] if i.get("itemType")],
            # Let op: "freeRefundEligible" betekent alleen dat het nog KAN, niet dat het gebeurd is
            refunded=bool(p.get("refundDate") or p.get("refunded")),
        ))
    # Cadeaus staan apart. Het precieze formaat is niet officieel gedocumenteerd; we lezen
    # wat er is en slaan over wat ontbreekt.
    for g in (attrs.get("gift_history") or {}).get("gifts") or []:
        date = g.get("date") or ""
        to = g.get("toAccountId") or ""
        offer = g.get("offerId") or ""
        if not (date and to):
            continue
        result.append(Purchase(
            id=f"gift:{to}:{date}",
            date=_parse_time(date),
            vbucks=int(g.get("totalMtxPaid") or g.get("mtxPaid") or 0),
            items=[i.get("itemType", "") for i in g.get("lootList") or g.get("lootResult") or []
                   if i.get("itemType")] or ([f"Offer:{offer}"] if offer else []),
            gift_to=to,
        ))
    return result


def pretty_item(template_id: str) -> str:
    """'SparksSong:sid_green_hill_zone' -> 'green hill zone' (als we de naam niet kennen)."""
    _, _, rest = template_id.partition(":")
    rest = rest or template_id
    rest = re.sub(r"^(cid|bid|eid|sid|spid|lsid|pickaxe_id|glider_id|wrap)_", "", rest, flags=re.I)
    return rest.replace("_", " ").strip() or template_id


# ---------- Founders ----------
FOUNDERS_PACKS = {
    "token:founderspack_1": "Standard Founder's Pack",
    "token:founderspack_2": "Deluxe Founder's Pack",
    "token:founderspack_3": "Super Deluxe Founder's Pack",
    "token:founderspack_4": "Limited Edition Founder's Pack",
    "token:founderspack_5": "Ultimate Edition Founder's Pack",
}


def founders_packs(common_core: dict) -> list[str]:
    """Welke Founder's Packs het account heeft (uit het common_core-profiel)."""
    found = []
    for it in (common_core.get("items") or {}).values():
        name = FOUNDERS_PACKS.get((it.get("templateId") or "").lower())
        if name and name not in found:
            found.append(name)
    return found


FOUNDERS_EDITIONS = [
    ("token:founderspack_1", "Standard Edition"),
    ("token:founderspack_2", "Deluxe Edition"),
    ("token:founderspack_3", "Super Deluxe Edition"),
    ("token:founderspack_4", "Limited Edition"),
    ("token:founderspack_5", "Ultimate Edition"),
]


def stw_editions(common_core: dict, has_campaign: bool) -> tuple[bool, list[tuple[str, bool]]]:
    """(STW gekocht na de founders-periode, [(editie, heeft hij)])."""
    tokens = {(it.get("templateId") or "").lower() for it in (common_core.get("items") or {}).values()}
    editions = [(name, tid in tokens) for tid, name in FOUNDERS_EDITIONS]
    owns_stw = has_campaign or "token:campaignaccess" in tokens
    new_stw = owns_stw and not any(has for _, has in editions)
    return new_stw, editions


@dataclass
class FriendCode:
    code: str
    type: str
    created: datetime | None
    platform: str = "epic"


def parse_friend_codes(raw: list[dict]) -> list[FriendCode]:
    return [
        FriendCode(
            code=c.get("codeId", ""),
            type=c.get("codeType", ""),
            created=_parse_time(c.get("dateCreated")),
            platform=c.get("platform", "epic"),
        )
        for c in raw
        if c.get("codeId")
    ]


def now_utc() -> datetime:
    return datetime.now(timezone.utc)
