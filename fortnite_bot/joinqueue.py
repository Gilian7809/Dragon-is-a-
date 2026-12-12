"""Discord-kant van de !join-wachtrij, en het starten van de Twitch-chatbot."""
from __future__ import annotations

import asyncio
import logging
import secrets
import time
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

import aiohttp

from .twitch import ChatClient, ChatMessage, Helix, JoinRules, TokenStore, TwitchAuth, TwitchError, TwitchJoinBot
from .wachtrij import Entry, Wachtrij, new_key

if TYPE_CHECKING:
    from .bot import FortniteBot

log = logging.getLogger(__name__)
JQ_COLOR = discord.Color.from_rgb(145, 70, 255)  # Twitch-paars
LINK_MINUTES = 10


def key_text(key: str, rnd: int, markdown: bool = True) -> str:
    k = f"`{key}`" if markdown else key
    return (f"🎉 Je bent gekozen voor ronde {rnd} van de custom games! Custom key: {k} . "
            "Kies in Fortnite de modus of het eiland dat de streamer noemt, vul deze key in bij "
            "Custom Matchmaking en ready up. Deel de key met niemand.")

RESULT_TEXT = {
    "joined": "✅ Je staat in de wachtrij als **{epic}**. Gekozen wordt willekeurig, succes!",
    "updated": "✅ Je Epic-naam is aangepast naar **{epic}**.",
    "closed": "🔒 De wachtrij is nu dicht.",
    "invalid": "Dat is geen geldige Epic-naam (3-16 tekens).",
    "unverified": ("Alleen spelers met een bevestigde Epic-naam kunnen meedoen. Koppel je Epic-account met "
                   "`/epic koppelen` (eenmalig is genoeg) en gebruik daarna `/customs registreren`."),
    "blocked": "Je kunt niet meedoen.",
    "cooldown": "Je hebt net gespeeld. Geef anderen ook een kans, de volgende keer weer!",
    "taken": "Die Epic-naam staat al in de wachtrij.",
    "full": "De wachtrij is vol.",
}


def linked_epic_name(bot, discord_id: int) -> str | None:
    """Epic-naam van een gekoppeld account (blijvend, of een eenmalige koppeling die nog loopt)."""
    stw = bot.get_cog("SaveTheWorld")
    temp = getattr(stw, "temp_sessions", {}).get(discord_id) if stw else None
    if temp and not temp.temp_expired and temp.display_name:
        return temp.display_name
    row = bot.storage.get_epic(discord_id)
    return row[1] if row and row[1] else None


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
        linked = linked_epic_name(self.cog.bot, interaction.user.id)
        verified = bool(linked) and " ".join(self.name.value.split()).lower() == linked.lower()
        result, epic = self.cog.wachtrij.join(
            "discord", str(interaction.user.id), interaction.user.display_name, self.name.value, verified=verified)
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
        q = self.cog.wachtrij
        reg = q.registration(interaction.user.id)
        if reg:  # geregistreerd: meteen meedoen, zonder naam in te typen
            result, epic = q.join("discord", str(interaction.user.id), interaction.user.display_name,
                                  reg[0], verified=reg[1])
            await interaction.response.send_message(RESULT_TEXT[result].format(epic=epic), ephemeral=True)
            return
        current = q.get("discord", str(interaction.user.id))
        default = current.epic if current else linked_epic_name(self.cog.bot, interaction.user.id)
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
        self.wachtrij = Wachtrij(bot.storage, cfg.jq_cooldown_rounds, cfg.jq_max, cfg.jq_sub_weight,
                                 cfg.jq_verified_only)
        self.channel_id = cfg.jq_channel_id
        self.twitch: TwitchJoinBot | None = None
        self.helix: Helix | None = None
        self._tasks: list[asyncio.Task] = []
        self.link_codes: dict[str, tuple[int, float]] = {}  # code -> (discord_id, verloopt)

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
        self.helix = Helix(session, auth)
        self.twitch = TwitchJoinBot(self.wachtrij, self.helix, cfg.twitch_channel, rules,
                                    on_pick=self.after_pick, on_link=self.link_from_chat)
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

    # ---------- gekozen spelers en de key ----------
    def pick_embed(self, chosen: list[Entry], key: str, status: dict[str, str] | None = None) -> discord.Embed:
        status = status or {}
        session = self.wachtrij.session()
        lines = [f"`{i}.` **{discord.utils.escape_markdown(e.epic)}** · "
                 f"{self.wachtrij.games(e.platform, e.user_id, session)}e keer · "
                 f"{'Twitch' if e.platform == 'twitch' else 'Discord'}: {e.mention}"
                 f"{' ⭐' if e.sub else ''}{' ✅' if e.verified else ''} {status.get(e.platform + e.user_id, '')}"
                 for i, e in enumerate(chosen, 1)]
        e = discord.Embed(title=f"🎉 {len(chosen)} speler(s) gekozen · ronde {self.wachtrij.round}",
                          description="\n".join(lines)[:4000], color=JQ_COLOR)
        e.add_field(name="Custom key", value=f"||`{key}`||", inline=False)
        e.set_footer(text=f"Nog {self.wachtrij.size()} in de wachtrij · ✅ = Epic-naam bevestigd · "
                              "✉️ = key bezorgd · ⚠️ = niet bezorgd")
        return e

    async def dm(self, discord_id: int, text: str) -> bool:
        try:
            user = self.bot.get_user(discord_id) or await self.bot.fetch_user(discord_id)
            await user.send(text)
            return True
        except (discord.HTTPException, ValueError):
            return False

    async def deliver_key(self, chosen: list[Entry], key: str) -> dict[str, str]:
        """Key privé naar elke gekozen speler: Discord-DM, of anders een Twitch-fluisterbericht."""
        rnd = self.wachtrij.round
        status: dict[str, str] = {}
        for e in chosen:
            ok = ""
            discord_id = int(e.user_id) if e.platform == "discord" else self.wachtrij.discord_for_twitch(e.user_id)
            if discord_id and await self.dm(discord_id, key_text(key, rnd)):
                ok = "✉️ DM"
            elif e.platform == "twitch" and self.helix:
                try:
                    await self.helix.whisper(e.user_id, key_text(key, rnd, markdown=False))
                    ok = "✉️ whisper"
                except (TwitchError, aiohttp.ClientError, TimeoutError) as err:
                    log.info("Twitch: whisper naar %s mislukt: %s", e.display, err)
            status[e.platform + e.user_id] = ok or "⚠️ niet bezorgd"
            await asyncio.sleep(0.4)  # rustig aan (Discord/Twitch-limieten)
        return status

    async def after_pick(self, chosen: list[Entry], key: str | None = None) -> discord.Embed:
        """Key vastleggen en bezorgen; overzicht (met key) in het privékanaal voor de host."""
        key = key or new_key()
        self.wachtrij.set_key(key)
        status = await self.deliver_key(chosen, key)
        embed = self.pick_embed(chosen, key, status)
        channel = self.bot.get_channel(self.channel_id) if self.channel_id else None
        if hasattr(channel, "send"):
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        if self.twitch and any(v.startswith("⚠️") for v in status.values()):
            missing = [e.mention for e in chosen if status[e.platform + e.user_id].startswith("⚠️")]
            self.twitch.say("Geen key ontvangen? " + ", ".join(missing)
                            + ": join onze Discord, koppel je Twitch met /twitchkoppelen en gebruik /key.")
        return embed

    # ---------- Twitch koppelen ----------
    def new_link_code(self, discord_id: int) -> str:
        now = time.monotonic()
        self.link_codes = {c: v for c, v in self.link_codes.items() if v[1] > now}
        code = f"{secrets.randbelow(900000) + 100000}"
        self.link_codes[code] = (discord_id, now + LINK_MINUTES * 60)
        return code

    async def link_from_chat(self, m: ChatMessage, code: str) -> str:
        entry = self.link_codes.pop(code.strip(), None)
        if not entry or entry[1] < time.monotonic():
            return "die code klopt niet of is verlopen. Vraag een nieuwe met /twitchkoppelen in Discord."
        self.wachtrij.link_twitch(m.user_id, m.login, entry[0])
        await self.dm(entry[0], f"✅ Je Twitch-account **{m.display}** is gekoppeld. "
                                "Word je gekozen, dan krijg je de custom key hier.")
        return "gekoppeld aan Discord! Word je gekozen, dan krijg je de key via een Discord-DM."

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
        auto = self.wachtrij.open(self.twitch.active_viewers() if self.twitch else None)
        extra = f" ({auto} geregistreerde spelers staan er al in)" if auto else ""
        if self.twitch:
            self.twitch.say(f"🎮 De wachtrij is open!{extra} Meedoen: !join JouwEpicNaam")
        await interaction.response.send_message(f"🎮 De wachtrij is open.{extra}", ephemeral=True)

    @app_commands.command(name="sluit", description="Sluit de wachtrij (aanmeldingen blijven staan)")
    async def close(self, interaction: discord.Interaction):
        self.wachtrij.set_open(False)
        if self.twitch:
            self.twitch.say(f"🔒 De wachtrij is dicht. {self.wachtrij.size()} aanmeldingen.")
        await interaction.response.send_message("🔒 De wachtrij is dicht.", ephemeral=True)

    @app_commands.command(name="kies", description="Kies willekeurig spelers en stuur ze de custom key")
    @app_commands.describe(aantal="Hoeveel spelers",
                           key="Custom key (leeg = de bot maakt een nieuwe willekeurige key)")
    async def pick(self, interaction: discord.Interaction, aantal: app_commands.Range[int, 1, 100],
                   key: app_commands.Range[str, 3, 32] | None = None):
        chosen = self.wachtrij.pick(aantal)
        if not chosen:
            await interaction.response.send_message("De wachtrij is leeg.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        if self.twitch and any(e.platform == "twitch" for e in chosen):
            self.twitch.say("🎉 Gekozen: " + ", ".join(e.mention for e in chosen if e.platform == "twitch")
                            + ". De custom key staat in je Discord-DM of Twitch-fluisterberichten (whispers).")
        embed = await self.after_pick(chosen, key.strip() if key else None)
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(name="toon", description="Wie staat er in de wachtrij (met Epic-namen, alleen voor jou)")
    async def show(self, interaction: discord.Interaction):
        entries = self.wachtrij.entries()
        status = "open" if self.wachtrij.is_open else "dicht"
        lines = [f"**{discord.utils.escape_markdown(e.epic)}** · {e.mention}{' ⭐' if e.sub else ''}"
                 f"{' ✅' if e.verified else ''}" for e in entries[:60]]
        if len(entries) > 60:
            lines.append(f"… en nog {len(entries) - 60}")
        e = discord.Embed(title=f"Wachtrij ({status}): {len(entries)} aanmeldingen",
                          description="\n".join(lines) or "Leeg.", color=JQ_COLOR)
        twitch = "uit"
        if self.twitch and self.twitch.chat:
            twitch = "verbonden" if self.twitch.chat.connected.is_set() else "niet verbonden"
        e.set_footer(text=f"Ronde {self.wachtrij.round} · Twitch: {twitch} · ⭐ = sub · ✅ = Epic-naam bevestigd")
        await interaction.response.send_message(embed=e, ephemeral=True)

    @app_commands.command(name="nieuwestream", description="Nieuwe stream: iedereen begint weer op 0 keer gespeeld")
    async def new_stream(self, interaction: discord.Interaction):
        self.wachtrij.new_session()
        await interaction.response.send_message(
            "🔄 Nieuwe stream gestart: iedereen heeft weer evenveel kans.", ephemeral=True)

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

    @app_commands.command(name="geregistreerd", description="Wie zich vast heeft geregistreerd voor de customs")
    async def registered(self, interaction: discord.Interaction):
        regs = self.wachtrij.registrations()
        verified = sum(1 for r in regs if r[3])
        auto = sum(1 for r in regs if r[4])
        lines = [f"**{discord.utils.escape_markdown(epic)}** · <@{did}>{' ✅' if v else ''}{'' if a else ' (handmatig)'}"
                 for did, _, epic, v, a in regs[:60]]
        if len(regs) > 60:
            lines.append(f"… en nog {len(regs) - 60}")
        tw = self.wachtrij.twitch_registrations()
        if tw:
            lines.append(f"\n**Via Twitch-chat ({len(tw)}):** " + ", ".join(
                f"{discord.utils.escape_markdown(epic)} (@{login})" for _, login, epic, _ in tw[:40]))
        e = discord.Embed(title=f"Geregistreerd: {len(regs)} via Discord ({verified} bevestigd, {auto} automatisch)"
                                f" · {len(tw)} via Twitch",
                          description="\n".join(lines)[:4000] or "Nog niemand.", color=JQ_COLOR)
        await interaction.response.send_message(embed=e, ephemeral=True)

    @app_commands.command(name="geblokkeerd", description="Lijst van geblokkeerde namen")
    async def blocked(self, interaction: discord.Interaction):
        rows = self.wachtrij.blocked()
        text = "\n".join(f"{k}: **{discord.utils.escape_markdown(v)}**" for k, v in rows[:80]) or "Niemand."
        await interaction.response.send_message(text, ephemeral=True)


class JoinQueuePublic(commands.Cog):
    """Commando's voor iedereen: registreren, Twitch koppelen en je key opvragen."""

    customs = app_commands.Group(name="customs", description="Je registratie voor de custom games")

    def __init__(self, queue: JoinQueue):
        self.queue = queue

    @customs.command(name="registreren", description="Registreer je één keer voor de customs (Epic-naam)")
    @app_commands.describe(epic_naam="Alleen nodig als je je Epic-account niet aan de bot hebt gekoppeld")
    async def register(self, interaction: discord.Interaction, epic_naam: str | None = None):
        q = self.queue.wachtrij
        linked = linked_epic_name(self.queue.bot, interaction.user.id)
        if epic_naam and linked and " ".join(epic_naam.split()).lower() != linked.lower():
            linked = None  # andere naam dan het gekoppelde account: niet bevestigd
        name = linked or epic_naam
        if not name:
            await interaction.response.send_message(
                "Koppel je Epic-account met `/epic koppelen` (eenmalig is genoeg), dan wordt je Epic-naam "
                "**bevestigd** ✅. Of vul je Epic-naam in bij `epic_naam`.", ephemeral=True)
            return
        epic = q.register(interaction.user.id, interaction.user.display_name, name, verified=bool(linked))
        if not epic:
            await interaction.response.send_message(RESULT_TEXT["invalid"], ephemeral=True)
            return
        lines = [f"✅ Geregistreerd als **{discord.utils.escape_markdown(epic)}**"
                 + (" (bevestigd via je Epic-koppeling)." if linked else " (niet bevestigd).")]
        if not linked and q.verified_only:
            lines.append("⚠️ Alleen bevestigde namen kunnen meedoen: koppel je Epic-account met `/epic koppelen`.")
        lines.append("Gaat de wachtrij open, dan sta je er **automatisch** in. Uitzetten: `/customs automatisch aan:False`.")
        lines.append("Kijk je op Twitch? Koppel dan ook `/twitchkoppelen`: dan werkt `!join` zonder naam.")
        if q.is_open:
            q.join("discord", str(interaction.user.id), interaction.user.display_name, epic, verified=bool(linked))
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    @customs.command(name="status", description="Je registratie bekijken")
    async def status(self, interaction: discord.Interaction):
        q = self.queue.wachtrij
        reg = q.registration(interaction.user.id)
        if not reg:
            await interaction.response.send_message("Je bent niet geregistreerd. Gebruik `/customs registreren`.",
                                                    ephemeral=True)
            return
        epic, verified, auto = reg
        inq = q.get("discord", str(interaction.user.id)) is not None
        await interaction.response.send_message(
            f"Epic-naam: **{discord.utils.escape_markdown(epic)}** {'✅ bevestigd' if verified else '(niet bevestigd)'}\n"
            f"Automatisch meedoen: **{'aan' if auto else 'uit'}**\n"
            f"Nu in de wachtrij: **{'ja' if inq else 'nee'}** (wachtrij {'open' if q.is_open else 'dicht'})",
            ephemeral=True)

    @customs.command(name="automatisch", description="Automatisch in de wachtrij als die opengaat, aan of uit")
    async def auto(self, interaction: discord.Interaction, aan: bool):
        ok = self.queue.wachtrij.set_auto_join(interaction.user.id, aan)
        await interaction.response.send_message(
            (f"Automatisch meedoen staat **{'aan' if aan else 'uit'}**." if ok
             else "Je bent niet geregistreerd. Gebruik `/customs registreren`."), ephemeral=True)

    @customs.command(name="uitschrijven", description="Je registratie verwijderen")
    async def unregister(self, interaction: discord.Interaction):
        q = self.queue.wachtrij
        ok = q.unregister(interaction.user.id)
        q.leave("discord", str(interaction.user.id))
        await interaction.response.send_message(
            "Je registratie is verwijderd." if ok else "Je was niet geregistreerd.", ephemeral=True)

    @app_commands.command(name="twitchkoppelen", description="Koppel je Twitch-account, zodat je de custom key per DM krijgt")
    async def link(self, interaction: discord.Interaction):
        if not self.queue.twitch:
            await interaction.response.send_message("Twitch staat uit op deze bot.", ephemeral=True)
            return
        code = self.queue.new_link_code(interaction.user.id)
        await interaction.response.send_message(
            f"Typ dit in de Twitch-chat van **{self.queue.bot.config.twitch_channel}** "
            f"(binnen {LINK_MINUTES} minuten):\n```\n!koppel {code}\n```", ephemeral=True)

    @app_commands.command(name="twitchontkoppelen", description="Verwijder de koppeling met je Twitch-account")
    async def unlink(self, interaction: discord.Interaction):
        ok = self.queue.wachtrij.unlink_twitch(interaction.user.id)
        await interaction.response.send_message(
            "Koppeling verwijderd." if ok else "Je had geen Twitch-account gekoppeld.", ephemeral=True)

    @app_commands.command(name="key", description="Je custom key, als je gekozen bent voor de huidige ronde")
    async def key(self, interaction: discord.Interaction):
        q = self.queue.wachtrij
        mine = q.picked_this_round("discord", str(interaction.user.id)) or any(
            q.picked_this_round("twitch", tid) for tid, _ in q.twitch_for_discord(interaction.user.id))
        key = q.current_key()
        if not mine or not key:
            await interaction.response.send_message(
                "Je bent niet gekozen voor de huidige ronde. Op Twitch? Koppel dan eerst met `/twitchkoppelen`.",
                ephemeral=True)
            return
        await interaction.response.send_message(key_text(key, q.round), ephemeral=True)
