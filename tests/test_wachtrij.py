"""Tests voor de !join-wachtrij (nepdata, geen internet)."""
import asyncio
import random
from datetime import datetime, timedelta, timezone

import aiohttp
from aiohttp import web

from fortnite_bot.epic import Vault
from fortnite_bot.storage import Storage
from fortnite_bot.twitch import (
    ChatClient, ChatMessage, JoinRules, TokenStore, TwitchAuth, TwitchError, TwitchJoinBot,
    TwitchToken, parse_line,
)
from fortnite_bot.wachtrij import Wachtrij, clean_epic_name


def make_queue(**kw) -> Wachtrij:
    q = Wachtrij(Storage(":memory:"), **kw)
    q.set_open(True)
    return q


def test_join_rules():
    q = make_queue(cooldown_rounds=1, max_size=3)
    assert clean_epic_name("  Ninja  Fan ") == "Ninja Fan"
    assert clean_epic_name("ab") is None and clean_epic_name("x" * 17) is None
    assert q.join("twitch", "1", "Anna", "AnnaFN") == ("joined", "AnnaFN")
    assert q.join("twitch", "1", "Anna", "AnnaFN2") == ("updated", "AnnaFN2")
    assert q.join("discord", "9", "Bob", "annafn2")[0] == "taken"  # zelfde Epic-naam
    assert q.join("twitch", "2", "Bob", "?")[0] == "invalid"
    q.join("twitch", "2", "Bob", "BobFN")
    q.join("discord", "3", "Cas", "CasFN")
    assert q.join("twitch", "4", "Dirk", "DirkFN")[0] == "full"
    q.set_open(False)
    assert q.join("twitch", "5", "Eva", "EvaFN")[0] == "closed"


def test_block_and_cooldown():
    q = make_queue(cooldown_rounds=1)
    q.join("twitch", "1", "Sniper", "SniperFN")
    q.block("twitch", "@sniper")                    # op Twitch-naam
    assert q.size() == 0                             # meteen uit de wachtrij
    assert q.join("twitch", "1", "Sniper", "Ander")[0] == "blocked"
    q.block("epic", "GrieferFN")
    assert q.join("discord", "7", "X", "grieferfn")[0] == "blocked"
    assert q.unblock("epic", "GrieferFN") and q.join("discord", "7", "X", "grieferfn")[0] == "joined"

    q.join("twitch", "2", "A", "AFN")
    chosen = q.pick(5, random.Random(1))
    assert {e.user_id for e in chosen} == {"7", "2"} and q.size() == 0 and q.round == 1
    assert q.join("twitch", "2", "A", "AFN")[0] == "cooldown"   # net gespeeld
    q.join("twitch", "3", "B", "BFN")
    q.pick(1)                                                    # volgende ronde
    assert q.join("twitch", "2", "A", "AFN")[0] == "joined"      # weer welkom


def test_pick_removes_and_weights_subs():
    q = make_queue(sub_weight=50)
    for i in range(10):
        q.join("twitch", str(i), f"u{i}", f"Speler{i}", sub=(i == 0))
    wins = 0
    for seed in range(30):
        q2 = make_queue(sub_weight=50)
        for i in range(10):
            q2.join("twitch", str(i), f"u{i}", f"Speler{i}", sub=(i == 0))
        wins += any(e.user_id == "0" for e in q2.pick(1, random.Random(seed)))
    assert wins >= 20  # sub heeft veel meer kans
    assert len(q.pick(4)) == 4 and q.size() == 6
    assert q.pick(0) == [] and q.round == 1


def test_parse_line():
    tags, prefix, cmd, params = parse_line(
        "@badges=moderator/1,subscriber/12;display-name=Anna\\sB;subscriber=1;user-id=42 "
        ":anna!anna@anna.tmi.twitch.tv PRIVMSG #kanaal :!join Anna FN")
    assert cmd == "PRIVMSG" and params == ["#kanaal", "!join Anna FN"]
    m = ChatMessage(tags, "anna", "kanaal", params[1])
    assert m.display == "Anna B" and m.user_id == "42" and m.is_mod and m.is_sub
    assert parse_line("PING :tmi.twitch.tv")[2:] == ("PING", ["tmi.twitch.tv"])


def msg(text, user_id="1", name="Kijker", badges="", sub="0"):
    return ChatMessage({"user-id": user_id, "display-name": name, "badges": badges, "subscriber": sub},
                       name.lower(), "kanaal", text)


class FakeHelix:
    follow_check_ok = True

    def __init__(self, follow_days=None, account_days=400):
        self.follow_days, self.account_days = follow_days, account_days

    async def user_id(self, login):
        return "999"

    async def account_created(self, uid):
        return datetime.now(timezone.utc) - timedelta(days=self.account_days)

    async def followed_at(self, b, uid):
        if self.follow_days is None:
            return None
        return datetime.now(timezone.utc) - timedelta(days=self.follow_days)


async def test_chat_commands():
    said = []
    picked = []

    async def on_pick(chosen):
        picked.extend(chosen)

    q = make_queue()
    bot = TwitchJoinBot(q, FakeHelix(follow_days=30), "kanaal", JoinRules(7, 30, False), on_pick=on_pick)
    bot.say = said.append

    await bot.on_message(msg("!join"))
    assert "typ !join" in said[-1]
    await bot.on_message(msg("!join Kijker FN"))
    assert q.get("twitch", "1").epic == "Kijker FN" and bot._joined_since == 1
    await bot.on_message(msg("!plek"))
    assert "Kijker FN" in said[-1]

    bot.helix = FakeHelix(follow_days=2)                   # te kort volger
    await bot.on_message(msg("!join Nieuw", user_id="2", name="Nieuw"))
    assert "7 dagen" in said[-1] and q.get("twitch", "2") is None
    bot.helix = FakeHelix(follow_days=None)                # volgt niet
    await bot.on_message(msg("!join Nieuw", user_id="2", name="Nieuw"))
    assert "volg" in said[-1]
    bot.helix = FakeHelix(follow_days=30, account_days=3)  # vers account
    await bot.on_message(msg("!join Nieuw", user_id="2", name="Nieuw"))
    assert "30 dagen oud" in said[-1]

    bot.rules.subs_only = True
    bot.helix = FakeHelix(follow_days=30)
    await bot.on_message(msg("!join Fan", user_id="3", name="Fan"))
    assert "subs" in said[-1]
    await bot.on_message(msg("!join Fan", user_id="3", name="Fan", sub="1"))
    assert q.get("twitch", "3") is not None

    # gewone kijkers kunnen geen mod-commando's gebruiken
    n = len(said)
    await bot.on_message(msg("!kies 5"))
    assert len(said) == n and q.size() == 2

    mod = dict(user_id="50", name="Mod", badges="moderator/1")
    await bot.on_message(msg("!blokkeer @Fan", **mod))
    assert q.get("twitch", "3") is None
    await bot.on_message(msg("!kies 5", **mod))
    assert "Gekozen (1)" in said[-1] and "@Kijker" in said[-1] and picked[0].epic == "Kijker FN"
    await bot.on_message(msg("!dicht", **mod))
    await bot.on_message(msg("!join Laat", user_id="8", name="Laat"))
    assert "dicht" in said[-1]


async def test_follow_check_turns_off_without_mod_rights():
    class NoModHelix(FakeHelix):
        async def followed_at(self, b, uid):
            raise TwitchError("HTTP 403")

    q = make_queue()
    helix = NoModHelix()
    bot = TwitchJoinBot(q, helix, "kanaal", JoinRules(7, 0, False))
    bot.say = lambda t: None
    await bot.on_message(msg("!join Speler"))
    assert q.size() == 1 and helix.follow_check_ok is False   # aanmelden blijft werken


def test_token_store_encrypted(tmp_path):
    store = TokenStore(tmp_path / "t.json", Vault(Vault.new_key()))
    store.save(TwitchToken("acc", "ref", "bot", "1"))
    assert "acc" not in (tmp_path / "t.json").read_text()
    assert store.load() == TwitchToken("acc", "ref", "bot", "1")


async def test_full_chat_session(tmp_path, aiohttp_unused_port=None):
    """Nep-Twitch: inloggen, kanaal joinen, !join verwerken en antwoorden versturen."""
    received: list[str] = []
    joined = asyncio.Event()

    async def irc(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for m in ws:
            received.append(m.data)
            if m.data.startswith("JOIN"):
                await ws.send_str(":bot!bot@bot.tmi.twitch.tv JOIN #kanaal")
                await ws.send_str("PING :tmi.twitch.tv")
                await ws.send_str("@badges=broadcaster/1;display-name=Streamer;user-id=999 "
                                  ":streamer!s@s PRIVMSG #kanaal :!open")
                await ws.send_str("@display-name=Kijker;user-id=5 :kijker!k@k PRIVMSG #kanaal :!join KijkerFN")
                joined.set()
        return ws

    async def validate(request):
        return web.json_response({"login": "bot", "user_id": "1"})

    app = web.Application()
    app.router.add_get("/irc", irc)
    app.router.add_get("/oauth2/validate", validate)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    store = TokenStore(tmp_path / "t.json", None)
    store.save(TwitchToken("abc", "ref"))
    async with aiohttp.ClientSession() as session:
        auth = TwitchAuth(session, "cid", store, id_url=f"http://127.0.0.1:{port}/oauth2")
        q = Wachtrij(Storage(":memory:"))
        bot = TwitchJoinBot(q, None, "kanaal", JoinRules())
        bot.chat = ChatClient(session, auth, "kanaal", bot.on_message, url=f"http://127.0.0.1:{port}/irc")
        task = asyncio.create_task(bot.chat.run())
        await asyncio.wait_for(joined.wait(), 5)
        await asyncio.sleep(2)  # tijd voor verwerken en versturen
        task.cancel()
    await runner.cleanup()

    assert received[:4] == ["CAP REQ :twitch.tv/tags twitch.tv/commands", "PASS oauth:abc", "NICK bot", "JOIN #kanaal"]
    assert "PONG :tmi.twitch.tv" in received
    assert any(r.startswith("PRIVMSG #kanaal :🎮 De wachtrij is open") for r in received)
    assert q.get("twitch", "5").epic == "KijkerFN"


async def test_device_login_and_refresh(tmp_path):
    from fortnite_bot import twitch as tw

    calls = {"poll": 0}

    async def device(request):
        data = await request.post()
        assert data["scopes"] == tw.SCOPES
        return web.json_response({"device_code": "dev", "user_code": "ABCD", "interval": 0,
                                  "expires_in": 30, "verification_uri": "https://www.twitch.tv/activate"})

    async def token(request):
        data = await request.post()
        if data["grant_type"] == "refresh_token":
            assert data["refresh_token"] == "r1"
            return web.json_response({"access_token": "a2", "refresh_token": "r2"})
        calls["poll"] += 1
        if calls["poll"] < 2:
            return web.json_response({"status": 400, "message": "authorization_pending"}, status=400)
        return web.json_response({"access_token": "a1", "refresh_token": "r1"})

    async def validate(request):
        ok = request.headers["Authorization"] == "OAuth a2" or calls.get("a1_ok", True)
        if request.headers["Authorization"] == "OAuth a1":
            calls["a1_ok"] = False  # eerste keer geldig, daarna "verlopen"
        return web.json_response({"login": "bot", "user_id": "1"}) if ok else web.Response(status=401)

    app = web.Application()
    app.router.add_post("/oauth2/device", device)
    app.router.add_post("/oauth2/token", token)
    app.router.add_get("/oauth2/validate", validate)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    store = TokenStore(tmp_path / "t.json", None)
    async with aiohttp.ClientSession() as session:
        auth = TwitchAuth(session, "cid", store, id_url=f"http://127.0.0.1:{port}/oauth2")
        start = await auth.start_device_login()
        tok = await auth.finish_device_login(start["device_code"], 0, 30)
        assert (tok.access, tok.login) == ("a1", "bot") and store.load().refresh == "r1"
        # token verloopt -> get() vernieuwt het en slaat het nieuwe op
        auth2 = TwitchAuth(session, "cid", store, id_url=f"http://127.0.0.1:{port}/oauth2")
        tok2 = await auth2.get()
        assert tok2.access == "a2" and store.load().refresh == "r2"
    await runner.cleanup()


def test_key_and_links():
    from fortnite_bot.wachtrij import KEY_CHARS, new_key

    k = new_key()
    assert len(k) == 8 and set(k) <= set(KEY_CHARS)
    q = make_queue()
    q.join("twitch", "t1", "Anna", "AnnaFN")
    assert q.current_key() is None
    q.pick(1)
    q.set_key("ronde1key")
    assert q.current_key() == "ronde1key" and q.picked_this_round("twitch", "t1")
    q.join("discord", "5", "Bob", "BobFN")
    q.pick(1)                                   # nieuwe ronde: oude key geldt niet meer
    assert q.current_key() is None and not q.picked_this_round("twitch", "t1")
    q.link_twitch("t1", "anna", 77)
    assert q.discord_for_twitch("t1") == 77 and q.twitch_for_discord(77) == [("t1", "anna")]
    assert q.unlink_twitch(77) and q.discord_for_twitch("t1") is None


async def test_key_delivery(tmp_path):
    from pathlib import Path
    from types import SimpleNamespace

    from fortnite_bot.bot import Config, FortniteBot
    from fortnite_bot.joinqueue import JoinQueue, JoinQueuePublic

    bot = FortniteBot(Config(token="x", data_dir=Path(tmp_path), jq_channel_id=77))
    bot.owner_ids_set = {1}
    cog = JoinQueue(bot)
    dms, whispers, chat, posted = [], [], [], []

    async def fetch_user(uid):
        if uid == 666:  # DM's dicht
            raise discord_forbidden()
        return SimpleNamespace(send=lambda t: asyncio.sleep(0, dms.append((uid, t))))

    def discord_forbidden():
        import discord
        return discord.HTTPException(SimpleNamespace(status=403, reason="x"), "dicht")

    bot.get_user = lambda uid: None
    bot.fetch_user = fetch_user
    bot.get_channel = lambda cid: SimpleNamespace(send=lambda **k: asyncio.sleep(0, posted.append(k)))

    class FakeHelix:
        async def whisper(self, uid, text):
            if uid == "t-geblokkeerd":
                raise TwitchError("HTTP 403")
            whispers.append((uid, text))

    cog.helix = FakeHelix()
    cog.twitch = SimpleNamespace(say=chat.append)
    q = cog.wachtrij
    q.set_open(True)
    q.join("discord", "5", "Dis", "DisFN")              # Discord: DM
    q.join("twitch", "t-gekoppeld", "Gek", "GekFN")     # Twitch, gekoppeld: DM
    q.join("twitch", "t-los", "Los", "LosFN")           # Twitch, niet gekoppeld: whisper
    q.join("twitch", "t-geblokkeerd", "Blok", "BlokFN") # whisper lukt niet
    q.join("discord", "666", "Dicht", "DichtFN")        # DM's dicht, geen Twitch: niet bezorgd

    # koppelen via de chat
    code = cog.new_link_code(9)
    reply = await cog.link_from_chat(msg(f"!koppel {code}", user_id="t-gekoppeld", name="Gek"), code)
    assert "gekoppeld" in reply and q.discord_for_twitch("t-gekoppeld") == 9
    assert "klopt niet" in await cog.link_from_chat(msg("!koppel 1"), "123456")  # code is eenmalig
    dms.clear()

    chosen = q.pick(10)
    embed = await cog.after_pick(chosen, "geheim123")
    assert {uid for uid, _ in dms} == {5, 9} and all("geheim123" in t for _, t in dms)
    assert [uid for uid, _ in whispers] == ["t-los"] and "geheim123" in whispers[0][1]
    desc = embed.description
    assert desc.count("✉️") == 3 and desc.count("⚠️ niet bezorgd") == 2
    assert "||`geheim123`||" in embed.fields[0].value and posted[0]["embed"] is embed
    assert "@Blok" in chat[-1] and "/twitchkoppelen" in chat[-1]

    # /key: alleen voor gekozen spelers (ook via gekoppelde Twitch)
    public = JoinQueuePublic(cog)

    class Resp:
        sent = []

        async def send_message(self, text, **k):
            self.sent.append(text)

    def inter(uid):
        return SimpleNamespace(user=SimpleNamespace(id=uid), response=Resp())

    await JoinQueuePublic.key.callback(public, inter(9))
    await JoinQueuePublic.key.callback(public, inter(12345))
    assert "geheim123" in Resp.sent[0] and "niet gekozen" in Resp.sent[1]
    await bot.close()


async def test_whisper_request(tmp_path):
    from fortnite_bot.twitch import Helix

    seen = {}

    async def whisper(request):
        seen.update(params=dict(request.query), body=await request.json(),
                    auth=request.headers["Authorization"], cid=request.headers["Client-Id"])
        return web.Response(status=204)

    async def validate(request):
        return web.json_response({"login": "bot", "user_id": "111"})

    app = web.Application()
    app.router.add_post("/helix/whispers", whisper)
    app.router.add_get("/oauth2/validate", validate)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    store = TokenStore(tmp_path / "t.json", None)
    store.save(TwitchToken("abc", "ref"))
    async with aiohttp.ClientSession() as session:
        auth = TwitchAuth(session, "cid", store, id_url=f"http://127.0.0.1:{port}/oauth2")
        await Helix(session, auth, url=f"http://127.0.0.1:{port}/helix").whisper("222", "hoi")
    await runner.cleanup()
    assert seen == {"params": {"from_user_id": "111", "to_user_id": "222"}, "body": {"message": "hoi"},
                    "auth": "Bearer abc", "cid": "cid"}


def test_registration_and_auto_join():
    q = Wachtrij(Storage(":memory:"), cooldown_rounds=1)
    assert q.register(1, "Anna", "AnnaFN", verified=True) == "AnnaFN"
    assert q.register(2, "Bob", "BobFN", verified=False) == "BobFN"
    q.register(3, "Cas", "CasFN", verified=True)
    assert q.register(4, "X", "?", verified=False) is None
    assert q.set_auto_join(3, False) and not q.set_auto_join(99, True)
    assert q.open() == 2                              # Anna en Bob automatisch, Cas niet
    assert {e.epic for e in q.entries()} == {"AnnaFN", "BobFN"}
    assert q.get("discord", "1").verified and not q.get("discord", "2").verified

    q.pick(5)                                          # beiden gekozen
    q.set_open(False)
    assert q.open() == 0                               # net gespeeld: ronde overslaan
    q.join("twitch", "t", "T", "TFN")
    q.pick(1)
    assert q.open() == 2                               # daarna weer automatisch

    # Twitch gekoppeld aan een registratie
    q.link_twitch("t9", "anna_tw", 1)
    assert q.registration_for_twitch("t9") == ("AnnaFN", True)
    assert q.unregister(1) and q.registration_for_twitch("t9") is None


def test_verified_only():
    q = make_queue(verified_only=True)
    assert q.join("twitch", "1", "A", "AFN")[0] == "unverified"
    assert q.join("discord", "2", "B", "BFN", verified=True)[0] == "joined"


async def test_twitch_join_uses_registration():
    said = []
    q = make_queue(verified_only=True)
    q.register(5, "Anna", "AnnaFN", verified=True)
    q.link_twitch("t1", "anna", 5)
    bot = TwitchJoinBot(q, None, "kanaal", JoinRules())
    bot.say = said.append
    await bot.on_message(msg("!join", user_id="t1", name="Anna"))      # zonder naam
    e = q.get("twitch", "t1")
    assert e.epic == "AnnaFN" and e.verified
    await bot.on_message(msg("!join Nep", user_id="t2", name="Nep"))   # niet geregistreerd
    assert "registreer" in said[-1].lower() and q.get("twitch", "t2") is None
    q.register(6, "Bob", "BobFN", verified=True)
    await bot.on_message(msg("!open", user_id="m", name="Mod", badges="moderator/1"))
    assert "1 geregistreerde" in said[-1]   # Bob; Anna stond er via Twitch al in


def test_migrate_jq_entries_without_verified(tmp_path):
    import sqlite3

    db = tmp_path / "oud.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE jq_entries (platform TEXT NOT NULL, user_id TEXT NOT NULL, display TEXT NOT NULL, "
                "epic TEXT NOT NULL, sub INTEGER NOT NULL DEFAULT 0, joined_at TEXT NOT NULL, "
                "PRIMARY KEY (platform, user_id))")
    con.execute("INSERT INTO jq_entries VALUES ('twitch', '1', 'A', 'AFN', 0, '2026-12-01')")
    con.commit()
    con.close()
    q = Wachtrij(Storage(db))
    assert q.get("twitch", "1").verified is False
    q.set_open(True)
    assert q.join("discord", "2", "B", "BFN", verified=True)[0] == "joined"


async def test_discord_registration_commands(tmp_path):
    from pathlib import Path
    from types import SimpleNamespace

    from fortnite_bot.bot import Config, FortniteBot
    from fortnite_bot.joinqueue import JoinQueue, JoinQueuePublic, PanelView

    bot = FortniteBot(Config(token="x", data_dir=Path(tmp_path)))
    cog = JoinQueue(bot)
    public = JoinQueuePublic(cog)
    bot.storage.link_epic(1, "acc", "EchteNaam", "dev", "enc")   # gekoppeld Epic-account

    class Resp:
        def __init__(self):
            self.sent = []

        async def send_message(self, text=None, **k):
            self.sent.append(text)

        async def send_modal(self, m):
            self.sent.append(m)

    def inter(uid):
        return SimpleNamespace(user=SimpleNamespace(id=uid, display_name=f"u{uid}"), response=Resp())

    i = inter(1)
    await JoinQueuePublic.register.callback(public, i, None)
    assert "EchteNaam" in i.response.sent[0] and "bevestigd via" in i.response.sent[0]
    assert cog.wachtrij.registration(1) == ("EchteNaam", True, True)

    i = inter(1)                                       # andere naam dan het gekoppelde account
    await JoinQueuePublic.register.callback(public, i, "Verzonnen")
    assert cog.wachtrij.registration(1) == ("Verzonnen", False, True)

    i = inter(2)                                       # niet gekoppeld, geen naam
    await JoinQueuePublic.register.callback(public, i, None)
    assert "/epic koppelen" in i.response.sent[0]

    # paneel: geregistreerd = met één klik meedoen, zonder venster
    cog.wachtrij.register(3, "u3", "SnelFN", verified=False)
    cog.wachtrij.set_open(True)
    i = inter(3)
    await PanelView(cog).join.callback(i)
    assert "SnelFN" in i.response.sent[0] and cog.wachtrij.get("discord", "3") is not None
    i = inter(4)                                       # niet geregistreerd: venster om naam in te vullen
    await PanelView(cog).join.callback(i)
    assert not isinstance(i.response.sent[0], str)

    i = inter(3)
    await JoinQueuePublic.status.callback(public, i)
    assert "SnelFN" in i.response.sent[0] and "ja" in i.response.sent[0]
    i = inter(3)
    await JoinQueuePublic.unregister.callback(public, i)
    assert cog.wachtrij.registration(3) is None and cog.wachtrij.get("discord", "3") is None
    await bot.close()


def test_fair_pick_rotates_players():
    q = make_queue(cooldown_rounds=0)
    people = [("twitch", str(i), f"u{i}", f"Speler{i}") for i in range(6)]
    seen = []
    for rnd in range(3):
        for p in people:
            q.join(*p)
        chosen = q.pick(2, random.Random(rnd))
        seen += [e.user_id for e in chosen]
    assert sorted(seen) == [str(i) for i in range(6)]   # 3 rondes x 2: iedereen precies één keer
    for p in people:
        q.join(*p)
    fourth = q.pick(2)
    assert all(q.games("twitch", e.user_id) == 2 for e in fourth)
    q.new_session()                                       # nieuwe stream: tellers op 0
    assert all(q.games("twitch", str(i)) == 0 for i in range(6))


def test_session_resets_after_long_break():
    from fortnite_bot.wachtrij import SESSION_GAP

    q = make_queue(cooldown_rounds=0)
    q.join("twitch", "1", "A", "AFN")
    q.pick(1)
    assert q.games("twitch", "1") == 1
    old = (datetime.now(timezone.utc) - SESSION_GAP - timedelta(minutes=1)).isoformat()
    q.storage.set_meta("jq_last_pick", old)
    assert q.games("twitch", "1") == 0                    # 8 uur niets gekozen = nieuwe stream


async def test_twitch_only_registration():
    said = []
    q = make_queue()
    q.set_open(False)
    bot = TwitchJoinBot(q, FakeHelix(follow_days=30), "kanaal", JoinRules(7, 30, False))
    bot.say = said.append

    await bot.on_message(msg("!registreer Kijker FN", user_id="t1", name="Kijker"))
    assert "geregistreerd als Kijker FN" in said[-1]
    await bot.on_message(msg("!registreer Stil", user_id="t2", name="Stil"))
    await bot.on_message(msg("!registratie", user_id="t1", name="Kijker"))
    assert "Kijker FN" in said[-1]

    # t2 was actief, maar we doen alsof dat lang geleden is: geen plek voor afwezigen
    bot.last_seen["t2"] = (bot.last_seen["t2"][0] - 3600, "Stil")
    await bot.on_message(msg("!open", user_id="m", name="Mod", badges="moderator/1"))
    assert "1 geregistreerde" in said[-1]
    assert q.get("twitch", "t1").epic == "Kijker FN" and q.get("twitch", "t2") is None

    # !join zonder naam werkt voor wie geregistreerd is
    await bot.on_message(msg("!join", user_id="t2", name="Stil"))
    assert q.get("twitch", "t2").epic == "Stil"

    await bot.on_message(msg("!uitschrijven", user_id="t1", name="Kijker"))
    assert q.registration_for_twitch("t1") is None and q.get("twitch", "t1") is None

    # zelfde regels als !join: te nieuwe volger mag zich niet registreren
    bot.helix = FakeHelix(follow_days=1)
    await bot.on_message(msg("!registreer Nieuw", user_id="t3", name="Nieuw"))
    assert "7 dagen" in said[-1] and q.registration_for_twitch("t3") is None
