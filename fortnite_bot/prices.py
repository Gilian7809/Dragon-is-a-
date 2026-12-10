"""V-bucks-waarde van cosmetics.

Volgorde:
1. Echte prijs die de bot zelf in de item shop heeft gezien (opgeslagen in de database).
2. Schatting op basis van type + zeldzaamheid, als het item ooit in de shop heeft gestaan.
3. Geen prijs: Battle Pass, Crew, promo enz. (nooit los te koop).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from .models import Cosmetic, Shop
    from .storage import Storage

# Gebruikelijke shopprijzen per type en zeldzaamheid.
FALLBACK_PRICES: dict[str, dict[str, int]] = {
    "outfit":  {"common": 800,  "uncommon": 800,  "rare": 1200, "epic": 1500, "legendary": 2000},
    "pickaxe": {"common": 500,  "uncommon": 500,  "rare": 800,  "epic": 1200, "legendary": 1500},
    "glider":  {"common": 500,  "uncommon": 500,  "rare": 800,  "epic": 1200, "legendary": 1500},
    "emote":   {"common": 200,  "uncommon": 200,  "rare": 500,  "epic": 800,  "legendary": 800},
    "wrap":    {"common": 300,  "uncommon": 300,  "rare": 300,  "epic": 500,  "legendary": 700},
    "music":   {"common": 200,  "uncommon": 200,  "rare": 200,  "epic": 200,  "legendary": 200},
    "contrail": {"common": 200, "uncommon": 200, "rare": 300,  "epic": 500,  "legendary": 500},
    # Backblings zitten bijna altijd bij een outfit inbegrepen.
    "backpack": {"common": 0,   "uncommon": 0,   "rare": 0,    "epic": 0,    "legendary": 0},
}

# Rarities die geen standaard-tier zijn (series, mythic, ...) -> welke tier we aanhouden.
RARITY_TIER: dict[str, str] = {
    "mythic": "legendary",
    "exotic": "legendary",
    "transcendent": "legendary",
}
SERIES_TIER = "epic"  # Icon, Marvel, DC, Star Wars, Gaming Legends, ...

STANDARD_RARITIES = ("common", "uncommon", "rare", "epic", "legendary")


@dataclass(frozen=True)
class Price:
    amount: int | None
    kind: Literal["shop", "estimate", "unavailable"]

    @property
    def text(self) -> str:
        if self.amount is None:
            return "Niet te koop"
        if self.amount == 0:
            return "Inbegrepen"
        prefix = "~" if self.kind == "estimate" else ""
        return f"{prefix}{self.amount:,}".replace(",", ".")


def _tier(c: "Cosmetic") -> str:
    if c.rarity in STANDARD_RARITIES:
        return c.rarity
    if c.rarity in RARITY_TIER:
        return RARITY_TIER[c.rarity]
    return SERIES_TIER


def estimate(c: "Cosmetic") -> int | None:
    table = FALLBACK_PRICES.get(c.type)
    if table is None:
        return None
    return table[_tier(c)]


NOT_FOR_SALE_TAGS = ("battlepass", "source.promo", "freepass", "source.starterpack", "source.event")


def for_sale(c: "Cosmetic") -> bool:
    """Was dit item los te koop in de item shop?

    Battle Pass-, promo- en event-items niet; bij twijfel gaan we ervan uit van wel.
    """
    if c.shop_history:
        return True
    tags = [t.lower() for t in c.gameplay_tags]
    if any("source.itemshop" in t for t in tags):
        return True
    return not any(bad in t for t in tags for bad in NOT_FOR_SALE_TAGS)


def price_for(c: "Cosmetic", storage: "Storage") -> Price:
    seen = storage.get_price(c.id)
    if seen is not None:
        return Price(seen, "shop")
    if for_sale(c):
        est = estimate(c)
        if est is not None:
            return Price(est, "estimate")
    return Price(None, "unavailable")


def total_value(prices: list[Price]) -> int:
    return sum(p.amount or 0 for p in prices)


def record_shop(shop: "Shop", storage: "Storage") -> int:
    """Sla prijzen uit de huidige shop op. Geeft het aantal opgeslagen items terug."""
    count = 0
    for entry in shop.entries:
        if entry.bundle_name or not entry.regular_price:
            continue  # bundels: prijs is niet per item te verdelen
        main = [i for i in entry.items if i.type != "backpack"]
        extras = [i for i in entry.items if i.type == "backpack"]
        if len(main) == 1:
            storage.set_price(main[0].id, entry.regular_price, shop.date)
            count += 1
            for b in extras:  # backbling die bij de outfit zit
                if storage.get_price(b.id) is None:
                    storage.set_price(b.id, 0, shop.date)
        elif not main and len(extras) == 1:  # los verkochte backbling
            storage.set_price(extras[0].id, entry.regular_price, shop.date)
            count += 1
    storage.commit()
    return count
