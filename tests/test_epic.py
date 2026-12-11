"""Tests voor de Epic-client, STW-parsing en premium (met een nep-Epic-server, geen internet)."""
from datetime import datetime, timedelta, timezone

import aiohttp
import pytest
from aiohttp import web

from fortnite_bot import epic
from fortnite_bot.epic import (
    DeviceAuth, EpicClient, EpicError, Vault, extract_code, founders_packs,
    locker_item_ids, mission_type, parse_friend_codes, parse_mission_alerts, reward_name, summarize_campaign,
)
from fortnite_bot.storage import Storage

CODE = "0123456789abcdef0123456789abcdef"

WORLD = {
    "theaters": [{"uniqueId": "T1", "displayName": {"en": "Twine Peaks"}}],
    "missions": [{"theaterId": "T1", "availableMissions": [{
        "tileIndex": 7,
        "missionGenerator": "/SaveTheWorld/World/MissionGens/MissionGen_1Gate_New.MissionGen_1Gate_New_C",
        "missionDifficultyInfo": {"rowName": "Theater_Endgame_Zone5"},
    }]}],
    "missionAlerts": [{"theaterId": "T1", "availableMissionAlerts": [
        {"tileIndex": 7, "availableUntil": "2026-12-11T00:00:00.000Z",
         "missionAlertRewards": {"items": [{"itemType": "AccountResource:currency_mtxswap", "quantity": 80}]}},
        {"tileIndex": 99, "missionAlertRewards": {"items": [
            {"itemType": "Hero:hid_commando_007_sr_t01", "quantity": 1}]}},
        {"tileIndex": 98, "missionAlertRewards": {"items": [
            {"itemType": "AccountResource:heroxp", "quantity": 500}]}},
    ]}],
}


def test_extract_code():
    assert extract_code(CODE) == CODE
    assert extract_code(f'{{"redirectUrl":"x","authorizationCode":"{CODE}","sid":null}}') == CODE
    assert extract_code("hallo") is None
    assert extract_code(CODE + "00") is None


def test_vault_roundtrip():
    v = Vault(Vault.new_key())
    assert v.decrypt(v.encrypt("geheim")) == "geheim"
    with pytest.raises(EpicError):
        Vault(Vault.new_key()).decrypt(v.encrypt("geheim"))


def test_mission_parsing():
    alerts = parse_mission_alerts(WORLD)
    assert len(alerts) == 3
    a = alerts[0]
    assert (a.theater, a.mission, a.difficulty, a.vbucks) == ("Twine Peaks", "Fight the Storm", "Endgame 5", 80)
    assert alerts[1].rewards == [("Legendary Hero", 1)]
    assert alerts[1].mission == "Missie"
    assert mission_type("MissionGen_EvacuateShelter_C") == "Evacuate the Shelter"
    assert reward_name("AccountResource:reagent_evolverarity_sr") == "Legendary Flux"


def test_campaign_and_founders():
    assert not summarize_campaign({}).has_stw
    s = summarize_campaign({
        "stats": {"attributes": {"level": 310, "collection_book": {"maxBookXpLevelAchieved": 120},
                                 "research_levels": {"fortitude": 120, "offense": 120}}},
        "items": {
            "a": {"templateId": "Hero:hid_x"}, "b": {"templateId": "Schematic:sid_y"},
            "c": {"templateId": "Worker:w"}, "d": {"templateId": "Worker:w2"},
            "e": {"templateId": "Quest:daily_destroyfiretrucks", "attributes": {"quest_state": "Active"}},
            "f": {"templateId": "Quest:daily_old", "attributes": {"quest_state": "Claimed"}},
        },
    })
    assert (s.commander_level, s.collection_book_level, s.heroes, s.schematics, s.survivors) == (310, 120, 1, 1, 2)
    assert s.research["fortitude"] == 120
    assert s.daily_quests == ["destroyfiretrucks"]

    packs = founders_packs({"items": {"x": {"templateId": "Token:FoundersPack_3"}, "y": {"templateId": "Token:other"}}})
    assert packs == ["Super Deluxe Founder's Pack"]
    codes = parse_friend_codes([{"codeId": "ABCD-1234", "codeType": "CodeToken:FounderFriendInvite",
                                 "dateCreated": "2017-07-25T00:00:00.000Z"}, {"codeType": "x"}])
    assert len(codes) == 1 and codes[0].code == "ABCD-1234" and codes[0].created.year == 2017


def test_premium_storage():
    s = Storage(":memory:")
    now = datetime.now(timezone.utc)
    assert s.premium_until(1) == (False, None)
    s.grant_premium(1, None, 99, "betaald")
    assert s.premium_until(1) == (True, None)
    s.grant_premium(2, now - timedelta(days=1), 99)
    ok, until = s.premium_until(2)
    assert not ok and until is not None
    assert [r[0] for r in s.list_premium()] == [1, 2]
    assert s.revoke_premium(1) and not s.revoke_premium(1)

    s.link_epic(5, "acc", "Naam", "dev", "enc")
    assert s.get_epic(5) == ("acc", "Naam", "dev", "enc")
    assert s.unlink_epic(5) and s.get_epic(5) is None


async def test_epic_client_flow(monkeypatch):
    """Volledige flow tegen een nep-Epic-server: code -> device auth -> token -> data."""
    calls: list[str] = []

    async def oauth(req):
        form = await req.post()
        calls.append(f"oauth:{form['grant_type']}")
        assert req.headers["Authorization"].startswith("basic ")
        if form["grant_type"] == "authorization_code" and form["code"] != CODE:
            return web.json_response({"errorCode": "errors.com.epicgames.account.oauth.authorization_code_not_found",
                                      "errorMessage": "nope"}, status=400)
        return web.json_response({"access_token": "tok", "expires_in": 7200, "account_id": "acc",
                                  "displayName": "Speler"})

    async def device_auth(req):
        assert req.headers["Authorization"] == "bearer tok"
        if req.content_type != "application/json":  # zoals de echte Epic-server
            return web.json_response({"errorCode": "errors.com.epicgames.common.unsupported_media_type",
                                      "errorMessage": "unsupported media type"}, status=415)
        return web.json_response({"deviceId": "dev", "secret": "sec", "accountId": "acc"})

    async def delete_device(req):
        calls.append("delete")
        return web.Response(status=204)

    async def world(req):
        return web.json_response(WORLD)

    async def query(req):
        assert req.content_type == "application/json"
        if req.query["profileId"] == "athena":
            return web.json_response({"profileChanges": [{"profile": {"items": {
                "x": {"templateId": "AthenaCharacter:cid_028"}}}}]})
        assert req.query["profileId"] == "campaign"
        return web.json_response({"profileChanges": [{"profile": {"stats": {"attributes": {"level": 5}}}}]})

    async def friendcodes(req):
        return web.json_response([{"codeId": "AAAA", "codeType": "CodeToken:FounderFriendInvite"}])

    async def friendcodes_xbox(req):
        return web.json_response([{"codeId": "XBOX1", "codeType": "CodeToken:FounderFriendInvite_XBOX"}])

    app = web.Application()
    app.router.add_post("/account/api/oauth/token", oauth)
    app.router.add_post("/account/api/public/account/acc/deviceAuth", device_auth)
    app.router.add_delete("/account/api/public/account/acc/deviceAuth/dev", delete_device)
    app.router.add_get("/fortnite/api/game/v2/world/info", world)
    app.router.add_post("/fortnite/api/game/v2/profile/acc/client/QueryProfile", query)
    app.router.add_get("/fortnite/api/game/v2/friendcodes/acc/epic", friendcodes)
    app.router.add_get("/fortnite/api/game/v2/friendcodes/acc/xbox", friendcodes_xbox)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    monkeypatch.setattr(epic, "ACCOUNT_URL", f"http://127.0.0.1:{port}/account/api")
    monkeypatch.setattr(epic, "FORTNITE_URL", f"http://127.0.0.1:{port}/fortnite/api")
    try:
        async with aiohttp.ClientSession() as session:
            client = EpicClient(session)
            with pytest.raises(EpicError) as ei:
                await client.create_device_auth("f" * 32)
            assert ei.value.status == 400
            auth = await client.create_device_auth(CODE)
            assert auth == DeviceAuth("acc", "dev", "sec", "Speler")

            fresh = EpicClient(session)  # nieuwe client: moet via device_auth inloggen
            assert parse_mission_alerts(await fresh.world_info(auth))[0].vbucks == 80
            assert (await fresh.query_profile(auth, "campaign"))["stats"]["attributes"]["level"] == 5
            assert locker_item_ids(await fresh.query_profile(auth, "athena")) == ["cid_028"]
            codes = parse_friend_codes(await fresh.all_friend_codes(auth))
            assert [(c.code, c.platform) for c in codes] == [("AAAA", "epic"), ("XBOX1", "xbox")]
            await fresh.delete_device_auth(auth)
    finally:
        await runner.cleanup()
    assert calls == ["oauth:authorization_code", "oauth:authorization_code", "oauth:device_auth", "delete"]


def test_account_stats_and_favorite():
    from fortnite_bot.epic import account_stats, favorite_outfit

    cc = {
        "stats": {"attributes": {"in_app_purchases": {"fulfillmentCounts": {
            "FN_2800_POINTS": 69, "FN_13500_POINTS": 1, "FN_1000_POINTS": 95,
            "FN_1000_POINTS_PS4": 5, "FN_STARTER_PACK": 3, "FN_5000_POINTS": 0,
        }}}},
        "items": {
            "a": {"templateId": "Currency:MtxPurchased", "quantity": 1200},
            "b": {"templateId": "Currency:MtxComplimentary", "quantity": 300},
            "c": {"templateId": "Token:something", "quantity": 9},
        },
    }
    st = account_stats(cc)
    assert st.vbucks_packs == [(1000, 100), (2800, 69), (13500, 1)]
    assert st.purchased_total == 1000 * 100 + 2800 * 69 + 13500
    assert st.vbucks_balance == 1500
    assert account_stats({}).vbucks_packs == []

    assert favorite_outfit({"stats": {"attributes": {"favorite_character": "AthenaCharacter:cid_028"}}}) == "cid_028"
    assert favorite_outfit({"stats": {"attributes": {"favorite_character": "guid1"}},
                            "items": {"guid1": {"templateId": "AthenaCharacter:cid_x"}}}) == "cid_x"
    assert favorite_outfit({}) is None


def test_stw_info_helpers():
    from fortnite_bot.epic import building_materials, mask_name, stw_editions

    assert summarize_campaign({"stats": {"attributes": {
        "level": 205, "daily_rewards": {"totalDaysLoggedIn": 88}}}}).daily_reward_days == 88

    mats = building_materials({"items": {
        "a": {"templateId": "WorldItem:WoodItemData", "quantity": 5000},
        "b": {"templateId": "WorldItem:StoneItemData", "quantity": 3000},
        "c": {"templateId": "WorldItem:StoneItemData", "quantity": 2000},
        "d": {"templateId": "Ingredient:Ingredient_Nuts_Bolts", "quantity": 99},
    }})
    assert mats == {"wood": 5000, "stone": 5000, "metal": 0}

    assert mask_name("Speler123") == "S*******3"
    assert mask_name("Yo") == "Y*"

    new, eds = stw_editions({"items": {"x": {"templateId": "Token:campaignaccess"}}}, has_campaign=False)
    assert new and not any(h for _, h in eds)
    new, eds = stw_editions({"items": {"x": {"templateId": "Token:FoundersPack_2"}}}, has_campaign=True)
    assert not new and dict(eds)["Deluxe Edition"] and not dict(eds)["Ultimate Edition"]
    new, _ = stw_editions({}, has_campaign=False)
    assert not new  # geen STW


async def test_temp_session(monkeypatch):
    """Eenmalig: geen deviceAuth aanmaken, token verloopt, en wordt ingetrokken bij Epic."""
    import time as _time

    calls: list[str] = []

    async def oauth(req):
        form = await req.post()
        calls.append(f"oauth:{form['grant_type']}")
        return web.json_response({"access_token": "tmp", "expires_in": 7200, "account_id": "acc",
                                  "displayName": "Vriend"})

    async def device_auth(req):
        calls.append("deviceAuth")
        return web.json_response({}, status=500)

    async def kill(req):
        calls.append(f"kill:{req.match_info['token']}")
        return web.Response(status=204)

    async def world(req):
        assert req.headers["Authorization"] == "bearer tmp"
        return web.json_response(WORLD)

    app = web.Application()
    app.router.add_post("/account/api/oauth/token", oauth)
    app.router.add_post("/account/api/public/account/acc/deviceAuth", device_auth)
    app.router.add_delete("/account/api/oauth/sessions/kill/{token}", kill)
    app.router.add_get("/fortnite/api/game/v2/world/info", world)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    monkeypatch.setattr(epic, "ACCOUNT_URL", f"http://127.0.0.1:{port}/account/api")
    monkeypatch.setattr(epic, "FORTNITE_URL", f"http://127.0.0.1:{port}/fortnite/api")
    try:
        async with aiohttp.ClientSession() as session:
            client = EpicClient(session)
            auth = await client.start_temp_session(CODE, max_minutes=30)
            assert auth.is_temp and auth.device_id == "" and auth.secret == ""
            assert 29 * 60 < auth.temp_expires - _time.time() <= 30 * 60  # 30 min, niet 2 uur
            assert parse_mission_alerts(await client.world_info(auth))[0].vbucks == 80

            auth.temp_expires = _time.time() - 1
            with pytest.raises(EpicError) as ei:
                await client.world_info(auth)
            assert ei.value.code == epic.TEMP_EXPIRED
            await client.end_temp_session(auth)
    finally:
        await runner.cleanup()
    assert calls == ["oauth:authorization_code", "kill:tmp"]  # nooit deviceAuth of device_auth-login


def test_multiple_epic_accounts(tmp_path):
    from fortnite_bot.storage import Storage

    s = Storage(tmp_path / "m.db")
    s.link_epic(5, "a1", "Hoofd", "d1", "e1")
    s.link_epic(5, "a2", "Reserve", "d2", "e2")
    assert s.get_epic(5)[0] == "a1"  # eerste account = hoofdaccount
    assert [(r[0], r[4]) for r in s.list_epic(5)] == [("a1", True), ("a2", False)]
    assert s.set_main_epic(5, "a2") and s.get_epic(5)[0] == "a2"
    assert not s.set_main_epic(5, "bestaat-niet")
    # opnieuw koppelen van hetzelfde account werkt het bij, zonder dubbel
    s.link_epic(5, "a2", "Reserve2", "d3", "e3")
    assert len(s.list_epic(5)) == 2 and s.get_epic(5) == ("a2", "Reserve2", "d3", "e3")
    # hoofdaccount weg -> het andere wordt hoofdaccount
    assert s.unlink_epic(5, "a2")
    assert s.get_epic(5)[0] == "a1" and s.list_epic(5)[0][4]
    assert s.unlink_epic(5) and s.list_epic(5) == []


def test_migrate_old_epic_table(tmp_path):
    import sqlite3

    from fortnite_bot.storage import Storage

    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE epic_accounts (user_id INTEGER PRIMARY KEY, account_id TEXT, "
                "display_name TEXT, device_id TEXT, secret_enc TEXT, linked_at TEXT)")
    con.execute("INSERT INTO epic_accounts VALUES (9, 'acc', 'Oud', 'dev', 'enc', '2026-01-01')")
    con.commit()
    con.close()
    s = Storage(db)
    assert s.get_epic(9) == ("acc", "Oud", "dev", "enc")
    assert s.list_epic(9)[0][4] is True


def test_account_resources():
    from fortnite_bot.epic import account_resources

    campaign = {"items": {
        "1": {"templateId": "AccountResource:eventcurrency_scaling", "quantity": 1200},
        "2": {"templateId": "AccountResource:reagent_evolverarity_sr", "quantity": 7},
        "3": {"templateId": "AccountResource:reagent_alteration_upgrade_sr", "quantity": 30},
        "4": {"templateId": "AccountResource:reagent_c_t01", "quantity": 0},
        "5": {"templateId": "Hero:hid_x_sr_t01", "quantity": 1},
    }}
    names = {n: q for _, n, q in account_resources(campaign)}
    assert names == {"Gold": 1200, "Legendary Flux": 7, "Legendary PERK-UP!": 30}
