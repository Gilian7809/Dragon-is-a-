"""Client voor https://fortnite-api.com (v2) met cache voor cosmetics en afbeeldingen."""
from __future__ import annotations

import asyncio
import difflib
import hashlib
import json
import logging
import time
from io import BytesIO
from pathlib import Path

import aiohttp
from PIL import Image

from .models import Cosmetic, Shop

log = logging.getLogger(__name__)

BASE_URL = "https://fortnite-api.com"
COSMETICS_MAX_AGE = 6 * 3600  # seconden
ICON_SIZE = 256  # pixels; tegels zijn maximaal 200


class FortniteAPIError(Exception):
    pass


class FortniteAPI:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        cache_dir: Path,
        language: str = "en",
        api_key: str | None = None,
    ):
        self.session = session
        self.language = language
        self.headers = {"Authorization": api_key} if api_key else {}
        self.cache_dir = cache_dir
        self.image_dir = cache_dir / "images"
        self.image_dir.mkdir(parents=True, exist_ok=True)
        self.cosmetics: dict[str, Cosmetic] = {}
        self._by_lower: dict[str, Cosmetic] = {}
        self._loaded_at = 0.0
        self._image_sem = asyncio.Semaphore(16)

    async def _get(self, path: str, **params: str) -> dict:
        params.setdefault("language", self.language)
        async with self.session.get(
            BASE_URL + path, params=params, headers=self.headers,
            timeout=aiohttp.ClientTimeout(total=60),
        ) as resp:
            if resp.status != 200:
                raise FortniteAPIError(f"{path} gaf HTTP {resp.status}")
            body = await resp.json(content_type=None)
        return body.get("data")

    # ---------- cosmetics ----------
    def set_cosmetics(self, raw: list[dict]) -> None:
        self.cosmetics = {}
        for d in raw:
            try:
                c = Cosmetic.from_api(d)
            except (KeyError, TypeError):
                continue
            self.cosmetics[c.id] = c
        self._by_lower = {cid.lower(): c for cid, c in self.cosmetics.items()}

    async def load_cosmetics(self, force: bool = False) -> None:
        cache_file = self.cache_dir / f"cosmetics_{self.language}.json"
        if not force and cache_file.exists():
            age = time.time() - cache_file.stat().st_mtime
            if age < COSMETICS_MAX_AGE:
                self.set_cosmetics(json.loads(cache_file.read_text("utf-8")))
                self._loaded_at = time.time()
                log.info("%d cosmetics uit cache geladen", len(self.cosmetics))
                return
        try:
            data = await self._get("/v2/cosmetics/br")
        except (aiohttp.ClientError, asyncio.TimeoutError, FortniteAPIError) as e:
            if cache_file.exists():  # liever oude data dan niets
                log.warning("Cosmetics ophalen mislukt (%s), oude cache gebruikt", e)
                self.set_cosmetics(json.loads(cache_file.read_text("utf-8")))
                return
            raise
        cache_file.write_text(json.dumps(data), "utf-8")
        self.set_cosmetics(data)
        self._loaded_at = time.time()
        log.info("%d cosmetics opgehaald", len(self.cosmetics))

    def get(self, cosmetic_id: str) -> Cosmetic | None:
        return self.cosmetics.get(cosmetic_id)

    def get_ci(self, cosmetic_id: str) -> Cosmetic | None:
        """Zoek op ID zonder op hoofdletters te letten (Epic gebruikt kleine letters)."""
        return self._by_lower.get(cosmetic_id.lower())

    def search(self, query: str, limit: int = 25) -> list[Cosmetic]:
        q = query.strip().lower()
        if not q:
            # Nog niets getypt: outfits die het laatst in de shop stonden
            recent = [c for c in self.cosmetics.values() if c.type == "outfit" and c.last_seen]
            recent.sort(key=lambda c: c.last_seen, reverse=True)
            return recent[:limit]
        exact, starts, contains = [], [], []
        for c in self.cosmetics.values():
            n = c.name.lower()
            if n == q:
                exact.append(c)
            elif n.startswith(q):
                starts.append(c)
            elif q in n:
                contains.append(c)
        # Outfits eerst, dan op naam
        key = lambda c: (c.type != "outfit", c.name.lower())  # noqa: E731
        results = sorted(exact, key=key) + sorted(starts, key=key) + sorted(contains, key=key)
        if len(results) < limit:
            names = {c.name.lower(): c for c in self.cosmetics.values()}
            for n in difflib.get_close_matches(q, list(names), n=limit, cutoff=0.75):
                if names[n] not in results:
                    results.append(names[n])
        return results[:limit]

    def resolve(self, text: str) -> Cosmetic | None:
        """Zet een autocomplete-waarde (ID) of vrije tekst om naar een cosmetic."""
        text = text.strip()
        if text in self.cosmetics:
            return self.cosmetics[text]
        hits = self.search(text, limit=1)
        return hits[0] if hits else None

    # ---------- shop ----------
    async def fetch_shop(self) -> Shop:
        data = await self._get("/v2/shop")
        return Shop.from_api(data or {})

    # ---------- afbeeldingen ----------
    async def fetch_icon(self, url: str | None) -> Image.Image | None:
        if not url:
            return None
        path = self.image_dir / (hashlib.sha1(url.encode()).hexdigest() + ".png")
        if not path.exists():
            async with self._image_sem:
                try:
                    async with self.session.get(
                        url, timeout=aiohttp.ClientTimeout(total=30)
                    ) as resp:
                        if resp.status != 200:
                            return None
                        raw = await resp.read()
                except (aiohttp.ClientError, asyncio.TimeoutError):
                    return None
                try:  # verkleind opslaan: scheelt veel schijfruimte en geheugen
                    img = Image.open(BytesIO(raw)).convert("RGBA")
                    img.thumbnail((ICON_SIZE, ICON_SIZE), Image.LANCZOS)
                    img.save(path, "PNG")
                except OSError:
                    return None
        try:
            img = Image.open(BytesIO(path.read_bytes()))
            img.load()
            return img.convert("RGBA")
        except OSError:
            path.unlink(missing_ok=True)
            return None

    async def fetch_icons(self, cosmetics: list[Cosmetic]) -> list[Image.Image | None]:
        return await asyncio.gather(*(self.fetch_icon(c.icon_url) for c in cosmetics))
