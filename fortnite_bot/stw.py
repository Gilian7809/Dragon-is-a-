"""Epic-account koppelen en Save the World-commando's."""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import time
from typing import TYPE_CHECKING

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

from .epic import (
    DeviceAuth,
    EpicError,
    building_materials,
    mask_name,
    stw_editions,
    MissionAlert,
    extract_code,
    founders_packs,
    login_url,
    parse_friend_codes,
    parse_mission_alerts,
    summarize_campaign,
)
from .premium import premium_only

if TYPE_CHECKING:
    from .bot import FortniteBot

log = logging.getLogger(__name__)

INVALID_LOGIN = "errors.com.epicgames.account.invalid_account_credentials"
STW_COLOR = discord.Color.from_rgb(255, 170, 40)

HOW_TO_LINK = (
    "1. Log in op **epicgames.com** met je eigen account.\n"
    "2. Klik op **Inlogpagina openen** hieronder. Je ziet een stukje tekst met "
    "`authorizationCode`.\n"
    "3. Kopieer de code (32 tekens) of de hele tekst, klik op **Code invoeren** en plak hem.\n\n"
    "🔒 De bot krijgt nooit je wachtwoord. Hij bewaart alleen een versleutelde inlogsleutel. "
    "Met `/epic ontkoppelen` wordt die verwijderd, ook bij Epic.\n"
    "⚠️ Deel deze code met niemand anders: hij geeft 5 minuten toegang tot je account."
)


def _short(alert: MissionAlert) -> str:
    rewards = ", ".join(f"{q}× {n}" if q > 1 else n for n, q in alert.rewards)
    extra = f" ({alert.difficulty})" if alert.difficulty else ""
    return f"**{alert.mission}**{extra}: {rewards}"


def is_notable(alert: MissionAlert) -> bool:
    names = " ".join(n for n, _ in alert.rewards).lower()
    return alert.vbucks > 0 or "legendary" in names or "perk-up" in names


class CodeModal(discord.ui.Modal, title="Epic-account koppelen"):
    code = discord.ui.TextInput(
        label="Authorization code",
        placeholder="32 tekens, of plak de hele tekst van de pagina",
        style=discord.TextStyle.paragraph,
        max_length=500,
    )

    def __init__(self, cog: "SaveTheWorld"):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction):
        code = extract_code(self.code.value)
        if not code:
            await interaction.response.send_message(
                "Dat lijkt geen geldige code. Kopieer de 32 tekens achter `authorizationCode`.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            auth = await self.cog.bot.epic.create_device_auth(code)
        except EpicError as e:
            log.info("Koppelen mislukt voor %s: %s %s", interaction.user.id, e.code, e)
            if e.code and "authorization_code" in e.code:
                msg = ("Koppelen mislukt: de code is verlopen (hij werkt maar 5 minuten) of al "
                       "gebruikt. Open de inlogpagina opnieuw voor een nieuwe code.")
            else:
                msg = f"Koppelen mislukt: Epic gaf een fout (`{e.code or e.status}`). Probeer het later opnieuw."
            await interaction.followup.send(msg, ephemeral=True)
            return
        self.cog.save_link(interaction.user.id, auth)
        await interaction.followup.send(
            f"✅ Gekoppeld aan Epic-account **{auth.display_name or auth.account_id}**.",
            ephemeral=True,
        )


class LinkView(discord.ui.View):
    def __init__(self, cog: "SaveTheWorld"):
        super().__init__(timeout=600)
        self.cog = cog
        self.add_item(discord.ui.Button(label="Inlogpagina openen", url=login_url()))

    @discord.ui.button(label="Code invoeren", style=discord.ButtonStyle.primary)
    async def enter(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_modal(CodeModal(self.cog))


class SaveTheWorld(commands.Cog):
    epic_group = app_commands.Group(name="epic", description="Je Epic-account koppelen")
    stw = app_commands.Group(name="stw", description="Fortnite Save the World")

    def __init__(self, bot: "FortniteBot"):
        self.bot = bot
        self.storage = bot.storage
        self._world: tuple[float, list[MissionAlert]] | None = None
        if bot.stw_channel_id and bot.bot_auth:
            self.daily_post.start()

    def cog_unload(self) -> None:
        self.daily_post.cancel()

    # ---------- helpers ----------
    def save_link(self, user_id: int, auth: DeviceAuth) -> None:
        self.storage.link_epic(
            user_id, auth.account_id, auth.display_name, auth.device_id,
            self.bot.vault.encrypt(auth.secret),
        )

    def user_auth(self, user_id: int) -> DeviceAuth | None:
        row = self.storage.get_epic(user_id)
        if not row:
            return None
        account_id, name, device_id, secret_enc = row
        return DeviceAuth(account_id, device_id, self.bot.vault.decrypt(secret_enc), name)

    async def require_user_auth(self, interaction: discord.Interaction) -> DeviceAuth | None:
        if not self.bot.vault:
            await interaction.response.send_message(
                "Epic-koppeling staat uit: de eigenaar moet `ENCRYPTION_KEY` instellen.", ephemeral=True
            )
            return None
        try:
            auth = self.user_auth(interaction.user.id)
        except EpicError:
            self.storage.unlink_epic(interaction.user.id)
            auth = None
        if not auth:
            await interaction.response.send_message(
                "Koppel eerst je Epic-account met `/epic koppelen`.", ephemeral=True
            )
        return auth

    async def handle_epic_error(self, interaction: discord.Interaction, e: Exception, own: bool) -> None:
        if isinstance(e, EpicError) and e.code == INVALID_LOGIN and own:
            self.storage.unlink_epic(interaction.user.id)
            msg = "Je Epic-login is niet meer geldig (wachtwoord gewijzigd?). Koppel opnieuw met `/epic koppelen`."
        else:
            log.warning("Epic-fout: %r", e)
            msg = "Epic gaf een fout terug. Probeer het later opnieuw."
        await interaction.followup.send(msg, ephemeral=True)

    async def mission_alerts(self) -> list[MissionAlert]:
        if self._world and time.time() - self._world[0] < 600:
            return self._world[1]
        world = await self.bot.epic.world_info(self.bot.bot_auth)
        alerts = parse_mission_alerts(world)
        self._world = (time.time(), alerts)
        return alerts

    def vbucks_embed(self, alerts: list[MissionAlert]) -> discord.Embed:
        vb = [a for a in alerts if a.vbucks]
        total = sum(a.vbucks for a in vb)
        e = discord.Embed(title=f"V-bucks-missies vandaag: {total}", color=STW_COLOR)
        if not vb:
            e.description = "Vandaag geen V-bucks-missies."
        for a in sorted(vb, key=lambda a: -a.vbucks)[:25]:
            e.add_field(name=f"{a.theater}", value=_short(a), inline=False)
        e.set_footer(text="Alleen te spelen als je Save the World hebt · ververst om 00:00 UTC")
        return e

    # ---------- /epic ----------
    @epic_group.command(name="koppelen", description="Koppel je eigen Epic-account (voor /stw profiel en founders)")
    async def link(self, interaction: discord.Interaction):
        if not self.bot.vault:
            await interaction.response.send_message(
                "Epic-koppeling staat uit: de eigenaar moet `ENCRYPTION_KEY` instellen.", ephemeral=True
            )
            return
        e = discord.Embed(title="Epic-account koppelen", description=HOW_TO_LINK, color=STW_COLOR)
        await interaction.response.send_message(embed=e, view=LinkView(self), ephemeral=True)

    @epic_group.command(name="ontkoppelen", description="Verwijder je Epic-koppeling (ook bij Epic)")
    async def unlink(self, interaction: discord.Interaction):
        try:
            auth = self.user_auth(interaction.user.id) if self.bot.vault else None
        except EpicError:
            auth = None
        if not auth:
            self.storage.unlink_epic(interaction.user.id)
            await interaction.response.send_message("Je hebt geen gekoppeld account.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await self.bot.epic.delete_device_auth(auth)
            extra = ""
        except (EpicError, aiohttp.ClientError, TimeoutError):
            extra = (
                "\nDe sleutel kon niet bij Epic worden verwijderd. Doe dat zelf via "
                "epicgames.com → Account → Wachtwoord en beveiliging, of wijzig je wachtwoord."
            )
        self.storage.unlink_epic(interaction.user.id)
        await interaction.followup.send("🗑️ Je Epic-koppeling is verwijderd." + extra, ephemeral=True)

    @epic_group.command(name="status", description="Welk Epic-account is gekoppeld")
    async def status(self, interaction: discord.Interaction):
        row = self.storage.get_epic(interaction.user.id)
        msg = f"Gekoppeld aan **{row[1] or row[0]}**." if row else "Geen Epic-account gekoppeld."
        await interaction.response.send_message(msg, ephemeral=True)

    # ---------- /stw ----------
    @stw.command(name="vbucks", description="Missies met V-bucks van vandaag")
    async def vbucks(self, interaction: discord.Interaction):
        if not self.bot.bot_auth:
            await interaction.response.send_message("STW-missies staan uit (geen bot-account ingesteld).", ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        try:
            alerts = await self.mission_alerts()
        except (EpicError, aiohttp.ClientError, TimeoutError) as e:
            await self.handle_epic_error(interaction, e, own=False)
            return
        await interaction.followup.send(embed=self.vbucks_embed(alerts))

    @stw.command(name="missies", description="Mission alerts met de beste beloningen")
    @app_commands.describe(alles="Ook gewone beloningen tonen (standaard alleen V-bucks, legendary en PERK-UP)")
    async def missions(self, interaction: discord.Interaction, alles: bool = False):
        if not self.bot.bot_auth:
            await interaction.response.send_message("STW-missies staan uit (geen bot-account ingesteld).", ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        try:
            alerts = await self.mission_alerts()
        except (EpicError, aiohttp.ClientError, TimeoutError) as e:
            await self.handle_epic_error(interaction, e, own=False)
            return
        shown = alerts if alles else [a for a in alerts if is_notable(a)]
        e = discord.Embed(title="Save the World: mission alerts", color=STW_COLOR)
        by_theater: dict[str, list[str]] = {}
        for a in shown:
            by_theater.setdefault(a.theater, []).append(_short(a))
        for theater, lines in list(by_theater.items())[:25]:
            value = ""
            for line in lines:
                if len(value) + len(line) + 1 > 1000:
                    value += "\n…"
                    break
                value += line + "\n"
            e.add_field(name=theater, value=value, inline=False)
        if not shown:
            e.description = "Geen bijzondere beloningen vandaag. Gebruik `alles: True` voor alles."
        await interaction.followup.send(embed=e)

    @stw.command(name="info", description="Save the World-overzicht van je account (level, materialen, editie)")
    async def info(self, interaction: discord.Interaction):
        auth = await self.require_user_auth(interaction)
        if not auth:
            return
        await interaction.response.defer(thinking=True)
        try:
            campaign, common_core = await asyncio.gather(
                self.bot.epic.query_profile(auth, "campaign"),
                self.bot.epic.query_profile(auth, "common_core"),
            )
        except (EpicError, aiohttp.ClientError, TimeoutError) as e:
            await self.handle_epic_error(interaction, e, own=True)
            return
        try:  # rugzak met materialen; niet erg als dit mislukt
            mats = building_materials(await self.bot.epic.query_profile(auth, "theater0"))
        except (EpicError, aiohttp.ClientError, TimeoutError) as e:
            log.info("theater0 ophalen mislukt: %r", e)
            mats = None

        s = summarize_campaign(campaign)
        new_stw, editions = stw_editions(common_core, s.has_stw)
        yes, no = "✅", "❌"

        e = discord.Embed(
            title="🛡️ Save the World Information",
            description=f"Account: **{discord.utils.escape_markdown(mask_name(auth.display_name or '?'))}**",
            color=discord.Color.purple(),
        )
        stats_row = self.storage.get_account_stats(interaction.user.id)
        fav = stats_row[0].get("favorite") if stats_row else None
        fav_c = self.bot.api.get_ci(fav) if fav and self.bot.api else None
        if fav_c and fav_c.icon_url:
            e.set_thumbnail(url=fav_c.icon_url)

        if s.has_stw:
            lines = [
                f"💫 Level: {s.commander_level}",
                f"📚 Collection Book Level: {s.collection_book_level}",
                f"🕐 Collected Daily Rewards: {s.daily_reward_days} days",
            ]
            if mats:
                lines += [
                    f"🪵 Hout: x{mats['wood']}",
                    f"🧱 Steen: x{mats['stone']}",
                    f"🔩 Metaal: x{mats['metal']}",
                ]
            e.add_field(name="📊 Stats", value="\n".join(lines), inline=False)
        else:
            e.add_field(name="📊 Stats", value="Dit account heeft geen Save the World.", inline=False)

        version = [f"New Save The World: {yes if new_stw else no}"]
        version += [f"{name} {yes if has else no}" for name, has in editions]
        e.add_field(name="🎮 STW VERSION", value="\n".join(version), inline=False)
        await interaction.followup.send(embed=e)

    @stw.command(name="profiel", description="Je Save the World-profiel (gekoppeld account nodig)")
    async def profile(self, interaction: discord.Interaction):
        auth = await self.require_user_auth(interaction)
        if not auth:
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            s = summarize_campaign(await self.bot.epic.query_profile(auth, "campaign"))
        except (EpicError, aiohttp.ClientError, TimeoutError) as e:
            await self.handle_epic_error(interaction, e, own=True)
            return
        e = discord.Embed(title=f"Save the World: {auth.display_name}", color=STW_COLOR)
        if not s.has_stw:
            e.description = "Dit account heeft geen Save the World."
        else:
            e.add_field(name="Commander level", value=str(s.commander_level))
            e.add_field(name="Collection Book", value=f"level {s.collection_book_level}")
            if s.research:
                e.add_field(
                    name="Research",
                    value="\n".join(f"{k.capitalize()}: {v}" for k, v in s.research.items()),
                )
            e.add_field(name="Heroes", value=str(s.heroes))
            e.add_field(name="Schematics", value=str(s.schematics))
            e.add_field(name="Survivors", value=str(s.survivors))
            if s.daily_quests:
                e.add_field(name="Daily quests", value="\n".join(s.daily_quests[:10]), inline=False)
        await interaction.followup.send(embed=e, ephemeral=True)

    @stw.command(name="founders", description="⭐ Premium: founders-pack en ongebruikte founders codes van je account")
    @premium_only()
    async def founders(self, interaction: discord.Interaction):
        auth = await self.require_user_auth(interaction)
        if not auth:
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            packs = founders_packs(await self.bot.epic.query_profile(auth, "common_core"))
            codes = parse_friend_codes(await self.bot.epic.all_friend_codes(auth))
        except (EpicError, aiohttp.ClientError, TimeoutError) as e:
            await self.handle_epic_error(interaction, e, own=True)
            return
        e = discord.Embed(title=f"Founders: {auth.display_name}", color=discord.Color.gold())
        e.add_field(name="Founder's Pack", value="\n".join(packs) or "Geen founder", inline=False)
        if codes:
            for platform, label in (("epic", "Epic / PC"), ("xbox", "Xbox")):
                lines = [f"`{c.code}`" for c in codes if c.platform == platform]
                if lines:
                    e.add_field(name=f"{label}: {len(lines)} ongebruikt", value="\n".join(lines)[:1024], inline=False)
            e.set_footer(text="Alleen jij ziet dit bericht. Deel codes alleen met mensen die je vertrouwt.")
        else:
            e.add_field(name="Ongebruikte codes", value="Geen", inline=False)
        await interaction.followup.send(embed=e, ephemeral=True)

    # ---------- dagelijks bericht ----------
    @tasks.loop(time=dt.time(hour=0, minute=5, tzinfo=dt.timezone.utc))
    async def daily_post(self) -> None:
        channel = self.bot.get_channel(self.bot.stw_channel_id)
        if not isinstance(channel, discord.abc.Messageable):
            log.warning("STW_CHANNEL_ID %s niet gevonden", self.bot.stw_channel_id)
            return
        self._world = None
        try:
            alerts = await self.mission_alerts()
        except (EpicError, aiohttp.ClientError, TimeoutError) as e:
            log.warning("Dagelijkse STW-post mislukt: %r", e)
            return
        if any(a.vbucks for a in alerts):
            await channel.send(embed=self.vbucks_embed(alerts))

    @daily_post.before_loop
    async def _before(self) -> None:
        await self.bot.wait_until_ready()
