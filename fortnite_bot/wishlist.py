"""Verlanglijstjes: zet items op je lijst en krijg een melding als ze in de item shop staan."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from . import prices
from .models import Cosmetic, Shop

if TYPE_CHECKING:
    from .bot import FortniteBot

log = logging.getLogger(__name__)

MAX_ITEMS = 50
WISH_COLOR = discord.Color.from_rgb(255, 105, 180)


@dataclass
class ShopOffer:
    price: int
    bundle: str | None = None


def shop_offers(shop: Shop | None) -> dict[str, ShopOffer]:
    """cosmetic-ID (kleine letters) -> goedkoopste aanbieding in deze shop."""
    offers: dict[str, ShopOffer] = {}
    if not shop:
        return offers
    for entry in shop.entries:
        price = entry.final_price
        for c in entry.items:
            key = c.id.lower()
            # Los te koop gaat voor een bundel; anders de laagste prijs
            new = ShopOffer(price, entry.bundle_name if len(entry.items) > 1 and entry.bundle_name else None)
            old = offers.get(key)
            if old is None or (old.bundle and not new.bundle) or (bool(old.bundle) == bool(new.bundle) and price < old.price):
                offers[key] = new
    return offers


def offer_text(offer: ShopOffer, vb: str) -> str:
    txt = f"{vb} {prices.Price(offer.price, 'shop').text}"
    return txt + (f" (in bundel *{discord.utils.escape_markdown(offer.bundle)}*)" if offer.bundle else "")


class Wishlist(commands.Cog):
    group = app_commands.Group(name="wishlist", description="Je Fortnite-verlanglijstje")

    def __init__(self, bot: "FortniteBot"):
        self.bot = bot
        self.storage = bot.storage
        self.channel_id = bot.config.wishlist_channel_id

    # ---------- autocomplete ----------
    async def ac_all(self, _: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        return [app_commands.Choice(name=c.label[:100], value=c.id) for c in self.bot.api.search(current, 25)]

    async def ac_own(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        q = current.lower()
        items = [c for c in map(self.bot.api.get, self.storage.wishlist_get(interaction.user.id)) if c]
        items = sorted((c for c in items if q in c.name.lower()), key=lambda c: c.name.lower())
        return [app_commands.Choice(name=c.label[:100], value=c.id) for c in items[:25]]

    # ---------- commando's ----------
    @group.command(name="toevoegen", description="Zet een item op je verlanglijstje")
    @app_commands.describe(item="Naam van het item")
    @app_commands.autocomplete(item=ac_all)
    async def add(self, interaction: discord.Interaction, item: str):
        c = self.bot.api.resolve(item)
        if not c:
            await interaction.response.send_message(f"Geen item gevonden voor **{item}**.", ephemeral=True)
            return
        if len(self.storage.wishlist_get(interaction.user.id)) >= MAX_ITEMS:
            await interaction.response.send_message(
                f"Je verlanglijstje is vol ({MAX_ITEMS} items). Haal eerst iets weg.", ephemeral=True)
            return
        if not self.storage.wishlist_add(interaction.user.id, c.id):
            await interaction.response.send_message(f"**{c.name}** staat al op je verlanglijstje.", ephemeral=True)
            return
        msg = f"⭐ **{c.name}** staat op je verlanglijstje. Je krijgt een melding als het in de shop komt."
        offer = shop_offers(self.bot.current_shop).get(c.id.lower())
        if offer:
            msg += f"\n🛒 Goed nieuws: het staat **nu** in de shop voor {offer_text(offer, self.bot.vbucks_emoji())}!"
        if not prices.for_sale(c):
            msg += "\n-# Let op: dit item lijkt nooit los in de shop te komen (bijv. Battle Pass)."
        await interaction.response.send_message(msg, ephemeral=True)

    @group.command(name="verwijderen", description="Haal een item van je verlanglijstje")
    @app_commands.autocomplete(item=ac_own)
    async def remove(self, interaction: discord.Interaction, item: str):
        c = self.bot.api.resolve(item)
        ok = bool(c) and self.storage.wishlist_remove(interaction.user.id, c.id)
        await interaction.response.send_message(
            f"🗑️ **{c.name}** van je verlanglijstje gehaald." if ok else "Dat item staat niet op je verlanglijstje.",
            ephemeral=True,
        )

    @group.command(name="toon", description="Bekijk een verlanglijstje (handig om te zien wat je cadeau kunt geven)")
    @app_commands.describe(gebruiker="Van wie (standaard: jezelf)", prive="Alleen jij ziet het resultaat")
    @app_commands.checks.cooldown(1, 15, key=lambda i: i.user.id)
    async def show(self, interaction: discord.Interaction, gebruiker: discord.User | None = None, prive: bool = False):
        user = gebruiker or interaction.user
        items = [c for c in map(self.bot.api.get, self.storage.wishlist_get(user.id)) if c]
        if not items:
            who = "Je verlanglijstje" if user == interaction.user else f"Het verlanglijstje van {user.display_name}"
            await interaction.response.send_message(
                f"{who} is leeg. Voeg items toe met `/wishlist toevoegen`.", ephemeral=True)
            return
        await interaction.response.send_message(embed=self.wishlist_embed(user, items), ephemeral=prive)

    @group.command(name="meldingen", description="Meldingen aan of uit als iets van je lijst in de shop staat")
    async def notify(self, interaction: discord.Interaction, aan: bool):
        self.storage.wishlist_set_notify(interaction.user.id, aan)
        await interaction.response.send_message(
            "🔔 Meldingen staan aan." if aan else "🔕 Meldingen staan uit. Je lijst blijft bewaard.", ephemeral=True)

    # ---------- weergave ----------
    def wishlist_embed(self, user: discord.abc.User, items: list[Cosmetic]) -> discord.Embed:
        vb = self.bot.vbucks_emoji()
        offers = shop_offers(self.bot.current_shop)
        in_shop = [(c, offers[c.id.lower()]) for c in items if c.id.lower() in offers]
        waiting = [c for c in items if c.id.lower() not in offers]

        e = discord.Embed(title=f"⭐ Verlanglijstje van {user.display_name}", color=WISH_COLOR)
        if in_shop:
            e.add_field(
                name=f"🛒 Nu in de shop ({len(in_shop)})",
                value="\n".join(f"**{discord.utils.escape_markdown(c.name)}**: {offer_text(o, vb)}" for c, o in in_shop)[:1024],
                inline=False,
            )
            first = in_shop[0][0]
        else:
            first = items[0]
        if waiting:
            lines = []
            for c in waiting:
                p = prices.price_for(c, self.storage)
                seen = f" · laatst gezien {c.last_seen[:10]}" if c.last_seen else ""
                lines.append(f"{discord.utils.escape_markdown(c.name)} ({p.text}{seen})")
            value = ""
            for line in lines:
                if len(value) + len(line) > 1000:
                    value += "…"
                    break
                value += line + "\n"
            e.add_field(name=f"⏳ Nog niet in de shop ({len(waiting)})", value=value, inline=False)
        if first.icon_url:
            e.set_thumbnail(url=first.icon_url)
        e.set_footer(text=f"{len(items)}/{MAX_ITEMS} items · /wishlist toevoegen")
        return e

    # ---------- meldingen bij een nieuwe shop ----------
    @commands.Cog.listener()
    async def on_new_fortnite_shop(self, shop: Shop) -> None:
        offers = shop_offers(shop)
        watchers = self.storage.wishlist_watchers(self._db_ids(list(offers)))
        for uid, cids in watchers.items():
            items = [c for c in map(self.bot.api.get, cids) if c and c.id.lower() in offers]
            if items:
                await self.notify_user(uid, [(c, offers[c.id.lower()]) for c in items])
                await asyncio.sleep(1)  # niet te snel achter elkaar (Discord-limieten)

    def _db_ids(self, lower_ids: list[str]) -> list[str]:
        """Shop-ID's (kleine letters) omzetten naar de ID's zoals ze op verlanglijstjes staan."""
        out = []
        for cid in lower_ids:
            c = self.bot.api.get_ci(cid)
            out.append(c.id if c else cid)
        return out

    async def notify_user(self, user_id: int, found: list[tuple[Cosmetic, ShopOffer]]) -> None:
        vb = self.bot.vbucks_emoji()
        e = discord.Embed(
            title="🛒 Van je verlanglijstje staat nu in de shop!",
            description="\n".join(f"**{discord.utils.escape_markdown(c.name)}**: {offer_text(o, vb)}" for c, o in found),
            color=WISH_COLOR,
        )
        if found[0][0].icon_url:
            e.set_thumbnail(url=found[0][0].icon_url)
        e.set_footer(text="Meldingen uitzetten: /wishlist meldingen aan:False")
        try:
            user = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
            await user.send(embed=e)
            return
        except (discord.Forbidden, discord.HTTPException):
            pass  # DM's dicht: dan in het kanaal, als dat is ingesteld
        channel = self.bot.get_channel(self.channel_id) if self.channel_id else None
        if channel is not None and hasattr(channel, "send"):
            await channel.send(content=f"<@{user_id}>", embed=e,
                               allowed_mentions=discord.AllowedMentions(users=True))
        else:
            log.info("Wishlist-melding voor %s niet bezorgd (DM dicht, geen kanaal)", user_id)
