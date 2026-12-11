"""Support-A-Creator: bedankberichten als gekoppelde gebruikers V-bucks uitgeven met jouw code.

Epic vertelt een creator niet wie zijn code gebruikt. Deze bot ziet het alleen bij mensen die
zelf hun account blijvend hebben gekoppeld én met /creatorcode aanmelden hebben gekozen voor
meldingen. Elke paar minuten kijkt de bot in hun aankoopgeschiedenis (alleen lezen).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

from .epic import (
    DeviceAuth, EpicError, Purchase, _parse_time, creator_code, pretty_item, purchases,
)

from .premium import extend_premium, fmt_until

if TYPE_CHECKING:
    from .bot import FortniteBot

log = logging.getLogger(__name__)

INVALID_LOGIN = "errors.com.epicgames.account.invalid_account_credentials"
SAC_COLOR = discord.Color.from_rgb(80, 170, 255)
POINT = "🎟️"  # supporterpunt


def nl(n: int) -> str:
    return f"{n:,}".replace(",", ".")
POLL_MINUTES = 5
REFUND_WINDOW_DAYS = 31  # Epic: terugsturen kan tot 30 dagen na aankoop


def code_matches(current: str | None, code: str) -> bool:
    return bool(current) and current.strip().lower() == code.strip().lower()


def affiliate_set_time(common_core: dict) -> datetime | None:
    attrs = (common_core.get("stats") or {}).get("attributes") or {}
    return _parse_time(attrs.get("mtx_affiliate_set_time"))


def new_supported_purchases(
    common_core: dict, seen: set[str], code: str
) -> tuple[list[Purchase], list[str]]:
    """(nieuwe aankopen met jouw code, alle aankoop-ID's). Alleen aankopen ná het instellen van
    de code tellen mee, en alleen als de code nu nog steeds is ingesteld."""
    all_p = purchases(common_core)
    ids = [p.id for p in all_p]
    if not code_matches(creator_code(common_core), code):
        return [], ids
    since = affiliate_set_time(common_core)
    new = [
        p for p in all_p
        if p.id not in seen and p.vbucks > 0 and not p.refunded
        and (since is None or p.date is None or p.date >= since)
    ]
    return new, ids


def refunded_purchases(
    common_core: dict, counted: list[tuple[str, int, datetime | None]]
) -> list[str]:
    """Welke getelde aankopen zijn teruggestuurd?

    - Epic zet een refundDate bij de aankoop, of
    - de aankoop is helemaal uit de geschiedenis verdwenen ("ongedaan maken"). Dat telt alleen als
      er nog oudere aankopen in de geschiedenis staan, zodat een ingekorte lijst geen vals alarm geeft.
    """
    history = {p.id: p for p in purchases(common_core)}
    dates = [p.date for p in history.values() if p.date]
    oldest = min(dates) if dates else None
    out = []
    for pid, _, date in counted:
        p = history.get(pid)
        if p is not None:
            if p.refunded:
                out.append(pid)
        elif oldest is not None and date is not None and date > oldest:
            out.append(pid)
    return out


class CreatorCode(commands.Cog):
    group = app_commands.Group(name="creatorcode", description="Meldingen als je de creator code steunt")

    def __init__(self, bot: "FortniteBot"):
        self.bot = bot
        self.storage = bot.storage
        self.code = bot.config.creator_code
        self.channel_id = bot.config.sac_channel_id
        if self.code and self.channel_id:
            self.poll.start()

    def cog_unload(self) -> None:
        self.poll.cancel()

    # ---------- helpers ----------
    def permanent_auth(self, user_id: int) -> DeviceAuth | None:
        """Alleen blijvende koppelingen: eenmalige verlopen na 30 minuten."""
        if not self.bot.vault:
            return None
        row = self.storage.get_epic(user_id)
        if not row:
            return None
        account_id, name, device_id, secret_enc = row
        try:
            return DeviceAuth(account_id, device_id, self.bot.vault.decrypt(secret_enc), name)
        except EpicError:
            return None

    def item_names(self, template_ids: list[str]) -> list[str]:
        names = []
        for tid in template_ids:
            _, _, cid = tid.partition(":")
            c = self.bot.api.get_ci(cid) if self.bot.api and cid else None
            names.append(c.name if c else pretty_item(tid))
        return names

    async def announce(self, user_id: int, auth: DeviceAuth, purchase: Purchase,
                       gained: int = 0, balance: int | None = None) -> None:
        channel = self.bot.get_channel(self.channel_id)
        if channel is None or not hasattr(channel, "send"):
            log.warning("SAC_CHANNEL_ID %s niet gevonden", self.channel_id)
            return
        vb = self.bot.vbucks_emoji()
        text = (
            f"<@{user_id}> (**{discord.utils.escape_markdown(auth.display_name)}**), bedankt voor het "
            f"steunen van code **{discord.utils.escape_markdown(self.code)}** in de Item Shop.\n\n"
        )
        if purchase.gift_to:
            try:
                names = await self.bot.epic.account_names(auth, [purchase.gift_to])
            except (EpicError, aiohttp.ClientError, TimeoutError):
                names = {}
            to = discord.utils.escape_markdown(names.get(purchase.gift_to) or "iemand")
            text += f"Je gaf {vb} **{purchase.vbucks:,}** uit en gaf dit cadeau aan **{to}**:\n"
        else:
            text += f"Je gaf {vb} **{purchase.vbucks:,}** uit aan:\n"
        items = self.item_names(purchase.items) or ["(onbekend item)"]
        text += "\n".join(f"• **{discord.utils.escape_markdown(n)}**" for n in items[:15])
        if len(items) > 15:
            text += f"\n… en nog {len(items) - 15}"
        text = text.replace(",", ".")
        if balance is not None:
            text += f"\n\n{POINT} **+{gained}** punten · saldo: **{balance}** {POINT}"
        e = discord.Embed(description=text, color=SAC_COLOR, timestamp=purchase.date)
        await channel.send(embed=e, allowed_mentions=discord.AllowedMentions(users=True))

    async def announce_refund(self, user_id: int, vbucks: int, lost: int, balance: int) -> None:
        channel = self.bot.get_channel(self.channel_id)
        if not hasattr(channel, "send"):
            return
        text = (f"↩️ <@{user_id}> heeft een aankoop van **{nl(vbucks)}** {self.bot.vbucks_emoji()} "
                f"teruggestuurd. Die telt niet meer mee.\n\n"
                f"{POINT} **−{lost}** punten · saldo: **{balance}** {POINT}")
        if balance < 0:
            text += "\n-# Negatief saldo: eerder ingewisselde punten worden eerst weer aangevuld."
        e = discord.Embed(description=text, color=discord.Color.orange())
        await channel.send(embed=e, allowed_mentions=discord.AllowedMentions(users=False))

    async def check_user(self, user_id: int) -> None:
        state = self.storage.sac_get(user_id)
        auth = self.permanent_auth(user_id)
        if state is None:
            return
        if auth is None:  # ontkoppeld of geen blijvende koppeling meer
            self.storage.sac_disable(user_id)
            return
        seen, baseline, _ = state
        try:
            cc = await self.bot.epic.query_profile(auth, "common_core")
        except EpicError as e:
            if e.code == INVALID_LOGIN:
                self.storage.unlink_epic(user_id, auth.account_id)
                self.storage.sac_disable(user_id)
            else:
                log.info("SAC: profiel van %s ophalen mislukt: %s", user_id, e.code)
            return
        new, ids = new_supported_purchases(cc, set(seen), self.code)
        if not baseline:  # eerste keer: oude aankopen niet melden
            self.storage.sac_update(user_id, ids)
            return
        per = self.bot.config.points_per_vbucks
        self.storage.sac_update(user_id, ids)
        for p in sorted(new, key=lambda p: p.date.timestamp() if p.date else 0):
            _, before = self.storage.sac_points(user_id, per)
            if not self.storage.sac_count_purchase(user_id, p.id, p.vbucks, p.date):  # eerst tellen: nooit dubbel
                continue
            _, after = self.storage.sac_points(user_id, per)
            await self.announce(user_id, auth, p, gained=after - before, balance=after)

        # Teruggestuurde aankopen weer aftrekken
        since = datetime.now(timezone.utc) - timedelta(days=REFUND_WINDOW_DAYS)
        refunded = refunded_purchases(cc, self.storage.sac_counted(user_id, since))
        for pid in refunded:
            _, before = self.storage.sac_points(user_id, per)
            vbucks = self.storage.sac_refund(user_id, pid)
            if vbucks:
                _, after = self.storage.sac_points(user_id, per)
                await self.announce_refund(user_id, vbucks, lost=before - after, balance=after)
        if new or refunded:
            await self.sync_roles(user_id, remove=bool(refunded))

    # ---------- rangen (rollen) ----------
    def reached_tiers(self, total: int) -> list[tuple[int, int]]:
        return [(amount, role_id) for amount, role_id in self.bot.config.support_tiers if total >= amount]

    async def sync_roles(self, user_id: int, remove: bool = False) -> None:
        """Geef de supporter-rollen die iemand met zijn totaal heeft gehaald. Met remove=True
        (na een teruggestuurde aankoop) worden rollen die niet meer gehaald zijn weer afgepakt."""
        total, _ = self.storage.sac_points(user_id, self.bot.config.points_per_vbucks)
        reached = {role_id for _, role_id in self.reached_tiers(total)}
        not_reached = {rid for _, rid in self.bot.config.support_tiers} - reached
        if not reached and not remove:
            return
        for guild in self.bot.guilds:
            give = [r for rid in reached if (r := guild.get_role(rid))]
            take = [r for rid in not_reached if (r := guild.get_role(rid))] if remove else []
            if not give and not take:
                continue
            try:
                member = guild.get_member(user_id) or await guild.fetch_member(user_id)
            except (discord.NotFound, discord.HTTPException):
                continue
            missing = [r for r in give if r not in member.roles]
            extra = [r for r in take if r in member.roles]
            try:
                if missing:
                    await member.add_roles(*missing, reason=f"Supporter van code {self.code}")
                if extra:
                    await member.remove_roles(*extra, reason="Aankoop teruggestuurd: rang niet meer gehaald")
            except discord.Forbidden:
                log.warning("Geen recht om supporter-rollen te beheren in %s (Rollen beheren + rolvolgorde)",
                            guild.name)

    def status_embed(self, user: discord.abc.User, current_code: str | None, opted_in: bool) -> discord.Embed:
        cfg = self.bot.config
        vb = self.bot.vbucks_emoji()
        total, balance = self.storage.sac_points(user.id, cfg.points_per_vbucks)
        e = discord.Embed(title=f"Support-A-Creator: {self.code}", color=SAC_COLOR)
        e.set_author(name=user.display_name, icon_url=getattr(getattr(user, "display_avatar", None), "url", None))
        notes = []
        if not opted_in:
            notes.append("❌ Niet aangemeld: nieuwe aankopen tellen niet mee (`/creatorcode aanmelden`).")
        if current_code is not None and not code_matches(current_code, self.code):
            notes.append(f"⚠️ Je steunt nu {'**' + current_code + '**' if current_code else 'geen code'}.")
        if notes:
            e.description = "\n".join(notes)
        e.add_field(name="Prijzen", value=(
            f"**+1** {POINT} → voor elke **{nl(cfg.points_per_vbucks)}** {vb} uitgegeven met code **{self.code}**\n"
            f"👑 **1 maand** premium → **{nl(cfg.reward_month_points)}** {POINT}\n"
            f"👑 **1 jaar** premium → **{nl(cfg.reward_year_points)}** {POINT}"
        ), inline=False)
        rank = " ".join(f"<@&{rid}>" for _, rid in self.reached_tiers(total)) or "Nog geen rang"
        nxt = next(((a, r) for a, r in cfg.support_tiers if total < a), None)
        if nxt:
            rank += f"\n-# Volgende rang: <@&{nxt[1]}> bij {nl(nxt[0])} {vb}"
        e.add_field(name="Huidige rang", value=(
            f"{rank}\n**Saldo:** {nl(balance)} {POINT}\n**Totaal uitgegeven:** {nl(total)} {vb}"
        ), inline=False)
        e.set_footer(text=f"Gebruik code: {self.code}")
        return e

    # ---------- achtergrond ----------
    @tasks.loop(minutes=POLL_MINUTES)
    async def poll(self) -> None:
        for uid in self.storage.sac_users():
            try:
                await self.check_user(uid)
            except (aiohttp.ClientError, TimeoutError) as e:
                log.info("SAC: netwerkfout bij %s: %r", uid, e)
            except Exception:  # één gebruiker mag de rest niet tegenhouden
                log.exception("SAC: fout bij %s", uid)
            await asyncio.sleep(2)  # rustig aan richting Epic

    @poll.before_loop
    async def _before(self) -> None:
        await self.bot.wait_until_ready()

    # ---------- commando's ----------
    async def _not_configured(self, interaction: discord.Interaction) -> bool:
        if self.code and self.channel_id:
            return False
        await interaction.response.send_message(
            "Creator code-meldingen staan uit: de eigenaar moet `CREATOR_CODE` en `SAC_CHANNEL_ID` instellen.",
            ephemeral=True,
        )
        return True

    @group.command(name="aanmelden", description="Krijg een bedankbericht als je V-bucks uitgeeft met de creator code")
    @app_commands.checks.cooldown(2, 300, key=lambda i: i.user.id)
    async def opt_in(self, interaction: discord.Interaction):
        if await self._not_configured(interaction):
            return
        auth = self.permanent_auth(interaction.user.id)
        if not auth:
            await interaction.response.send_message(
                "Hiervoor is een **blijvende** koppeling nodig: de bot moet af en toe kunnen kijken of je "
                "iets hebt gekocht. Koppel met `/epic koppelen` → **Blijvend**.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            cc = await self.bot.epic.query_profile(auth, "common_core")
        except (EpicError, aiohttp.ClientError, TimeoutError):
            await interaction.followup.send("Epic gaf een fout. Probeer het later opnieuw.", ephemeral=True)
            return
        self.storage.sac_enable(interaction.user.id)
        self.storage.sac_update(interaction.user.id, [p.id for p in purchases(cc)])  # oude niet melden
        msg = (
            f"✅ Aangemeld. Als je V-bucks uitgeeft met code **{self.code}**, verschijnt er binnen "
            f"~{POLL_MINUTES} minuten een bedankbericht in <#{self.channel_id}>.\n"
            "De bot kijkt alleen naar je aankopen; hij koopt of verandert niets. "
            "Stoppen kan met `/creatorcode afmelden`."
        )
        if not code_matches(creator_code(cc), self.code):
            msg += (
                f"\n\n⚠️ Je steunt nu nog niet code **{self.code}**. Stel hem in Fortnite in: "
                "Item Shop → **Support a Creator** → vul de code in."
            )
        await interaction.followup.send(msg, ephemeral=True)

    @group.command(name="afmelden", description="Geen bedankberichten meer; de bot kijkt niet meer naar je aankopen")
    async def opt_out(self, interaction: discord.Interaction):
        ok = self.storage.sac_disable(interaction.user.id)
        await interaction.response.send_message(
            "Afgemeld: de bot kijkt niet meer naar je aankopen." if ok else "Je was niet aangemeld.",
            ephemeral=True,
        )

    @group.command(name="status", description="Je supporterkaart: rang, punten en totaal uitgegeven")
    @app_commands.describe(prive="Alleen jij ziet het resultaat")
    @app_commands.checks.cooldown(1, 30, key=lambda i: i.user.id)
    async def status(self, interaction: discord.Interaction, prive: bool = False):
        if await self._not_configured(interaction):
            return
        await interaction.response.defer(ephemeral=prive, thinking=True)
        opted_in = self.storage.sac_get(interaction.user.id) is not None
        current: str | None = None
        auth = self.permanent_auth(interaction.user.id)
        if auth:
            try:
                current = creator_code(await self.bot.epic.query_profile(auth, "common_core")) or ""
            except (EpicError, aiohttp.ClientError, TimeoutError):
                current = None  # onbekend: geen waarschuwing tonen
        await self.sync_roles(interaction.user.id)
        await interaction.followup.send(
            embed=self.status_embed(interaction.user, current, opted_in),
            ephemeral=prive, allowed_mentions=discord.AllowedMentions.none(),
        )

    @group.command(name="inwisselen", description="Wissel supporterpunten in voor premium")
    @app_commands.describe(beloning="Wat wil je hebben")
    @app_commands.choices(beloning=[
        app_commands.Choice(name="1 maand premium", value="maand"),
        app_commands.Choice(name="1 jaar premium", value="jaar"),
    ])
    @app_commands.checks.cooldown(3, 60, key=lambda i: i.user.id)
    async def redeem(self, interaction: discord.Interaction, beloning: app_commands.Choice[str]):
        if await self._not_configured(interaction):
            return
        cfg = self.bot.config
        cost, days = ((cfg.reward_month_points, 30) if beloning.value == "maand"
                      else (cfg.reward_year_points, 365))
        ok, until = self.storage.premium_until(interaction.user.id)
        if ok and until is None:
            await interaction.response.send_message("Je hebt al premium voor altijd. 👑", ephemeral=True)
            return
        if not self.storage.sac_spend_points(interaction.user.id, cost, cfg.points_per_vbucks):
            _, balance = self.storage.sac_points(interaction.user.id, cfg.points_per_vbucks)
            await interaction.response.send_message(
                f"Niet genoeg punten: je hebt **{balance}** {POINT}, nodig is **{cost}** {POINT}.", ephemeral=True)
            return
        new_until = extend_premium(self.storage, interaction.user.id, days,
                                   self.bot.user.id if self.bot.user else 0, f"{cost} punten ingewisseld")
        _, balance = self.storage.sac_points(interaction.user.id, cfg.points_per_vbucks)
        await interaction.response.send_message(
            f"👑 **{beloning.name}** ingewisseld voor {cost} {POINT}! Je hebt nu premium {fmt_until(new_until)}.\n"
            f"Resterend saldo: **{balance}** {POINT}",
            ephemeral=True,
        )

    @group.command(name="top", description="Wie heeft het meest gesteund (van de aangemelde leden)")
    @app_commands.checks.cooldown(1, 30, key=lambda i: i.user.id)
    async def top(self, interaction: discord.Interaction):
        if await self._not_configured(interaction):
            return
        rows = self.storage.sac_top(10)
        vb = self.bot.vbucks_emoji()
        lines = [f"**{i}.** <@{uid}>: {vb} {total:,}".replace(",", ".") for i, (uid, total) in enumerate(rows, 1)]
        e = discord.Embed(
            title=f"Top supporters van code {self.code}",
            description="\n".join(lines) or "Nog niemand gezien.",
            color=SAC_COLOR,
        )
        e.set_footer(text="Alleen aankopen van aangemelde leden die de bot heeft gezien")
        await interaction.response.send_message(embed=e, allowed_mentions=discord.AllowedMentions.none())
