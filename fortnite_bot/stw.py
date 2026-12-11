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
    TEMP_EXPIRED,
    DeviceAuth,
    account_resources,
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
from .premium import NotPremium, is_premium, premium_only

if TYPE_CHECKING:
    from .bot import FortniteBot

log = logging.getLogger(__name__)

INVALID_LOGIN = "errors.com.epicgames.account.invalid_account_credentials"
STW_COLOR = discord.Color.from_rgb(255, 170, 40)

TEMP_MINUTES = 30
MAX_ACCOUNTS = 10  # premium: zoveel blijvende koppelingen; gratis: 1

HOW_TO_LINK = (
    "1. Log in op **epicgames.com** met je eigen account.\n"
    "2. Klik op **Inlogpagina openen** hieronder. Je ziet een stukje tekst met "
    "`authorizationCode`.\n"
    "3. Kopieer de code (32 tekens) en kies hoe je wilt koppelen:\n\n"
    f"⏱️ **Eenmalig** (veiligst): de bot bewaart niets. Je kunt {TEMP_MINUTES} minuten "
    "`/locker synchroniseren`, `/stw info` enz. gebruiken; daarna vervalt de toegang vanzelf "
    "en trekt de bot hem in bij Epic. Opgehaalde lockergegevens blijven wel bewaard.\n"
    "🔗 **Blijvend**: de bot bewaart een versleutelde inlogsleutel, zodat je niet steeds "
    "opnieuw hoeft te koppelen. Verwijderen kan altijd met `/epic ontkoppelen`.\n\n"
    "🔒 De bot krijgt nooit je wachtwoord.\n"
    "⚠️ Plak deze code nergens anders: hij geeft 5 minuten toegang tot je account."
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

    def __init__(self, cog: "SaveTheWorld", temp: bool):
        super().__init__(title="Eenmalig koppelen" if temp else "Blijvend koppelen")
        self.cog = cog
        self.temp = temp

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
            if self.temp:
                auth = await self.cog.bot.epic.start_temp_session(code, TEMP_MINUTES)
            else:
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
        name = auth.display_name or auth.account_id
        if self.temp:
            await self.cog.set_temp_session(interaction.user.id, auth)
            msg = (f"✅ Eenmalig gekoppeld aan **{name}** voor {TEMP_MINUTES} minuten. "
                   "Er is niets opgeslagen. Gebruik nu bijv. `/locker synchroniseren`.")
        else:
            msg = await self.cog.add_permanent(interaction.user.id, auth)
        await interaction.followup.send(msg, ephemeral=True)


class LinkView(discord.ui.View):
    def __init__(self, cog: "SaveTheWorld"):
        super().__init__(timeout=600)
        self.cog = cog
        buttons = list(self.children)
        self.clear_items()
        self.add_item(discord.ui.Button(label="Inlogpagina openen", url=login_url()))
        for b in buttons:
            self.add_item(b)

    @discord.ui.button(label=f"Eenmalig ({TEMP_MINUTES} min)", emoji="⏱️", style=discord.ButtonStyle.success)
    async def enter_temp(self, interaction: discord.Interaction, _: discord.ui.Button):
        await interaction.response.send_modal(CodeModal(self.cog, temp=True))

    @discord.ui.button(label="Blijvend", emoji="🔗", style=discord.ButtonStyle.primary)
    async def enter_perm(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not self.cog.bot.vault:
            await interaction.response.send_message(
                "Blijvend koppelen staat uit: de eigenaar moet `ENCRYPTION_KEY` instellen. "
                "Eenmalig koppelen werkt wel.", ephemeral=True)
            return
        await interaction.response.send_modal(CodeModal(self.cog, temp=False))


class SaveTheWorld(commands.Cog):
    epic_group = app_commands.Group(name="epic", description="Je Epic-account koppelen")
    stw = app_commands.Group(name="stw", description="Fortnite Save the World")

    def __init__(self, bot: "FortniteBot"):
        self.bot = bot
        self.storage = bot.storage
        self._world: tuple[float, list[MissionAlert]] | None = None
        self.temp_sessions: dict[int, DeviceAuth] = {}  # alleen in het geheugen
        if bot.stw_channel_id and bot.bot_auth:
            self.daily_post.start()
        self.expire_temp_sessions.start()

    def cog_unload(self) -> None:
        self.daily_post.cancel()
        self.expire_temp_sessions.cancel()

    # ---------- eenmalige sessies ----------
    async def set_temp_session(self, user_id: int, auth: DeviceAuth) -> None:
        old = self.temp_sessions.pop(user_id, None)
        if old:
            await self.end_temp(old)
        self.temp_sessions[user_id] = auth

    async def end_temp(self, auth: DeviceAuth) -> None:
        try:
            await self.bot.epic.end_temp_session(auth)
        except (EpicError, aiohttp.ClientError, TimeoutError) as e:
            log.info("Tijdelijke token intrekken mislukt (verloopt vanzelf): %r", e)

    @tasks.loop(minutes=1)
    async def expire_temp_sessions(self) -> None:
        for uid, auth in list(self.temp_sessions.items()):
            if auth.temp_expired:
                del self.temp_sessions[uid]
                await self.end_temp(auth)

    # ---------- helpers ----------
    def save_link(self, user_id: int, auth: DeviceAuth) -> None:
        self.storage.link_epic(
            user_id, auth.account_id, auth.display_name, auth.device_id,
            self.bot.vault.encrypt(auth.secret),
        )

    async def add_permanent(self, user_id: int, auth: DeviceAuth) -> str:
        """Blijvende koppeling opslaan. Gratis: vervangt het vorige account. Premium: tot MAX_ACCOUNTS."""
        name = auth.display_name or auth.account_id
        linked = self.storage.list_epic(user_id)
        if any(r[0] == auth.account_id for r in linked):
            self.save_link(user_id, auth)
            return f"✅ Koppeling met **{name}** vernieuwd."
        if linked and not is_premium(self.bot, user_id):
            # Gratis: het oude account wordt vervangen (en de oude sleutel bij Epic ingetrokken)
            for acc_id, _, dev, sec_enc, _ in linked:
                await self.revoke(acc_id, dev, sec_enc)
            self.storage.unlink_epic(user_id)
            self.save_link(user_id, auth)
            return (f"✅ Blijvend gekoppeld aan **{name}**. Je vorige account is ontkoppeld.\n"
                    f"⭐ Met premium kun je tot {MAX_ACCOUNTS} accounts tegelijk koppelen.")
        if len(linked) >= MAX_ACCOUNTS:
            try:
                await self.bot.epic.delete_device_auth(auth)
            except (EpicError, aiohttp.ClientError, TimeoutError):
                pass
            return (f"Je hebt al {MAX_ACCOUNTS} accounts gekoppeld. "
                    "Ontkoppel er eerst één met `/epic ontkoppelen`.")
        self.save_link(user_id, auth)
        n = len(linked) + 1
        extra = " Dit is je hoofdaccount." if n == 1 else (
            " Je hoofdaccount blijft hetzelfde; wisselen kan met `/epic hoofdaccount`.")
        limit = MAX_ACCOUNTS if is_premium(self.bot, user_id) else 1
        return f"✅ Blijvend gekoppeld aan **{name}** ({n}/{limit}).{extra}"

    async def revoke(self, account_id: str, device_id: str, secret_enc: str) -> bool:
        """Inlogsleutel bij Epic intrekken. Geeft False als dat niet lukte."""
        try:
            auth = DeviceAuth(account_id, device_id, self.bot.vault.decrypt(secret_enc), "")
            await self.bot.epic.delete_device_auth(auth)
            return True
        except (EpicError, aiohttp.ClientError, TimeoutError):
            return False

    def all_auths(self, user_id: int) -> list[DeviceAuth]:
        """Alle blijvend gekoppelde accounts (hoofdaccount eerst)."""
        if not self.bot.vault:
            return []
        out = []
        for acc_id, name, dev, sec_enc, _ in self.storage.list_epic(user_id):
            try:
                out.append(DeviceAuth(acc_id, dev, self.bot.vault.decrypt(sec_enc), name))
            except EpicError:
                continue
        return out

    def user_auth(self, user_id: int) -> DeviceAuth | None:
        temp = self.temp_sessions.get(user_id)
        if temp and not temp.temp_expired:
            return temp
        if not self.bot.vault:
            return None
        row = self.storage.get_epic(user_id)
        if not row:
            return None
        account_id, name, device_id, secret_enc = row
        return DeviceAuth(account_id, device_id, self.bot.vault.decrypt(secret_enc), name)

    async def require_user_auth(self, interaction: discord.Interaction) -> DeviceAuth | None:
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
        if isinstance(e, EpicError) and e.code == TEMP_EXPIRED:
            self.temp_sessions.pop(interaction.user.id, None)
            msg = "Je eenmalige koppeling is verlopen. Koppel opnieuw met `/epic koppelen`."
        elif isinstance(e, EpicError) and e.code == INVALID_LOGIN and own:
            main = self.storage.get_epic(interaction.user.id)
            if main:
                self.storage.unlink_epic(interaction.user.id, main[0])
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
    @app_commands.checks.cooldown(3, 300, key=lambda i: i.user.id)
    async def link(self, interaction: discord.Interaction):
        e = discord.Embed(title="Epic-account koppelen", description=HOW_TO_LINK, color=STW_COLOR)
        await interaction.response.send_message(embed=e, view=LinkView(self), ephemeral=True)

    async def ac_accounts(self, interaction: discord.Interaction, current: str):
        cur = current.lower()
        rows = self.storage.list_epic(interaction.user.id)
        choices = [
            app_commands.Choice(name=f"{'⭐ ' if main else ''}{name or acc}"[:100], value=acc)
            for acc, name, _, _, main in rows
            if cur in (name or acc).lower()
        ]
        if len(rows) > 1 and interaction.command and interaction.command.name == "ontkoppelen":
            choices.append(app_commands.Choice(name="Alle accounts", value="*"))
        return choices[:25]

    @epic_group.command(name="ontkoppelen", description="Verwijder een Epic-koppeling (ook bij Epic)")
    @app_commands.describe(account="Welk account (alleen nodig als je er meer hebt gekoppeld)")
    @app_commands.autocomplete(account=ac_accounts)
    async def unlink(self, interaction: discord.Interaction, account: str | None = None):
        uid = interaction.user.id
        temp = self.temp_sessions.pop(uid, None) if account is None else None
        if temp:
            await interaction.response.defer(ephemeral=True, thinking=True)
            await self.end_temp(temp)
            extra = ("\nJe blijvende koppeling staat nog; gebruik `/epic ontkoppelen` nog een keer "
                     "om die ook te verwijderen.") if self.storage.list_epic(uid) else ""
            await interaction.followup.send("🗑️ Eenmalige koppeling beëindigd." + extra, ephemeral=True)
            return
        rows = self.storage.list_epic(uid)
        if not rows:
            await interaction.response.send_message("Je hebt geen gekoppeld account.", ephemeral=True)
            return
        if account is None:
            if len(rows) > 1:
                names = ", ".join(f"**{r[1] or r[0]}**" for r in rows)
                await interaction.response.send_message(
                    f"Je hebt {len(rows)} accounts gekoppeld ({names}). Kies bij `account` welke, "
                    "of **Alle accounts**.", ephemeral=True)
                return
            targets = rows
        elif account == "*":
            targets = rows
        else:
            targets = [r for r in rows if r[0] == account]
            if not targets:
                await interaction.response.send_message("Dat account is niet aan jou gekoppeld.", ephemeral=True)
                return
        await interaction.response.defer(ephemeral=True, thinking=True)
        failed = []
        for acc_id, name, dev, sec_enc, _ in targets:
            if not (self.bot.vault and await self.revoke(acc_id, dev, sec_enc)):
                failed.append(name or acc_id)
            self.storage.unlink_epic(uid, acc_id)
        names = ", ".join(f"**{r[1] or r[0]}**" for r in targets)
        msg = f"🗑️ Ontkoppeld: {names}."
        if failed:
            msg += ("\nDe sleutel kon niet bij Epic worden verwijderd voor: " + ", ".join(failed) +
                    ". Doe dat zelf via epicgames.com → Account → Wachtwoord en beveiliging, "
                    "of wijzig je wachtwoord.")
        main = self.storage.get_epic(uid)
        if main and any(r[4] for r in targets):
            msg += f"\n⭐ Je nieuwe hoofdaccount is **{main[1] or main[0]}**."
        await interaction.followup.send(msg, ephemeral=True)

    @epic_group.command(name="status", description="Welke Epic-accounts zijn gekoppeld")
    async def status(self, interaction: discord.Interaction):
        lines = []
        temp = self.temp_sessions.get(interaction.user.id)
        if temp and not temp.temp_expired:
            minutes = max(1, int((temp.temp_expires - time.time()) // 60))
            lines.append(f"⏱️ Eenmalig gekoppeld aan **{temp.display_name}** (nog ~{minutes} min). "
                         "Dit account wordt nu gebruikt.")
        rows = self.storage.list_epic(interaction.user.id)
        if rows:
            limit = MAX_ACCOUNTS if is_premium(self.bot, interaction.user.id) else 1
            lines.append(f"🔗 Blijvend gekoppeld ({len(rows)}/{limit}):")
            lines += [f"{'⭐' if main else '•'} **{name or acc}**" for acc, name, _, _, main in rows]
            if len(rows) > 1:
                lines.append("⭐ = hoofdaccount, gebruikt voor `/locker`, `/stw` en je creator code.")
        msg = "\n".join(lines) or "Geen Epic-account gekoppeld."
        await interaction.response.send_message(msg, ephemeral=True)

    @epic_group.command(name="hoofdaccount", description="Kies welk gekoppeld account de bot standaard gebruikt")
    @app_commands.describe(account="Het account dat je hoofdaccount wordt")
    @app_commands.autocomplete(account=ac_accounts)
    async def set_main(self, interaction: discord.Interaction, account: str):
        if self.storage.set_main_epic(interaction.user.id, account):
            row = self.storage.get_epic(interaction.user.id)
            msg = f"⭐ **{row[1] or row[0]}** is nu je hoofdaccount."
        else:
            msg = "Dat account is niet aan jou gekoppeld. Kies er een uit de lijst."
        await interaction.response.send_message(msg, ephemeral=True)

    # ---------- /stw ----------
    @stw.command(name="vbucks", description="Missies met V-bucks van vandaag")
    @app_commands.checks.cooldown(1, 30, key=lambda i: i.user.id)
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
    @app_commands.checks.cooldown(1, 30, key=lambda i: i.user.id)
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
    @app_commands.checks.cooldown(1, 60, key=lambda i: i.user.id)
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

    async def resources_of(self, auth: DeviceAuth) -> tuple[list[tuple[str, str, int]], dict | None]:
        campaign = await self.bot.epic.query_profile(auth, "campaign")
        try:
            mats = building_materials(await self.bot.epic.query_profile(auth, "theater0"))
        except (EpicError, aiohttp.ClientError, TimeoutError):
            mats = None
        return account_resources(campaign), mats

    @staticmethod
    def resources_text(res: list[tuple[str, str, int]], mats: dict | None) -> str:
        lines = [f"{emoji} {name}: **{q:,}**".replace(",", ".") for emoji, name, q in res]
        if mats and any(mats.values()):
            lines.append(f"🪵 {mats['wood']:,} · 🧱 {mats['stone']:,} · 🔩 {mats['metal']:,}".replace(",", "."))
        return "\n".join(lines) or "Geen grondstoffen (of geen Save the World)."

    @stw.command(name="grondstoffen", description="Je STW-grondstoffen; met premium van al je accounts tegelijk")
    @app_commands.describe(
        alle_accounts="⭐ Premium: grondstoffen van al je gekoppelde accounts",
        prive="Alleen voor jou zichtbaar",
    )
    @app_commands.checks.cooldown(1, 60, key=lambda i: i.user.id)
    async def resources(self, interaction: discord.Interaction,
                        alle_accounts: bool = False, prive: bool = False):
        uid = interaction.user.id
        if alle_accounts:
            if not is_premium(self.bot, uid):
                raise NotPremium()
            auths = self.all_auths(uid)
            temp = self.temp_sessions.get(uid)
            if temp and not temp.temp_expired and all(a.account_id != temp.account_id for a in auths):
                auths.insert(0, temp)
            if not auths:
                await interaction.response.send_message(
                    "Koppel eerst je Epic-account(s) met `/epic koppelen`.", ephemeral=True)
                return
        else:
            auth = await self.require_user_auth(interaction)
            if not auth:
                return
            auths = [auth]
        await interaction.response.defer(thinking=True, ephemeral=prive)

        sem = asyncio.Semaphore(3)  # niet te veel tegelijk naar Epic

        async def one(a: DeviceAuth):
            async with sem:
                try:
                    return await self.resources_of(a)
                except (EpicError, aiohttp.ClientError, TimeoutError) as e:
                    return e

        results = await asyncio.gather(*(one(a) for a in auths))

        if len(auths) == 1 and isinstance(results[0], Exception):
            await self.handle_epic_error(interaction, results[0], own=True)
            return

        title = "📦 Grondstoffen" + (f" van {len(auths)} accounts" if len(auths) > 1 else "")
        e = discord.Embed(title=title, color=STW_COLOR)
        totals: dict[str, tuple[str, int]] = {}
        for a, r in zip(auths, results):
            name = a.display_name or a.account_id
            shown = name if prive else mask_name(name)
            label = discord.utils.escape_markdown(shown)
            if isinstance(r, Exception):
                code = getattr(r, "code", None)
                text = ("❌ Login niet meer geldig: koppel dit account opnieuw."
                        if code == INVALID_LOGIN else "❌ Ophalen mislukt, probeer het later opnieuw.")
            else:
                res, mats = r
                text = self.resources_text(res, mats)
                for emoji, n, q in res:
                    totals[n] = (emoji, totals.get(n, (emoji, 0))[1] + q)
            e.add_field(name=label, value=text[:1024], inline=len(auths) > 1)
        if len(auths) > 1 and totals:
            tot = [(em, n, q) for n, (em, q) in totals.items()]
            e.add_field(name="Σ Totaal", value=self.resources_text(tot, None)[:1024], inline=False)
        if not prive:
            e.set_footer(text="Accountnamen zijn afgeschermd · gebruik prive:True om ze te zien")
        await interaction.followup.send(embed=e, ephemeral=prive)

    @stw.command(name="profiel", description="Je Save the World-profiel (gekoppeld account nodig)")
    @app_commands.checks.cooldown(1, 60, key=lambda i: i.user.id)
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
    @app_commands.checks.cooldown(1, 60, key=lambda i: i.user.id)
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
