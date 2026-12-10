"""Datamodellen voor cosmetics en de item shop (fortnite-api.com v2)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Cosmetic:
    id: str
    name: str
    description: str
    type: str  # bv. "outfit", "pickaxe", "emote"
    type_display: str
    rarity: str  # bv. "legendary", of bij series bv. "icon", "marvel"
    rarity_display: str
    series: str | None = None
    series_colors: tuple[str, ...] = ()
    icon_url: str | None = None
    introduction: str | None = None
    shop_history: tuple[str, ...] = ()
    gameplay_tags: tuple[str, ...] = ()

    @classmethod
    def from_api(cls, d: dict[str, Any]) -> "Cosmetic":
        type_ = d.get("type") or {}
        rarity = d.get("rarity") or {}
        series = d.get("series") or None
        images = d.get("images") or {}
        intro = d.get("introduction") or {}
        return cls(
            id=d["id"],
            name=(d.get("name") or d["id"]).strip(),
            description=d.get("description") or "",
            type=(type_.get("value") or "unknown").lower(),
            type_display=type_.get("displayValue") or type_.get("value") or "Onbekend",
            rarity=(rarity.get("value") or "common").lower(),
            rarity_display=rarity.get("displayValue") or rarity.get("value") or "Common",
            series=series.get("value") if series else None,
            series_colors=tuple(series.get("colors") or ()) if series else (),
            icon_url=images.get("icon") or images.get("smallIcon") or images.get("featured"),
            introduction=intro.get("text"),
            shop_history=tuple(d.get("shopHistory") or ()),
            gameplay_tags=tuple(d.get("gameplayTags") or ()),
        )

    @property
    def last_seen(self) -> str | None:
        return self.shop_history[-1] if self.shop_history else None

    @property
    def label(self) -> str:
        return f"{self.name} ({self.type_display}, {self.series or self.rarity_display})"


@dataclass
class ShopEntry:
    items: list[Cosmetic]
    regular_price: int
    final_price: int
    bundle_name: str | None = None


@dataclass
class Shop:
    date: str
    entries: list[ShopEntry] = field(default_factory=list)

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> "Shop":
        raw_entries: list[dict[str, Any]] = list(data.get("entries") or [])
        # Ouder formaat: data.featured.entries / data.daily.entries
        for section in ("featured", "daily", "specialFeatured", "specialDaily"):
            sec = data.get(section)
            if isinstance(sec, dict):
                raw_entries.extend(sec.get("entries") or [])

        entries = []
        for e in raw_entries:
            items_raw = e.get("brItems") or e.get("items") or []
            items = [Cosmetic.from_api(i) for i in items_raw if i.get("id")]
            if not items:
                continue  # jam tracks, auto's, LEGO enz. slaan we over
            bundle = e.get("bundle") or None
            entries.append(
                ShopEntry(
                    items=items,
                    regular_price=int(e.get("regularPrice") or 0),
                    final_price=int(e.get("finalPrice") or e.get("regularPrice") or 0),
                    bundle_name=bundle.get("name") if bundle else None,
                )
            )
        return cls(date=data.get("date") or "", entries=entries)
