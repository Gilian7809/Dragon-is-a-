"""Discord-kant van de !join-wachtrij, en het starten van de Twitch-chatbot."""
from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from .twitch import ChatClient, Helix, JoinRules, TokenStore, TwitchAuth, TwitchJoinBot
from .wachtrij import Entry, Wachtrij

if TYPE_CHECKING:
    from .bot import FortniteBot

log = logging.getLogger(__name__)
JQ_COLOR = discord.Color.from_rgb(145, 70, 255)  # Twitch-paars

RESULT_TEXT = {
    "joined": "✅ Je staat in de wachtrij als **{epic}**. Gekozen wordt willekeurig, succes!",
    "updated": "✅ Je Epic-naam is aangepast naar **{epic}**.",
    "closed": "🔒 De wachtrij is nu dicht.",
    "invalid": "Dat is geen geldige Epic-naam (3-16 tekens).",
    "blocked": "Je kunt niet meedoen.",
    "cooldown": "Je hebt net gespeeld. Geef anderen ook een kans, de volgende keer weer!",
    "taken": "Die Epic-naam staat al in de wachtrij.",
    "full": "De wachtrij is vol.",
}


def is_host(interaction: discord.Interaction) -> bool:
    perms = getattr(interaction.user, "guild_permissions", None)
    owner = interaction.user.id in interaction.client.owner_ids_set  # type: ignore[attr-defined]
    return owner or bool(perms and perms.manage_guild)


class EpicNameModal(discord.ui.Modal, title="Meedoen met de custom games"):
    name = discord.ui.TextInput(label="Je Epic-naam", min_length=3, max_length=16)

    def __init__(self, cog: "JoinQueue", default: str | None):
        super().__init__()
        self.cog = cog
        if default:
            self.name.default = default[:16]

    async def on_submit(self, interaction: discord.Interaction):
        result, epic = self.cog.wachtrij.join(
            "discord", str(interaction.user.id), interaction.user.display_name, self.name.value)
        await interaction.response.send_message(RESULT_TEXT[result].format(epic=epic), ephemeral=True)


class PanelView(discord.ui.View):
    """Blijft werken na een herstart (vaste custom_id's)."""

    def __init__(self, cog: "JoinQueue"):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Meedoen", emoji="🎮", style=discord.ButtonStyle.success, custom_id="jq:join")
    async def join(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not self.cog.wachtrij.is_open:
            await interaction.response.send_message(RESULT_TEXT["closed"], ephemeral=True)
            return
        current = self.cog.wachtrij.get("discord", str(interaction.user.id))
        linked = self.cog.bot.storage.get_epic(interaction.user.id)
        default = current.epic if current else (linked[1] if linked else None)
        await interaction.response.send_modal(EpicNameModal(self.cog, default))

    @discord.ui.button(label="Afmelden", style=discord.ButtonStyle.secondary, custom_id="jq:leave")
    async def leave(self, interaction: discord.Interaction, _: discord.ui.Button):
        ok = self.cog.wachtrij.leave("discord", str(interaction.user.id))
        await interaction.response.send_message(
            "Je bent uit de wachtrij." if ok else "Je stond niet in de wachtrij.", ephemeral=True)


@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
class JoinQueue(commands.GroupCog, group_name="wachtrij", group_description="!join-wachtrij voor custom games"):
    def __init__(self, bot: "FortniteBot"):
        self.bot = bot
        cfg = bot.config
        self.wachtrij = Wachtrij(bot.storage, cfg.jq_cooldown_rounds, cfg.jq_max, cfg.jq_sub_weight)
        self.channel_id = cfg.jq_channel_id
        self.twitch: TwitchJoinBot | None = None
        self._tasks: list[asyncio.Task] = []

    async def cog_load(self) -> None:
        self.bot.add_view(PanelView(self))
        cfg = self.bot.config
        if not (cfg.twitch_client_id and cfg.twitch_channel):
            log.info("Twitch staat uit (TWITCH_CLIENT_ID / TWITCH_CHANNEL leeg)")
            return
        session = self.bot.http_session
        auth = TwitchAuth(session, cfg.twitch_client_id,
                          TokenStore(cfg.data_dir / "twitch_token.json", self.bot.vault))
        rules = JoinRules(cfg.jq_min_follow_days, cfg.jq_min_account_days, cfg.jq_subs_only)
        self.twitch = TwitchJoinBot(self.wachtrij, Helix(session, auth), cfg.twitch_channel, rules,
                                    on_pick=self.announce_pick)
        self.twitch.chat = ChatClient(session, auth, cfg.twitch_channel, self.twitch.on_message)
        self._tasks = [asyncio.create_task(self.twitch.chat.run()),
                       asyncio.create_task(self.twitch.summary_loop())]

    async def cog_unload(self) -> None:
        for t in self._tasks:
            t.cancel()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not is_host(interaction):
            await interaction.response.send_message("Alleen de host en moderators kunnen dit.", ephemeral=True)
            return False
        return True

    # ---------- gekozen spelers doorgeven ----------
    def pick_embed(self, chosen: list[Entry]) -> discord.Embed:
        lines = [f"`{i}.` **{discord.utils.escape_markdown(e.epic)}** · "
                 f"{'Twitch' if e.platform == 'twitch' else 'Discord'}: {e.mention}"
                 f"{' ⭐' if e.sub else ''}"
                 for i, e in enumerate(chosen, 1)]
        e = discord.Embed(title=f"🎉 {len(chosen)} speler(s) gekozen", description="\n".join(lines)[:4000],
                          color=JQ_COLOR)
        e.set_footer(text=f"Ronde {self.wachtrij.round} · nog {self.wachtrij.size()} in de wachtrij")
        return e

    async def announce_pick(self, chosen: list[Entry]) -> None:
        """Epic-namen alleen in het privékanaal voor de host (niet in de openbare chat)."""
        channel = self.bot.get_channel(self.channel_id) if self.channel_id else None
        if hasattr(channel, "send"):
            await channel.send(embed=self.pick_embed(chosen), allowed_mentions=discord.AllowedMentions.none())
        for e in chosen:
            if e.platform != "discord":
                continue
            try:
                user = self.bot.get_user(int(e.user_id)) or await self.bot.fetch_user(int(e.user_id))
                await user.send("🎉 Je bent gekozen voor de custom games! Je krijgt zo een uitnodiging in Fortnite "
                                f"(op je Epic-naam **{e.epic}**).")
            except (discord.HTTPException, ValueError):
                pass

    # ---------- commando's ----------
    @app_commands.command(name="paneel", description="Plaats een paneel waarmee Discord-leden zich kunnen aanmelden")
    async def panel(self, interaction: discord.Interaction):
        e = discord.Embed(
            title="🎮 Custom games: meedoen",
            description=("Druk op **Meedoen** en vul je Epic-naam in. De host kiest willekeurig spelers uit "
                         "de wachtrij. Kijk je op Twitch? Typ dan `!join JouwEpicNaam` in de chat."),
            color=JQ_COLOR,
        )
        await interaction.channel.send(embed=e, view=PanelView(self))
        await interaction.response.send_message("Paneel geplaatst.", ephemeral=True)

    @app_commands.command(name="open", description="Zet de wachtrij open")
    async def open_(self, interaction: discord.Interaction):
        self.wachtrij.set_open(True)
        if self.twitch:
            self.twitch.say("🎮 De wachtrij is open! Meedoen: !join JouwEpicNaam")
        await interaction.response.send_message("🎮 De wachtrij is open.", ephemeral=True)

    @app_commands.command(name="sluit", description="Sluit de wachtrij (aanmeldingen blijven staan)")
    async def close(self, interaction: discord.Interaction):
        self.wachtrij.set_open(False)
        if self.twitch:
            self.twitch.say(f"🔒 De wachtrij is dicht. {self.wachtrij.size()} aanmeldingen.")
        await interaction.response.send_message("🔒 De wachtrij is dicht.", ephemeral=True)

    @app_commands.command(name="kies", description="Kies willekeurig spelers uit de wachtrij")
    @app_commands.describe(aantal="Hoeveel spelers")
    async def pick(self, interaction: discord.Interaction, aantal: app_commands.Range[int, 1, 100]):
        chosen = self.wachtrij.pick(aantal)
        if not chosen:
            await interaction.response.send_message("De wachtrij is leeg.", ephemeral=True)
            return
        await interaction.response.send_message(embed=self.pick_embed(chosen), ephemeral=True)
        if self.twitch and any(e.platform == "twitch" for e in chosen):
            self.twitch.say("🎉 Gekozen: " + ", ".join(e.mention for e in chosen if e.platform == "twitch")
                            + ". Je krijgt zo een uitnodiging!")
        await self.announce_pick(chosen)

    @app_commands.command(name="toon", description="Wie staat er in de wachtrij (met Epic-namen, alleen voor jou)")
    async def show(self, interaction: discord.Interaction):
        entries = self.wachtrij.entries()
        status = "open" if self.wachtrij.is_open else "dicht"
        lines = [f"**{discord.utils.escape_markdown(e.epic)}** · {e.mention}{' ⭐' if e.sub else ''}"
                 for e in entries[:60]]
        if len(entries) > 60:
            lines.append(f"… en nog {len(entries) - 60}")
        e = discord.Embed(title=f"Wachtrij ({status}): {len(entries)} aanmeldingen",
                          description="\n".join(lines) or "Leeg.", color=JQ_COLOR)
        twitch = "uit"
        if self.twitch and self.twitch.chat:
            twitch = "verbonden" if self.twitch.chat.connected.is_set() else "niet verbonden"
        e.set_footer(text=f"Ronde {self.wachtrij.round} · Twitch: {twitch} · ⭐ = sub")
        await interaction.response.send_message(embed=e, ephemeral=True)

    @app_commands.command(name="leeg", description="Maak de wachtrij leeg")
    async def clear(self, interaction: discord.Interaction):
        n = self.wachtrij.clear()
        await interaction.response.send_message(f"Wachtrij leeggemaakt ({n} weg).", ephemeral=True)

    @app_commands.command(name="blokkeer", description="Iemand blokkeren (bijv. een streamsniper)")
    @app_commands.describe(soort="Twitch-naam, Discord-ID of Epic-naam", naam="De naam of het ID")
    @app_commands.choices(soort=[
        app_commands.Choice(name="Twitch-naam", value="twitch"),
        app_commands.Choice(name="Discord-ID", value="discord"),
        app_commands.Choice(name="Epic-naam", value="epic"),
    ])
    async def block(self, interaction: discord.Interaction, soort: app_commands.Choice[str], naam: str):
        self.wachtrij.block(soort.value, naam)
        await interaction.response.send_message(f"🚫 {soort.name} **{naam}** is geblokkeerd.", ephemeral=True)

    @app_commands.command(name="deblokkeer", description="Blokkade opheffen")
    @app_commands.choices(soort=[
        app_commands.Choice(name="Twitch-naam", value="twitch"),
        app_commands.Choice(name="Discord-ID", value="discord"),
        app_commands.Choice(name="Epic-naam", value="epic"),
    ])
    async def unblock(self, interaction: discord.Interaction, soort: app_commands.Choice[str], naam: str):
        ok = self.wachtrij.unblock(soort.value, naam)
        await interaction.response.send_message(
            f"✅ {soort.name} **{naam}** kan weer meedoen." if ok else "Die stond niet op de lijst.", ephemeral=True)

    @app_commands.command(name="geblokkeerd", description="Lijst van geblokkeerde namen")
    async def blocked(self, interaction: discord.Interaction):
        rows = self.wachtrij.blocked()
        text = "\n".join(f"{k}: **{discord.utils.escape_markdown(v)}**" for k, v in rows[:80]) or "Niemand."
        await interaction.response.send_message(text, ephemeral=True)
