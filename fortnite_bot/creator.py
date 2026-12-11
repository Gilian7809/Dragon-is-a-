"""Support-A-Creator: bedankberichten als gekoppelde gebruikers V-bucks uitgeven met jouw code.

Epic vertelt een creator niet wie zijn code gebruikt. Deze bot ziet het alleen bij mensen die
zelf hun account blijvend hebben gekoppeld én met /creatorcode aanmelden hebben gekozen voor
meldingen. Elke paar minuten kijkt de bot in hun aankoopgeschiedenis (alleen lezen).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import TYPE_CHECKING

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

from .epic import (
    DeviceAuth, EpicError, Purchase, _parse_time, creator_code, pretty_item, purchases,
)

if TYPE_CHECKING:
    from .bot import FortniteBot

log = logging.getLogger(__name__)

INVALID_LOGIN = "errors.com.epicgames.account.invalid_account_credentials"
SAC_COLOR = discord.Color.from_rgb(80, 170, 255)
POLL_MINUTES = 5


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
        if p.id not in seen and p.vbucks > 0 and (since is None or p.date is None or p.date >= since)
    ]
    return new, ids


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

    async def announce(self, user_id: int, auth: DeviceAuth, purchase: Purchase) -> None:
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
        e = discord.Embed(description=text.replace(",", "."), color=SAC_COLOR, timestamp=purchase.date)
        await channel.send(embed=e, allowed_mentions=discord.AllowedMentions(users=True))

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
                self.storage.unlink_epic(user_id)
                self.storage.sac_disable(user_id)
            else:
                log.info("SAC: profiel van %s ophalen mislukt: %s", user_id, e.code)
            return
        new, ids = new_supported_purchases(cc, set(seen), self.code)
        if not baseline:  # eerste keer: oude aankopen niet melden
            self.storage.sac_update(user_id, ids)
            return
        for p in sorted(new, key=lambda p: p.date.timestamp() if p.date else 0):
            await self.announce(user_id, auth, p)
        self.storage.sac_update(user_id, ids, add_total=sum(p.vbucks for p in new))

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

    @group.command(name="status", description="Steun je de creator code, en ben je aangemeld?")
    @app_commands.checks.cooldown(1, 60, key=lambda i: i.user.id)
    async def status(self, interaction: discord.Interaction):
        if await self._not_configured(interaction):
            return
        state = self.storage.sac_get(interaction.user.id)
        lines = ["✅ Aangemeld voor bedankberichten." if state else "❌ Niet aangemeld (`/creatorcode aanmelden`)."]
        if state and state[2]:
            lines.append(f"Via de bot gezien: {self.bot.vbucks_emoji()} **{state[2]:,}** uitgegeven met de code.".replace(",", "."))
        auth = self.permanent_auth(interaction.user.id)
        if auth:
            await interaction.response.defer(ephemeral=True, thinking=True)
            try:
                current = creator_code(await self.bot.epic.query_profile(auth, "common_core"))
                lines.append(
                    f"✅ Je steunt code **{self.code}**." if code_matches(current, self.code)
                    else f"⚠️ Je steunt nu {'**' + current + '**' if current else 'geen code'}, niet **{self.code}**."
                )
            except (EpicError, aiohttp.ClientError, TimeoutError):
                lines.append("Kon je huidige code niet bij Epic opvragen.")
            await interaction.followup.send("\n".join(lines), ephemeral=True)
        else:
            await interaction.response.send_message("\n".join(lines), ephemeral=True)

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
