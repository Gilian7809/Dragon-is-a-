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
        storage=storage, vault=vault, epic=FakeEpic(), api=api, guilds=[],
        config=SimpleNamespace(points_per_vbucks=100, support_tiers=[]),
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
    assert "+12** punten · saldo: **12**" in sent[0] and "+5** punten · saldo: **17**" in sent[1]
    assert storage.sac_get(7)[2] == 1700
    assert storage.sac_points(7, 100) == (1700, 17)

    await cog.check_user(7)
    assert len(sent) == 2  # niets dubbel

    # Recente aankoop die daarna wordt teruggestuurd: punten, totaal en rang gaan terug
    from datetime import datetime, timedelta, timezone

    role = SimpleNamespace(id=555)
    member = SimpleNamespace(roles=[])

    async def add_roles(*r, reason=None):
        member.roles += list(r)

    async def remove_roles(*r, reason=None):
        member.roles = [x for x in member.roles if x not in r]

    member.add_roles, member.remove_roles = add_roles, remove_roles
    bot.guilds = [SimpleNamespace(get_role=lambda rid: role if rid == 555 else None,
                                  get_member=lambda uid: member, name="Test")]
    bot.config.support_tiers = [(2500, 555)]

    recent = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat().replace("+00:00", "Z")
    skin = buy("p3", recent, 1500, "AthenaCharacter:cid_028")
    base = profile["data"]["stats"]["attributes"]["mtx_purchase_history"]["purchases"]
    base.append(skin)
    await cog.check_user(7)
    assert len(sent) == 3 and "+15** punten · saldo: **32**" in sent[2]
    assert storage.sac_points(7, 100) == (3200, 32) and member.roles == [role]

    skin["refundDate"] = recent  # teruggestuurd
    await cog.check_user(7)
    assert len(sent) == 4 and "teruggestuurd" in sent[3] and "−15** punten · saldo: **17**" in sent[3]
    assert storage.sac_points(7, 100) == (1700, 17)
    assert member.roles == []  # rang niet meer gehaald -> rol afgepakt

    await cog.check_user(7)
    assert len(sent) == 4  # maar één keer aftrekken

    storage.unlink_epic(7)  # ontkoppeld -> automatisch afgemeld, punten blijven
    await cog.check_user(7)
    assert storage.sac_get(7) is None
    assert storage.sac_points(7, 100) == (1700, 17)


def test_points_and_migration(tmp_path):
    import sqlite3

    # oude database (vorige versie) zonder puntenkolommen
    path = tmp_path / "oud.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE sac_watch (user_id INTEGER PRIMARY KEY, seen TEXT NOT NULL DEFAULT '[]', "
               "baseline INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL)")
    db.execute("INSERT INTO sac_watch (user_id, total, created_at) VALUES (1, 2650, 'x')")
    db.commit()
    db.close()

    s = Storage(path)
    assert s.sac_users() == [1]                      # bestaande leden blijven aangemeld
    assert s.sac_points(1, 100) == (2650, 26)        # 26 punten, rest 50 V-bucks telt later mee
    assert not s.sac_spend_points(1, 27, 100)
    assert s.sac_spend_points(1, 25, 100)
    assert s.sac_points(1, 100) == (2650, 1)
    s.sac_add_bonus(1, 10)
    s.sac_add_bonus(2, 300)                          # iemand die nooit aangemeld was
    assert s.sac_points(1, 100)[1] == 11 and s.sac_points(2, 100) == (0, 300)
    assert 2 not in s.sac_users()                    # bonus = niet automatisch aangemeld
    s.sac_add_bonus(1, -50)
    assert s.sac_points(1, 100)[1] == -39            # negatief: eerst weer aanvullen
    assert not s.sac_spend_points(1, 1, 100)         # en dan kun je niets inwisselen

    assert s.sac_disable(1) and s.sac_points(1, 100)[0] == 2650   # afmelden wist niets
    assert s.sac_enable(1) and s.sac_get(1) == ([], False, 2650)  # opnieuw aanmelden: nieuwe nulmeting


def test_extend_premium():
    from datetime import datetime, timedelta, timezone

    from fortnite_bot.premium import extend_premium

    s = Storage(":memory:")
    u1 = extend_premium(s, 1, 30, 0)
    assert abs((u1 - datetime.now(timezone.utc)) - timedelta(days=30)) < timedelta(seconds=5)
    u2 = extend_premium(s, 1, 365, 0)                # verlengen vanaf huidige einddatum
    assert abs((u2 - u1) - timedelta(days=365)) < timedelta(seconds=5)
    extend_premium(s, 2, 0, 0)                       # voor altijd
    assert extend_premium(s, 2, 30, 0) is None and s.premium_until(2) == (True, None)


async def test_roles_and_card(tmp_path):
    from fortnite_bot.creator import CreatorCode

    added = []

    class Role:
        def __init__(self, rid):
            self.id = rid

    class Member:
        roles = []

        async def add_roles(self, *roles, reason=None):
            added.extend(r.id for r in roles)

    roles = {111: Role(111), 222: Role(222)}
    guild = SimpleNamespace(name="srv", get_role=roles.get, get_member=lambda uid: Member())
    storage = Storage(":memory:")
    bot = SimpleNamespace(storage=storage, guilds=[guild], vbucks_emoji=lambda: "💰",
                          config=SimpleNamespace(points_per_vbucks=100, support_tiers=[(1000, 111), (5000, 222)],
                                                 reward_month_points=250, reward_year_points=2500))
    cog = CreatorCode.__new__(CreatorCode)
    cog.bot, cog.storage, cog.code = bot, storage, "Kind"

    storage.sac_enable(1)
    storage.sac_update(1, [], add_total=1500)
    await cog.sync_roles(1)
    assert added == [111]                            # 1.500: alleen tier 1

    user = SimpleNamespace(id=1, display_name="Gilian", display_avatar=SimpleNamespace(url="https://x/a.png"))
    e = cog.status_embed(user, "Kind", opted_in=True).to_dict()
    fields = {f["name"]: f["value"] for f in e["fields"]}
    assert "250" in fields["Prijzen"] and "2.500" in fields["Prijzen"] and "**100**" in fields["Prijzen"]
    assert "<@&111>" in fields["Huidige rang"] and "Volgende rang: <@&222> bij 5.000" in fields["Huidige rang"]
    assert "**Saldo:** 15" in fields["Huidige rang"] and "**Totaal uitgegeven:** 1.500" in fields["Huidige rang"]
    assert e["footer"]["text"] == "Gebruik code: Kind" and "description" not in e

    e2 = cog.status_embed(user, "AndereCode", opted_in=False).to_dict()
    assert "Niet aangemeld" in e2["description"] and "**AndereCode**" in e2["description"]


def test_refunded_purchase_is_subtracted(tmp_path):
    from datetime import datetime, timedelta, timezone

    from fortnite_bot.creator import new_supported_purchases, refunded_purchases
    from fortnite_bot.storage import Storage

    now = datetime.now(timezone.utc)
    iso = lambda d: d.isoformat().replace("+00:00", "Z")  # noqa: E731

    def cc(purchases):
        return {"stats": {"attributes": {
            "mtx_affiliate": "MijnCode",
            "mtx_affiliate_set_time": iso(now - timedelta(days=60)),
            "mtx_purchase_history": {"purchases": purchases},
        }}}

    oud = {"purchaseId": "oud", "purchaseDate": iso(now - timedelta(days=5)), "totalMtxPaid": 500}
    skin = {"purchaseId": "skin", "purchaseDate": iso(now - timedelta(hours=1)), "totalMtxPaid": 1500,
            "freeRefundEligible": True}  # mag nog terug, maar is NIET teruggestuurd

    s = Storage(tmp_path / "r.db")
    s.sac_enable(1)
    s.sac_update(1, ["oud"])
    new, _ = new_supported_purchases(cc([oud, skin]), {"oud"}, "MijnCode")
    assert [p.id for p in new] == ["skin"]
    assert s.sac_count_purchase(1, "skin", 1500, new[0].date)
    assert not s.sac_count_purchase(1, "skin", 1500, new[0].date)  # nooit dubbel
    assert s.sac_points(1, 100) == (1500, 15)

    counted = s.sac_counted(1, now - timedelta(days=31))
    assert refunded_purchases(cc([oud, skin]), counted) == []          # gewoon gekocht

    # 1) Epic zet een refundDate
    teruggestuurd = dict(skin, refundDate=iso(now))
    assert refunded_purchases(cc([oud, teruggestuurd]), counted) == ["skin"]
    # 2) of de aankoop verdwijnt uit de geschiedenis ("ongedaan maken")
    assert refunded_purchases(cc([oud]), counted) == ["skin"]
    # ... maar een lege/ingekorte lijst geeft geen vals alarm
    assert refunded_purchases(cc([]), counted) == []

    assert s.sac_refund(1, "skin") == 1500
    assert s.sac_refund(1, "skin") == 0                                 # maar één keer aftrekken
    assert s.sac_points(1, 100) == (0, 0)
    assert s.sac_counted(1, now - timedelta(days=31)) == []

    # Al teruggestuurd vóór de bot hem zag: telt nooit mee
    new, _ = new_supported_purchases(cc([oud, teruggestuurd]), {"oud"}, "MijnCode")
    assert new == []
