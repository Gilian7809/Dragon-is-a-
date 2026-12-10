"""De Discord-bot: slash commands voor items, de shop en lockers."""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

from . import prices
from .api import FortniteAPI, FortniteAPIError
from .models import Cosmetic
from .render import RARITY_COLORS, Tile, render_grid, sort_key
from .storage import Storage

log = logging.getLogger(__name__)


def embed_color(c: Cosmetic) -> discord.Color:
    light, _ = RARITY_COLORS.get(c.rarity, RARITY_COLORS["epic"])
    return discord.Color.from_rgb(*light)


class FortniteBot(commands.Bot):
    def __init__(self, data_dir: Path, language: str, api_key: str | None, dev_guild: int | None):
        super().__init__(command_prefix=commands.when_mentioned, intents=discord.Intents.default())
        self.data_dir = data_dir
        self.language = language
        self.api_key = api_key
        self.dev_guild = dev_guild
        self.storage = Storage(data_dir / "bot.db")
        self.http_session: aiohttp.ClientSession | None = None
        self.api: FortniteAPI | None = None

    async def setup_hook(self) -> None:
        self.http_session = aiohttp.ClientSession()
        self.api = FortniteAPI(self.http_session, self.data_dir / "cache", self.language, self.api_key)
        await self.api.load_cosmetics()
        await self.add_cog(Fortnite(self))
        if self.dev_guild:
            guild = discord.Object(id=self.dev_guild)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            log.info("Commands gesynct naar testserver %s", self.dev_guild)
        else:
            await self.tree.sync()
            log.info("Commands globaal gesynct (kan tot een uur duren)")

    async def close(self) -> None:
        if self.http_session:
            await self.http_session.close()
        await super().close()


class ConfirmClear(discord.ui.View):
    def __init__(self, storage: Storage, user_id: int):
        super().__init__(timeout=60)
        self.storage = storage
        self.user_id = user_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id

    @discord.ui.button(label="Ja, alles verwijderen", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, _: discord.ui.Button):
        n = self.storage.clear_locker(self.user_id)
        await interaction.response.edit_message(content=f"🗑️ {n} items verwijderd.", view=None)
        self.stop()

    @discord.ui.button(label="Annuleren", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.edit_message(content="Geannuleerd.", view=None)
        self.stop()


class Fortnite(commands.Cog):
    locker = app_commands.Group(name="locker", description="Je Fortnite-locker beheren en laten zien")

    def __init__(self, bot: FortniteBot):
        self.bot = bot
        self.api = bot.api
        self.storage = bot.storage
        self.shop_task.start()

    def cog_unload(self) -> None:
        self.shop_task.cancel()

    # ---------- achtergrondtaak: prijzen uit de shop bijhouden ----------
    @tasks.loop(minutes=30)
    async def shop_task(self) -> None:
        try:
            if time.time() - self.api._loaded_at > 6 * 3600:
                await self.api.load_cosmetics()
            shop = await self.api.fetch_shop()
        except (aiohttp.ClientError, FortniteAPIError, TimeoutError) as e:
            log.warning("Shop ophalen mislukt: %s", e)
            return
        if shop.date and shop.date != self.storage.get_meta("last_shop_date"):
            n = prices.record_shop(shop, self.storage)
            self.storage.set_meta("last_shop_date", shop.date)
            log.info("Shop van %s opgeslagen: %d prijzen", shop.date, n)

    @shop_task.before_loop
    async def _before(self) -> None:
        await self.bot.wait_until_ready()

    # ---------- autocomplete ----------
    async def ac_all(self, _: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        return [
            app_commands.Choice(name=c.label[:100], value=c.id)
            for c in self.api.search(current, limit=25)
        ]

    async def ac_own(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        q = current.lower()
        items = [self.api.get(i) for i in self.storage.get_locker(interaction.user.id)]
        items = [c for c in items if c and q in c.name.lower()]
        items.sort(key=lambda c: c.name.lower())
        return [app_commands.Choice(name=c.label[:100], value=c.id) for c in items[:25]]

    # ---------- /item ----------
    @app_commands.command(name="item", description="Info en V-bucks-prijs van een cosmetic")
    @app_commands.describe(naam="Naam van het item")
    @app_commands.autocomplete(naam=ac_all)
    async def item(self, interaction: discord.Interaction, naam: str):
        c = self.api.resolve(naam)
        if not c:
            await interaction.response.send_message(f"Geen item gevonden voor **{naam}**.", ephemeral=True)
            return
        p = prices.price_for(c, self.storage)
        e = discord.Embed(title=c.name, description=c.description or None, color=embed_color(c))
        if c.icon_url:
            e.set_thumbnail(url=c.icon_url)
        e.add_field(name="Type", value=c.type_display)
        e.add_field(name="Zeldzaamheid", value=c.series or c.rarity_display)
        price_txt = p.text if p.amount is None or p.amount == 0 else f"{p.text} V-bucks"
        if p.kind == "estimate":
            price_txt += "\n*(schatting)*"
        e.add_field(name="Prijs", value=price_txt)
        if c.introduction:
            e.add_field(name="Geïntroduceerd", value=c.introduction, inline=False)
        if c.shop_history:
            e.add_field(
                name="Item shop",
                value=f"Laatst gezien: {c.last_seen[:10]}\n{len(c.shop_history)}× in de shop geweest",
                inline=False,
            )
        e.set_footer(text=c.id)
        await interaction.response.send_message(embed=e)

    # ---------- /shop ----------
    @app_commands.command(name="shop", description="De huidige Fortnite item shop als afbeelding")
    async def shop(self, interaction: discord.Interaction):
        await interaction.response.defer(thinking=True)
        try:
            shop = await self.api.fetch_shop()
        except (aiohttp.ClientError, FortniteAPIError, TimeoutError):
            await interaction.followup.send("De shop kon niet worden opgehaald. Probeer het later opnieuw.")
            return
        prices.record_shop(shop, self.storage)

        tiles: list[Tile] = []
        seen: set[str] = set()
        for entry in shop.entries:
            main = next((i for i in entry.items if i.type != "backpack"), entry.items[0])
            if main.id in seen:
                continue
            seen.add(main.id)
            tiles.append(Tile(main, prices.Price(entry.final_price, "shop")))
        tiles.sort(key=lambda t: sort_key(t.cosmetic))
        icons = await self.api.fetch_icons([t.cosmetic for t in tiles])
        for t, icon in zip(tiles, icons):
            t.icon = icon
        date = shop.date[:10] if shop.date else ""
        buf, ext = await self.bot.loop.run_in_executor(
            None, lambda: render_grid(f"ITEM SHOP {date}", tiles, subtitle=f"{len(tiles)} items")
        )
        await interaction.followup.send(file=discord.File(buf, f"shop.{ext}"))

    # ---------- /locker ... ----------
    @locker.command(name="toevoegen", description="Voeg een item toe aan je locker")
    @app_commands.describe(item="Naam van het item")
    @app_commands.autocomplete(item=ac_all)
    async def locker_add(self, interaction: discord.Interaction, item: str):
        c = self.api.resolve(item)
        if not c:
            await interaction.response.send_message(f"Geen item gevonden voor **{item}**.", ephemeral=True)
            return
        added = self.storage.add_items(interaction.user.id, [c.id])
        msg = f"✅ **{c.name}** toegevoegd aan je locker." if added else f"**{c.name}** zat al in je locker."
        await interaction.response.send_message(msg, ephemeral=True)

    @locker.command(name="importeren", description="Voeg meerdere items tegelijk toe (gescheiden door komma's)")
    @app_commands.describe(items="Bijv: Renegade Raider, Black Knight, Raider's Revenge")
    async def locker_import(self, interaction: discord.Interaction, items: str):
        names = [n.strip() for n in items.replace("\n", ",").split(",") if n.strip()]
        found: list[Cosmetic] = []
        missing: list[str] = []
        for n in names:
            c = self.api.resolve(n)
            if c:
                found.append(c)
            else:
                missing.append(n)
        added = self.storage.add_items(interaction.user.id, [c.id for c in found])
        msg = f"✅ {added} nieuwe items toegevoegd ({len(found)} gevonden)."
        if found:
            msg += "\n" + ", ".join(c.name for c in found[:30]) + (" …" if len(found) > 30 else "")
        if missing:
            msg += f"\n❓ Niet gevonden: {', '.join(missing[:20])}"
        await interaction.response.send_message(msg[:2000], ephemeral=True)

    @locker.command(name="verwijderen", description="Haal een item uit je locker")
    @app_commands.autocomplete(item=ac_own)
    async def locker_remove(self, interaction: discord.Interaction, item: str):
        c = self.api.resolve(item)
        ok = bool(c) and self.storage.remove_item(interaction.user.id, c.id)
        msg = f"🗑️ **{c.name}** verwijderd." if ok else "Dat item zit niet in je locker."
        await interaction.response.send_message(msg, ephemeral=True)

    @locker.command(name="leegmaken", description="Verwijder alle items uit je locker")
    async def locker_clear(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            "Weet je zeker dat je je hele locker wilt leegmaken?",
            view=ConfirmClear(self.storage, interaction.user.id),
            ephemeral=True,
        )

    @locker.command(name="toon", description="Laat een locker zien als afbeelding, met V-bucks-waarde")
    @app_commands.describe(gebruiker="Van wie (standaard: jezelf)", soort="Alleen één soort item tonen")
    @app_commands.choices(soort=[
        app_commands.Choice(name="Outfits", value="outfit"),
        app_commands.Choice(name="Backblings", value="backpack"),
        app_commands.Choice(name="Pickaxes", value="pickaxe"),
        app_commands.Choice(name="Gliders", value="glider"),
        app_commands.Choice(name="Emotes", value="emote"),
        app_commands.Choice(name="Wraps", value="wrap"),
    ])
    async def locker_show(
        self,
        interaction: discord.Interaction,
        gebruiker: discord.User | None = None,
        soort: app_commands.Choice[str] | None = None,
    ):
        user = gebruiker or interaction.user
        cosmetics = [c for c in map(self.api.get, self.storage.get_locker(user.id)) if c]
        if soort:
            cosmetics = [c for c in cosmetics if c.type == soort.value]
        if not cosmetics:
            who = "Je locker" if user == interaction.user else f"De locker van {user.display_name}"
            await interaction.response.send_message(
                f"{who} is leeg. Voeg items toe met `/locker toevoegen` of `/locker importeren`.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(thinking=True)
        cosmetics.sort(key=sort_key)
        tiles = [Tile(c, prices.price_for(c, self.storage)) for c in cosmetics]
        total = prices.total_value([t.price for t in tiles])
        icons = await self.api.fetch_icons(cosmetics)
        for t, icon in zip(tiles, icons):
            t.icon = icon

        counts: dict[str, int] = {}
        for c in cosmetics:
            counts[c.type_display] = counts.get(c.type_display, 0) + 1
        subtitle = " · ".join(f"{n} {t}" for t, n in counts.items())
        title = f"LOCKER VAN {user.display_name.upper()}"
        buf, ext = await self.bot.loop.run_in_executor(
            None, lambda: render_grid(title, tiles, subtitle=subtitle, total_value=total)
        )
        estimated = sum(1 for t in tiles if t.price.kind == "estimate")
        note = f"\n-# ~ = geschatte prijs ({estimated} items)" if estimated else ""
        await interaction.followup.send(
            f"**{len(cosmetics)} items** · totale waarde **{total:,} V-bucks**".replace(",", ".") + note,
            file=discord.File(buf, f"locker.{ext}"),
        )


def main() -> None:
    from dotenv import load_dotenv

    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise SystemExit("DISCORD_TOKEN ontbreekt. Kopieer .env.example naar .env en vul je token in.")
    guild = os.getenv("DEV_GUILD_ID")
    bot = FortniteBot(
        data_dir=Path(os.getenv("DATA_DIR", "data")),
        language=os.getenv("FORTNITE_LANGUAGE", "en"),
        api_key=os.getenv("FORTNITE_API_KEY") or None,
        dev_guild=int(guild) if guild else None,
    )
    bot.run(token, log_handler=None)
