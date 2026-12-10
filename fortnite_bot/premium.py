"""Premium: handmatig uitdelen door de eigenaar(s) van de bot."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

if TYPE_CHECKING:
    from .bot import FortniteBot


class NotPremium(app_commands.CheckFailure):
    pass


class NotOwner(app_commands.CheckFailure):
    pass


def is_premium(bot: "FortniteBot", user_id: int) -> bool:
    if user_id in bot.owner_ids_set:
        return True
    ok, _ = bot.storage.premium_until(user_id)
    return ok


def premium_only():
    async def pred(interaction: discord.Interaction) -> bool:
        if not is_premium(interaction.client, interaction.user.id):  # type: ignore[arg-type]
            raise NotPremium()
        return True

    return app_commands.check(pred)


def owner_only():
    async def pred(interaction: discord.Interaction) -> bool:
        if interaction.user.id not in interaction.client.owner_ids_set:  # type: ignore[attr-defined]
            raise NotOwner()
        return True

    return app_commands.check(pred)


def fmt_until(until: datetime | None) -> str:
    return "voor altijd" if until is None else f"tot {discord.utils.format_dt(until, 'D')}"


class Premium(commands.Cog):
    premium = app_commands.Group(name="premium", description="Premium-status")
    beheer = app_commands.Group(
        name="premiumbeheer",
        description="Premium uitdelen en intrekken (alleen voor de eigenaar van de bot)",
        default_permissions=discord.Permissions(administrator=True),
    )

    def __init__(self, bot: "FortniteBot"):
        self.bot = bot
        self.storage = bot.storage

    @premium.command(name="status", description="Bekijk of je premium hebt")
    async def status(self, interaction: discord.Interaction):
        uid = interaction.user.id
        if uid in self.bot.owner_ids_set:
            msg = "👑 Je bent eigenaar van de bot en hebt alle premium-functies."
        else:
            ok, until = self.storage.premium_until(uid)
            if ok:
                msg = f"⭐ Je hebt premium {fmt_until(until)}."
            elif until:
                msg = f"Je premium is verlopen op {discord.utils.format_dt(until, 'D')}."
            else:
                msg = "Je hebt geen premium."
            if not ok and self.bot.premium_info:
                msg += f"\n{self.bot.premium_info}"
        await interaction.response.send_message(msg, ephemeral=True)

    @beheer.command(name="geven", description="Geef iemand premium")
    @app_commands.describe(
        gebruiker="Wie krijgt premium",
        dagen="Aantal dagen (leeg of 0 = voor altijd). Bestaand premium wordt verlengd.",
        notitie="Bijv. hoe en wanneer er betaald is",
    )
    @owner_only()
    async def give(
        self,
        interaction: discord.Interaction,
        gebruiker: discord.User,
        dagen: app_commands.Range[int, 0, 3650] = 0,
        notitie: str | None = None,
    ):
        until = None
        if dagen:
            ok, current = self.storage.premium_until(gebruiker.id)
            start = current if ok and current else datetime.now(timezone.utc)
            until = start + timedelta(days=dagen)
        self.storage.grant_premium(gebruiker.id, until, interaction.user.id, notitie)
        await interaction.response.send_message(
            f"⭐ {gebruiker.mention} heeft nu premium {fmt_until(until)}.", ephemeral=True
        )

    @beheer.command(name="afnemen", description="Neem iemands premium af")
    @owner_only()
    async def revoke(self, interaction: discord.Interaction, gebruiker: discord.User):
        ok = self.storage.revoke_premium(gebruiker.id)
        msg = f"Premium van {gebruiker.mention} ingetrokken." if ok else f"{gebruiker.mention} had geen premium."
        await interaction.response.send_message(msg, ephemeral=True)

    @beheer.command(name="lijst", description="Iedereen met premium")
    @owner_only()
    async def list_(self, interaction: discord.Interaction):
        rows = self.storage.list_premium()
        now = datetime.now(timezone.utc)
        lines = []
        for uid, until, note in rows:
            mark = "✅" if until is None or until > now else "⌛"
            lines.append(f"{mark} <@{uid}> {fmt_until(until)}" + (f" — {note}" if note else ""))
        text = "\n".join(lines) or "Nog niemand heeft premium."
        await interaction.response.send_message(text[:2000], ephemeral=True)
