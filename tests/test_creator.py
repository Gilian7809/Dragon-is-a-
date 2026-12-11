"""Tests voor creator code-meldingen (nepdata, geen internet)."""
from pathlib import Path
from types import SimpleNamespace

from fortnite_bot.creator import CreatorCode, code_matches, new_supported_purchases
from fortnite_bot.epic import Vault, creator_code, pretty_item, purchases
from fortnite_bot.storage import Storage

from test_bot import RAW


def cc(code="Kind", set_time="2026-10-01T00:00:00.000Z", buys=(), gifts=()):
    return {"stats": {"attributes": {
        "mtx_affiliate": code,
        "mtx_affiliate_set_time": set_time,
        "mtx_purchase_history": {"purchases": list(buys)},
        "gift_history": {"gifts": list(gifts)},
    }}}


def buy(pid, date, mtx, *items):
    return {"purchaseId": pid, "purchaseDate": date, "totalMtxPaid": mtx,
            "lootResult": [{"itemType": i, "quantity": 1} for i in items]}


def test_parsing():
    data = cc(buys=[buy("p1", "2026-10-02T00:02:00Z", 1500, "AthenaCharacter:cid_028")],
              gifts=[{"date": "2026-10-02T00:03:00Z", "toAccountId": "acc2", "offerId": "v2:/abc",
                      "totalMtxPaid": 500}])
    assert creator_code(data) == "Kind"
    ps = purchases(data)
    assert [(p.id, p.vbucks, p.items, p.gift_to) for p in ps] == [
        ("p1", 1500, ["AthenaCharacter:cid_028"], None),
        ("gift:acc2:2026-10-02T00:03:00Z", 500, ["Offer:v2:/abc"], "acc2"),
    ]
    assert purchases({}) == [] and creator_code({}) is None
    assert pretty_item("SparksSong:sid_green_hill_zone") == "green hill zone"
    assert code_matches(" kind ", "Kind") and not code_matches(None, "Kind")


def test_which_purchases_count():
    old = buy("old", "2026-09-01T00:00:00Z", 800, "AthenaDance:eid_floss")      # vóór code ingesteld
    new = buy("new", "2026-10-05T00:00:00Z", 1200, "AthenaCharacter:cid_028")
    free = buy("free", "2026-10-06T00:00:00Z", 0, "AthenaDance:eid_x")          # gratis item
    seen = buy("seen", "2026-10-07T00:00:00Z", 500, "AthenaDance:eid_y")
    found, ids = new_supported_purchases(cc(buys=[old, new, free, seen]), {"seen"}, "kind")
    assert [p.id for p in found] == ["new"]
    assert ids == ["old", "new", "free", "seen"]
    found, _ = new_supported_purchases(cc(code="AndereCode", buys=[new]), set(), "Kind")
    assert found == []  # andere code: niet melden


def test_storage():
    s = Storage(":memory:")
    assert s.sac_enable(1) and not s.sac_enable(1)
    assert s.sac_get(1) == ([], False, 0)
    s.sac_update(1, ["a"], add_total=500)
    s.sac_update(1, ["a", "b"], add_total=300)
    assert s.sac_get(1) == (["a", "b"], True, 800)
    assert s.sac_top() == [(1, 800)] and s.sac_users() == [1]
    assert s.sac_disable(1) and s.sac_get(1) is None


async def test_poll_announces_only_new(tmp_path: Path):
    """Eerste controle = nulmeting; daarna alleen nieuwe aankopen met de code melden."""
    from fortnite_bot.api import FortniteAPI

    sent = []

    class Channel:
        async def send(self, embed=None, **k):
            sent.append(embed.description)

    profile = {"data": cc(buys=[buy("p1", "2026-10-02T00:00:00Z", 800, "AthenaDance:eid_floss")])}

    class FakeEpic:
        async def query_profile(self, auth, pid):
            return profile["data"]

        async def account_names(self, auth, ids):
            return {"acc2": "Trash7129"}

    vault = Vault(Vault.new_key())
    storage = Storage(":memory:")
    api = FortniteAPI(None, tmp_path)
    api.set_cosmetics(RAW)
    bot = SimpleNamespace(
        storage=storage, vault=vault, epic=FakeEpic(), api=api,
        get_channel=lambda cid: Channel(), vbucks_emoji=lambda: "💰",
    )
    cog = CreatorCode.__new__(CreatorCode)  # zonder achtergrondtaak te starten
    cog.bot, cog.storage, cog.code, cog.channel_id = bot, storage, "Kind", 42

    storage.link_epic(7, "acc", "Gilian", "dev", vault.encrypt("sec"))
    storage.sac_enable(7)
    await cog.check_user(7)
    assert sent == []  # nulmeting

    profile["data"] = cc(
        buys=[buy("p1", "2026-10-02T00:00:00Z", 800, "AthenaDance:eid_floss"),
              buy("p2", "2026-10-03T00:00:00Z", 1200, "AthenaCharacter:cid_028")],
        gifts=[{"date": "2026-10-04T00:00:00Z", "toAccountId": "acc2", "totalMtxPaid": 500,
                "lootList": [{"itemType": "SparksSong:sid_green_hill_zone_act2"}]}],
    )
    await cog.check_user(7)
    assert len(sent) == 2
    assert "<@7>" in sent[0] and "**Kind**" in sent[0] and "1.200" in sent[0] and "Renegade Raider" in sent[0]
    assert "cadeau aan **Trash7129**" in sent[1] and "green hill zone act2" in sent[1]
    assert storage.sac_get(7)[2] == 1700

    await cog.check_user(7)
    assert len(sent) == 2  # niets dubbel

    storage.unlink_epic(7)  # ontkoppeld -> automatisch afgemeld
    await cog.check_user(7)
    assert storage.sac_get(7) is None
