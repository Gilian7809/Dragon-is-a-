"""De Discord-bot: slash commands voor items, de shop en lockers."""
from __future__ import annotations

import asyncio
import itertools
import logging
from io import BytesIO
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

from . import prices
from .api import FortniteAPI, FortniteAPIError
from .epic import (
    DeviceAuth, EpicClient, EpicError, Vault, account_stats, favorite_outfit, locker_item_ids,
)
from .models import Cosmetic, Shop
from .render import RARITY_COLORS, Tile, render_grid, sort_key
from .storage import Storage
from .premium import NotOwner, NotPremium, Premium
from .stw import SaveTheWorld
from .creator import CreatorCode
from .wishlist import Wishlist
from .joinqueue import JoinQueue, JoinQueuePublic

log = logging.getLogger(__name__)


def embed_color(c: Cosmetic) -> discord.Color:
    light, _ = RARITY_COLORS.get(c.rarity, RARITY_COLORS["epic"])
    return discord.Color.from_rgb(*light)


@dataclass
class Config:
    token: str
    data_dir: Path = Path("data")
    language: str = "en"
    api_key: str | None = None
    dev_guild: int | None = None
    owner_ids: set[int] = field(default_factory=set)
    encryption_key: str | None = None
    bot_auth: DeviceAuth | None = None
    stw_channel_id: int | None = None
    premium_info: str | None = None
    creator_code: str | None = None
    sac_channel_id: int | None = None
    wishlist_channel_id: int | None = None
    points_per_vbucks: int = 100          # 1 punt per zoveel V-bucks met je code
    reward_month_points: int = 250        # punten voor 1 maand premium
    reward_year_points: int = 2500        # punten voor 1 jaar premium
    support_tiers: list[tuple[int, int]] = field(default_factory=list)  # (V-bucks, rol-ID)
    # !join-wachtrij (Twitch + Discord)
    twitch_client_id: str | None = None
    twitch_channel: str | None = None
    jq_channel_id: int | None = None      # privékanaal waar de gekozen Epic-namen komen
    jq_min_follow_days: int = 7
    jq_min_account_days: int = 30
    jq_subs_only: bool = False
    jq_cooldown_rounds: int = 1           # na gekozen worden zoveel rondes overslaan
    jq_sub_weight: int = 1                # 2 = subs hebben 2x zoveel kans
    jq_max: int = 1000
    jq_verified_only: bool = False        # alleen geverifieerde Epic-namen (via Epic-koppeling)

    @classmethod
    def from_env(cls) -> "Config":
        def opt_int(name: str) -> int | None:
            v = os.getenv(name, "").strip()
            return int(v) if v else None

        def opt_int_default(name: str, default: int) -> int:
            v = opt_int(name)
            return default if v is None else v  # 0 mag (= uit)

        token = os.getenv("DISCORD_TOKEN", "").strip()
        if not token:
            raise SystemExit("DISCORD_TOKEN ontbreekt. Kopieer .env.example naar .env en vul je token in.")
        bot_auth = None
        acc, dev, sec = (os.getenv(k, "").strip() for k in
                         ("EPIC_BOT_ACCOUNT_ID", "EPIC_BOT_DEVICE_ID", "EPIC_BOT_SECRET"))
        if acc and dev and sec:
            bot_auth = DeviceAuth(acc, dev, sec, "bot")
        return cls(
            token=token,
            data_dir=Path(os.getenv("DATA_DIR") or "data"),
            language=os.getenv("FORTNITE_LANGUAGE") or "en",
            api_key=os.getenv("FORTNITE_API_KEY") or None,
            dev_guild=opt_int("DEV_GUILD_ID"),
            owner_ids={int(x) for x in os.getenv("OWNER_IDS", "").replace(" ", "").split(",") if x},
            encryption_key=os.getenv("ENCRYPTION_KEY") or None,
            bot_auth=bot_auth,
            stw_channel_id=opt_int("STW_CHANNEL_ID"),
            premium_info=os.getenv("PREMIUM_INFO") or None,
            creator_code=(os.getenv("CREATOR_CODE") or "").strip() or None,
            sac_channel_id=opt_int("SAC_CHANNEL_ID"),
            wishlist_channel_id=opt_int("WISHLIST_CHANNEL_ID"),
            points_per_vbucks=opt_int("POINTS_PER_VBUCKS") or 100,
            reward_month_points=opt_int("REWARD_MONTH_POINTS") or 250,
            reward_year_points=opt_int("REWARD_YEAR_POINTS") or 2500,
            support_tiers=parse_tiers(os.getenv("SUPPORT_TIERS", "")),
            twitch_client_id=(os.getenv("TWITCH_CLIENT_ID") or "").strip() or None,
            twitch_channel=(os.getenv("TWITCH_CHANNEL") or "").strip().lstrip("#").lower() or None,
            jq_channel_id=opt_int("JOIN_CHANNEL_ID"),
            jq_min_follow_days=opt_int_default("JOIN_MIN_FOLLOW_DAYS", 7),
            jq_min_account_days=opt_int_default("JOIN_MIN_ACCOUNT_DAYS", 30),
            jq_subs_only=os.getenv("JOIN_SUBS_ONLY", "").strip().lower() in ("1", "true", "ja", "yes"),
            jq_cooldown_rounds=opt_int_default("JOIN_COOLDOWN_ROUNDS", 1),
            jq_sub_weight=opt_int_default("JOIN_SUB_WEIGHT", 1),
            jq_max=opt_int_default("JOIN_MAX", 1000),
            jq_verified_only=os.getenv("JOIN_VERIFIED_ONLY", "").strip().lower() in ("1", "true", "ja", "yes"),
        )


def parse_tiers(text: str) -> list[tuple[int, int]]:
    """'1000:111,5000:222' -> [(1000, 111), (5000, 222)], gesorteerd op bedrag."""
    tiers = []
    for part in text.replace(" ", "").split(","):
        if ":" in part:
            amount, role = part.split(":", 1)
            if amount.isdigit() and role.isdigit():
                tiers.append((int(amount), int(role)))
    return sorted(tiers)


class FortniteBot(commands.Bot):
    def __init__(self, config: Config):
        super().__init__(command_prefix=commands.when_mentioned, intents=discord.Intents.default())
        self.config = config
        self.data_dir = config.data_dir
        self.storage = Storage(config.data_dir / "bot.db")
        self.owner_ids_set: set[int] = set(config.owner_ids)
        self.vault = Vault(config.encryption_key) if config.encryption_key else None
        self.bot_auth = config.bot_auth
        self.stw_channel_id = config.stw_channel_id
        self.premium_info = config.premium_info
        self.http_session: aiohttp.ClientSession | None = None
        self.api: FortniteAPI | None = None
        self.epic: EpicClient | None = None
        self.current_shop: Shop | None = None
        self.tree.on_error = self.on_app_command_error

    async def setup_hook(self) -> None:
        self.http_session = aiohttp.ClientSession()
        self.api = FortniteAPI(self.http_session, self.data_dir / "cache",
                               self.config.language, self.config.api_key)
        self.epic = EpicClient(self.http_session)
        await self.api.load_cosmetics()

        if not self.owner_ids_set:  # standaard: eigenaar van de Discord-applicatie
            app = await self.application_info()
            if app.team:
                self.owner_ids_set = {m.id for m in app.team.members}
            else:
                self.owner_ids_set = {app.owner.id}
        if not self.vault:
            log.warning("ENCRYPTION_KEY ontbreekt: /epic koppelen staat uit")
        if not self.bot_auth:
            log.warning("EPIC_BOT_* ontbreekt: /stw vbucks en /stw missies staan uit")

        await self.add_cog(Fortnite(self))
        await self.add_cog(SaveTheWorld(self))
        await self.add_cog(Premium(self))
        await self.add_cog(CreatorCode(self))
        await self.add_cog(Wishlist(self))
        queue = JoinQueue(self)
        await self.add_cog(queue)
        await self.add_cog(JoinQueuePublic(queue))
        if self.config.dev_guild:
            guild = discord.Object(id=self.config.dev_guild)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            log.info("Commands gesynct naar testserver %s", self.config.dev_guild)
        else:
            await self.tree.sync()
            log.info("Commands globaal gesynct (kan tot een uur duren)")

    @staticmethod
    def vbucks_emoji() -> str:
        return vb()

    async def on_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        if isinstance(error, app_commands.CommandInvokeError) and isinstance(error.original, NotPremium):
            error = error.original  # premium-check binnen een commando
        if isinstance(error, NotPremium):
            msg = "⭐ Dit is een premium-functie."
            if self.premium_info:
                msg += f"\n{self.premium_info}"
        elif isinstance(error, app_commands.CommandOnCooldown):
            msg = f"⏳ Even wachten: je kunt dit over {int(error.retry_after) + 1} seconden weer gebruiken."
        elif isinstance(error, NotOwner):
            msg = "Alleen de eigenaar van de bot kan dit gebruiken."
        else:
            log.error("Fout in /%s", interaction.command and interaction.command.qualified_name,
                      exc_info=error)
            msg = "Er ging iets mis. Probeer het later opnieuw."
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)

    async def close(self) -> None:
        if self.http_session:
            await self.http_session.close()
        await super().close()


class RateLimit:
    """Eenvoudige limiet per gebruiker die alleen gelukte acties meetelt."""

    def __init__(self, seconds: int):
        self.seconds = seconds
        self.last: dict[int, float] = {}

    def retry_after(self, user_id: int) -> int:
        left = self.last.get(user_id, 0) + self.seconds - time.time()
        return int(left) if left > 0 else 0

    def hit(self, user_id: int) -> None:
        self.last[user_id] = time.time()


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
        self.sync_limit = RateLimit(300)  # 1x per 5 minuten per persoon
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
        self.bot.current_shop = shop
        is_new = bool(shop.date) and shop.date != self.storage.get_meta("last_shop_date")
        if is_new:
            n = prices.record_shop(shop, self.storage)
            self.storage.set_meta("last_shop_date", shop.date)
            log.info("Shop van %s opgeslagen: %d prijzen", shop.date, n)
            self.bot.dispatch("new_fortnite_shop", shop)  # o.a. voor verlanglijstjes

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
    @app_commands.checks.cooldown(1, 30, key=lambda i: i.user.id)
    async def shop(self, interaction: discord.Interaction):
        await interaction.response.defer(thinking=True)
        try:
            shop = await self.api.fetch_shop()
        except (aiohttp.ClientError, FortniteAPIError, TimeoutError):
            await interaction.followup.send("De shop kon niet worden opgehaald. Probeer het later opnieuw.")
            return
        prices.record_shop(shop, self.storage)
        self.bot.current_shop = shop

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
        buf, ext = await asyncio.to_thread(
            lambda: render_grid(f"ITEM SHOP {date}", tiles, subtitle=f"{len(tiles)} items")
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
    @app_commands.checks.cooldown(1, 30, key=lambda i: i.user.id)
    @app_commands.describe(
        gebruiker="Van wie (standaard: jezelf)",
        soort="Alleen één soort item tonen",
        prive="Alleen jij ziet het resultaat",
    )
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
        prive: bool = False,
    ):
        user = gebruiker or interaction.user
        cosmetics = [c for c in map(self.api.get, self.storage.get_locker(user.id)) if c]
        if soort:
            cosmetics = [c for c in cosmetics if c.type == soort.value]
        if not cosmetics:
            who = "Je locker" if user == interaction.user else f"De locker van {user.display_name}"
            await interaction.response.send_message(
                f"{who} is leeg. Haal je echte locker op met `/locker synchroniseren`, of voeg items toe "
                "met `/locker toevoegen`.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(thinking=True, ephemeral=prive)
        cosmetics.sort(key=sort_key)
        all_prices = [prices.price_for(c, self.storage) for c in cosmetics]
        name = user.display_name.upper()
        groups = split_locker(cosmetics)

        own = user.id == interaction.user.id
        embed = self.locker_embed(user, cosmetics, all_prices, len(groups), own=own)
        # Eerst de kaart met de waarde (Discord zet bijlagen altijd boven een kaart in hetzelfde
        # bericht), daarna de afbeeldingen in een eigen bericht eronder.
        await interaction.followup.send(embed=embed, ephemeral=prive)

        multi = len(groups) > 1
        rendered: list[tuple[BytesIO, str]] = []
        for i, (label, chunk) in enumerate(groups):
            tiles = [Tile(c, prices.price_for(c, self.storage)) for c in chunk]
            for t, icon in zip(tiles, await self.api.fetch_icons(chunk)):
                t.icon = icon
            title = f"LOCKER VAN {name}" + (f" · {label}" if label else "")
            counts: dict[str, int] = {}
            for c in chunk:
                counts[c.type_display] = counts.get(c.type_display, 0) + 1
            subtitle = " · ".join(f"{n} {t}" for t, n in counts.items())
            value = prices.total_value([t.price for t in tiles])
            buf, ext = await asyncio.to_thread(
                lambda: render_grid(title, tiles, subtitle=subtitle, total_value=value, jpeg=multi)
            )
            rendered.append((buf, f"locker_{i + 1}.{ext}"))

        # Zo veel mogelijk afbeeldingen in één bericht (max. 10 en onder de uploadlimiet)
        limit = upload_limit(interaction)
        batches = pack_files([b.getbuffer().nbytes for b, _ in rendered], limit=limit)
        for batch in batches:
            files = [discord.File(rendered[i][0], rendered[i][1]) for i in batch]
            await interaction.followup.send(files=files, ephemeral=prive)

    def locker_embed(
        self, user: discord.abc.User, cosmetics: list[Cosmetic], all_prices: list[prices.Price],
        images: int, own: bool = True,
    ) -> discord.Embed:
        stats_row = self.storage.get_account_stats(user.id)
        stats, synced = stats_row if stats_row else ({}, None)
        if not own:  # privacy: Epic-naam, gekochte V-bucks en saldo alleen bij je eigen locker
            stats = {"favorite": stats.get("favorite")}
        total = prices.total_value(all_prices)
        estimated = sum(1 for p in all_prices if p.kind == "estimate")
        not_for_sale = sum(1 for p in all_prices if p.kind == "unavailable")

        e = discord.Embed(title="LOCKER", color=discord.Color.gold())
        e.set_author(name=stats.get("epic_name") or user.display_name, icon_url=user.display_avatar.url)
        fav = self.api.get_ci(stats["favorite"]) if stats.get("favorite") else None
        if not fav:  # anders: de zeldzaamste outfit
            fav = next((c for c in cosmetics if c.type == "outfit"), None)
        if fav and fav.icon_url:
            e.set_thumbnail(url=fav.icon_url)

        worth = f"{vb()} **{nl(total)}**"
        if estimated:
            worth += f"\n-# {nl(estimated)} items geschat, {nl(not_for_sale)} niet te koop"
        e.add_field(name="Account Worth", value=worth, inline=False)

        counts: dict[str, int] = {}
        for c in cosmetics:
            counts[c.type_display] = counts.get(c.type_display, 0) + 1
        top = sorted(counts.items(), key=lambda kv: -kv[1])[:6]
        e.add_field(
            name=f"Items: {nl(len(cosmetics))}",
            value="\n".join(f"{t}: {nl(n)}" for t, n in top),
            inline=False,
        )

        packs = stats.get("vbucks_packs") or []
        if packs:
            lines = [f"{vb()} {nl(a)} × {n}" for a, n in sorted(packs, key=lambda p: -p[0])]
            lines.append(f"**Totaal: {vb()} {nl(sum(a * n for a, n in packs))}**")
            e.add_field(name="Gekochte V-bucks", value="\n".join(lines), inline=False)
        if "vbucks_balance" in stats:
            e.add_field(name="V-bucks saldo", value=f"{vb()} {nl(stats['vbucks_balance'])}", inline=False)

        footer = "Waarde = shopprijzen; ~ = geschat"
        if images > 1:
            footer += f" · {images} afbeeldingen"
        if synced:
            footer += " · gesynchroniseerd"
            e.timestamp = synced
        e.set_footer(text=footer)
        return e

    @locker.command(name="synchroniseren", description="Haal je echte locker op van je gekoppelde Epic-account")
    async def locker_sync(self, interaction: discord.Interaction):
        stw = self.bot.get_cog("SaveTheWorld")
        auth = await stw.require_user_auth(interaction)
        if not auth:
            return
        wait = self.sync_limit.retry_after(interaction.user.id)
        if wait:
            await interaction.response.send_message(
                f"⏳ Je hebt net gesynchroniseerd. Probeer het over {wait // 60 + 1} minuten opnieuw.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            athena = await self.bot.epic.query_profile(auth, "athena")
        except (EpicError, aiohttp.ClientError, TimeoutError) as e:
            await stw.handle_epic_error(interaction, e, own=True)
            return
        found = [c for c in map(self.api.get_ci, locker_item_ids(athena)) if c]
        unique = list({c.id: c for c in found}.values())
        self.storage.replace_locker(interaction.user.id, [c.id for c in unique])

        stats = {"epic_name": auth.display_name, "favorite": favorite_outfit(athena)}
        try:  # gekochte V-bucks en saldo; niet erg als dit mislukt
            acc = account_stats(await self.bot.epic.query_profile(auth, "common_core"))
            stats.update(vbucks_packs=acc.vbucks_packs, vbucks_balance=acc.vbucks_balance)
        except (EpicError, aiohttp.ClientError, TimeoutError) as e:
            log.info("common_core ophalen mislukt: %r", e)
        self.storage.set_account_stats(interaction.user.id, stats)
        self.sync_limit.hit(interaction.user.id)
        counts: dict[str, int] = {}
        for c in unique:
            counts[c.type_display] = counts.get(c.type_display, 0) + 1
        top = sorted(counts.items(), key=lambda kv: -kv[1])[:8]
        await interaction.followup.send(
            f"✅ Locker van **{auth.display_name}** gesynchroniseerd: **{len(unique)} items**.\n"
            + " · ".join(f"{n} {t}" for t, n in top)
            + "\nBekijk hem met `/locker toon`.",
            ephemeral=True,
        )


def vb() -> str:
    """V-bucks-icoon in berichten. Eigen emoji instellen via VBUCKS_EMOJI in .env."""
    return os.getenv("VBUCKS_EMOJI") or "💰"


def nl(n: int) -> str:
    """1226400 -> '1.226.400'"""
    return f"{n:,}".replace(",", ".")


LOCKER_CHUNK = 300  # max. tegels per afbeelding
MAX_FILES_PER_MESSAGE = 10  # Discord-limiet


def upload_limit(interaction: discord.Interaction) -> int:
    """Uploadlimiet per bericht in bytes, met wat marge (standaard 10 MB, meer op geboostte servers)."""
    limit = interaction.guild.filesize_limit if interaction.guild else 10 * 1024 * 1024
    return int(max(limit, 10 * 1024 * 1024) * 0.95)


def pack_files(sizes: list[int], limit: int, max_files: int = MAX_FILES_PER_MESSAGE) -> list[list[int]]:
    """Verdeel bestanden (op volgorde) over zo weinig mogelijk berichten."""
    batches: list[list[int]] = [[]]
    total = 0
    for i, size in enumerate(sizes):
        batch = batches[-1]
        if batch and (len(batch) >= max_files or total + size > limit):
            batches.append([])
            batch, total = batches[-1], 0
        batch.append(i)
        total += size
    return batches if batches[0] else []


def split_locker(cosmetics: list[Cosmetic]) -> list[tuple[str, list[Cosmetic]]]:
    """Kleine locker: één afbeelding. Grote locker: per soort, en grote soorten in delen."""
    if len(cosmetics) <= LOCKER_CHUNK:
        return [("", cosmetics)]
    groups: list[tuple[str, list[Cosmetic]]] = []
    for _, items in itertools.groupby(cosmetics, key=lambda c: c.type):
        items = list(items)
        label = items[0].type_display.upper()
        parts = [items[i:i + LOCKER_CHUNK] for i in range(0, len(items), LOCKER_CHUNK)]
        for n, part in enumerate(parts, 1):
            groups.append((label + (f" ({n}/{len(parts)})" if len(parts) > 1 else ""), part))
    return groups


def main() -> None:
    from dotenv import load_dotenv

    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = Config.from_env()
    FortniteBot(config).run(config.token, log_handler=None)
