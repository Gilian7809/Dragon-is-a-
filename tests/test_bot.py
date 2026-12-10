"""Tests met nepdata in het formaat van fortnite-api.com (geen netwerk nodig)."""
from pathlib import Path

from PIL import Image, ImageDraw

from fortnite_bot import prices
from fortnite_bot.api import FortniteAPI
from fortnite_bot.models import Cosmetic, Shop
from fortnite_bot.render import Tile, render_grid, sort_key
from fortnite_bot.storage import Storage


def raw(id, name, type_, rarity, shop_history=None, series=None, tags=None):
    d = {
        "id": id,
        "name": name,
        "description": f"Beschrijving van {name}",
        "type": {"value": type_, "displayValue": type_.capitalize()},
        "rarity": {"value": rarity, "displayValue": rarity.capitalize()},
        "images": {"icon": f"https://example.invalid/{id}.png"},
        "introduction": {"text": "Introduced in Chapter 1, Season 1."},
        "shopHistory": shop_history,
        "gameplayTags": tags,
    }
    if series:
        d["series"] = {"value": series, "colors": ["5cf2f3ff", "1d5e75ff"]}
    return d


RAW = [
    raw("CID_028", "Renegade Raider", "outfit", "rare", ["2017-11-01T00:00:00Z"]),
    raw("CID_035", "Black Knight", "outfit", "legendary",
        tags=["Cosmetics.Source.Season2.BattlePass.Paid"]),  # Battle Pass
    raw("CID_ICON", "Ninja", "outfit", "icon", ["2020-01-17T00:00:00Z"], series="Icon Series"),
    raw("BID_001", "Raider's Revenge Bag", "backpack", "rare", ["2017-11-01T00:00:00Z"]),
    raw("Pickaxe_Lockjaw", "Raider's Revenge", "pickaxe", "epic", ["2018-01-01T00:00:00Z"]),
    raw("EID_Floss", "Floss", "emote", "rare"),
    raw("EID_Orange", "Orange Justice", "emote", "uncommon"),
    raw("Glider_Mako", "Mako", "glider", "uncommon", ["2018-02-01T00:00:00Z"]),
    raw("CID_MYTH", "Midas", "outfit", "mythic", ["2023-01-01T00:00:00Z"]),
]


def make_api(tmp_path: Path) -> FortniteAPI:
    api = FortniteAPI(session=None, cache_dir=tmp_path)  # type: ignore[arg-type]
    api.set_cosmetics(RAW)
    return api


def test_parse_and_search(tmp_path):
    api = make_api(tmp_path)
    assert len(api.cosmetics) == len(RAW)
    assert api.search("renegade")[0].id == "CID_028"
    # namen die beginnen met de zoekterm eerst, daarbinnen outfits eerst
    hits = [c.name for c in api.search("raider")]
    assert hits[:2] == ["Raider's Revenge", "Raider's Revenge Bag"]
    assert "Renegade Raider" in hits
    assert api.resolve("CID_035").name == "Black Knight"
    assert api.resolve("blak knight").id == "CID_035"  # typfout via difflib
    assert api.resolve("bestaat niet echt") is None
    # leeg veld: recentste shop-outfits eerst
    assert [c.name for c in api.search("")] == ["Midas", "Ninja", "Renegade Raider"]


def test_prices(tmp_path):
    api = make_api(tmp_path)
    s = Storage(":memory:")
    p = lambda i: prices.price_for(api.get(i), s)  # noqa: E731
    assert p("CID_028") == prices.Price(1200, "estimate")
    assert p("CID_035") == prices.Price(None, "unavailable")  # Battle Pass
    assert p("EID_Floss") == prices.Price(500, "estimate")  # geen shopgeschiedenis: toch geschat
    assert p("CID_ICON").amount == 1500  # series -> epic-tier
    assert p("CID_MYTH").amount == 2000  # mythic -> legendary-tier
    assert p("BID_001").text == "Inbegrepen"
    assert p("CID_028").text == "~1.200"

    shop = Shop.from_api({
        "date": "2026-12-10T00:00:00Z",
        "entries": [
            {"regularPrice": 1500, "finalPrice": 1200, "brItems": [RAW[0], RAW[3]]},
            {"regularPrice": 2500, "finalPrice": 2000, "bundle": {"name": "Set"}, "brItems": [RAW[4], RAW[7]]},
            {"regularPrice": 1500, "finalPrice": 1500, "tracks": [{"id": "x"}]},  # jam track: overgeslagen
        ],
    })
    assert len(shop.entries) == 2
    assert prices.record_shop(shop, s) == 1
    assert p("CID_028") == prices.Price(1500, "shop")
    assert p("BID_001") == prices.Price(0, "shop")
    assert p("Pickaxe_Lockjaw").kind == "estimate"  # bundel telt niet
    assert prices.total_value([p("CID_028"), p("CID_035"), p("Pickaxe_Lockjaw")]) == 1500 + 1200


def test_old_shop_format():
    shop = Shop.from_api({"date": "d", "featured": {"entries": [{"regularPrice": 800, "items": [RAW[5]]}]}})
    assert shop.entries[0].items[0].name == "Floss"


def test_storage():
    s = Storage(":memory:")
    assert s.add_items(1, ["a", "b", "a"]) == 2
    assert s.add_items(1, ["a"]) == 0
    assert s.get_locker(1) == ["a", "b"]
    assert s.get_locker(2) == []
    assert s.remove_item(1, "a") and not s.remove_item(1, "a")
    assert s.clear_locker(1) == 1


def fake_icon(text: str) -> Image.Image:
    img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((70, 30, 186, 146), fill=(240, 200, 170, 255))
    d.rectangle((60, 150, 196, 256), fill=(60, 60, 90, 255))
    d.text((128, 88), text[:2].upper(), fill="black", anchor="mm")
    return img


def test_render_locker(tmp_path):
    api = make_api(tmp_path)
    s = Storage(":memory:")
    cs = sorted(api.cosmetics.values(), key=sort_key)
    tiles = [Tile(c, prices.price_for(c, s), fake_icon(c.name) if i % 4 else None) for i, c in enumerate(cs)]
    total = prices.total_value([t.price for t in tiles])
    buf, ext = render_grid("LOCKER VAN TESTER", tiles, subtitle="testje", total_value=total)
    assert ext == "png"
    img = Image.open(buf)
    assert img.width >= 900 and img.height > 300
    out = Path(__file__).parent / "output"
    out.mkdir(exist_ok=True)
    img.save(out / "locker_voorbeeld.png")


def test_render_many_tiles():
    c = Cosmetic.from_api(RAW[0])
    buf, _ = render_grid("VEEL", [Tile(c, prices.Price(1200, "shop"))] * 250)
    assert Image.open(buf).width > 1000


def test_locker_sync_and_split(tmp_path):
    from fortnite_bot.bot import LOCKER_CHUNK, split_locker
    from fortnite_bot.epic import locker_item_ids

    api = make_api(tmp_path)
    athena = {"items": {
        "a": {"templateId": "AthenaCharacter:cid_028"},       # kleine letters zoals Epic
        "b": {"templateId": "AthenaDance:eid_floss"},
        "c": {"templateId": "Quest:quest_xyz"},               # geen cosmetic
        "d": {"templateId": "AthenaCharacter:cid_onbekend"},  # niet in de lijst
    }}
    ids = locker_item_ids(athena)
    assert ids == ["cid_028", "eid_floss", "cid_onbekend"]
    found = [c.id for c in map(api.get_ci, ids) if c]
    assert found == ["CID_028", "EID_Floss"]

    s = Storage(":memory:")
    s.add_items(1, ["oud"])
    assert s.replace_locker(1, found) == 2
    assert s.get_locker(1) == found

    # klein: één afbeelding
    assert len(split_locker(list(api.cosmetics.values()))) == 1
    # groot: per soort, grote soort in delen
    outfit, emote = Cosmetic.from_api(RAW[0]), Cosmetic.from_api(RAW[5])
    big = [outfit] * 650 + [emote] * 40
    groups = split_locker(big)
    assert [(label, len(items)) for label, items in groups] == [
        ("OUTFIT (1/3)", LOCKER_CHUNK), ("OUTFIT (2/3)", LOCKER_CHUNK), ("OUTFIT (3/3)", 50), ("EMOTE", 40)]


def test_render_full_chunk_fits_discord():
    """300 tegels met plaatjes moeten onder Discords limiet van 10 MB blijven."""
    cs = [Cosmetic.from_api(r) for r in RAW]
    tiles = [Tile(cs[i % len(cs)], prices.Price(1500, "shop"), fake_icon(str(i))) for i in range(300)]
    buf, ext = render_grid("LOCKER VAN TESTER · OUTFIT (1/3)", tiles, subtitle="300 Outfit", total_value=450000)
    assert buf.getbuffer().nbytes < 10 * 1024 * 1024, (ext, buf.getbuffer().nbytes)


def test_pack_files():
    from fortnite_bot.bot import pack_files

    MB = 1024 * 1024
    assert pack_files([], limit=10 * MB) == []
    assert pack_files([2 * MB] * 4, limit=10 * MB) == [[0, 1, 2, 3]]
    assert pack_files([4 * MB, 4 * MB, 4 * MB], limit=10 * MB) == [[0, 1], [2]]
    assert pack_files([MB // 10] * 12, limit=10 * MB) == [list(range(10)), [10, 11]]
    assert pack_files([12 * MB, MB], limit=10 * MB) == [[0], [1]]  # te groot alleen: eigen bericht


def test_multi_jpeg_smaller():
    cs = [Cosmetic.from_api(r) for r in RAW]
    tiles = [Tile(cs[i % len(cs)], prices.Price(800, "shop"), fake_icon(str(i))) for i in range(300)]
    png, e1 = render_grid("X", tiles)
    jpg, e2 = render_grid("X", tiles, jpeg=True)
    assert (e1, e2) == ("png", "jpg")
    assert jpg.getbuffer().nbytes < 3 * 1024 * 1024


def test_for_sale_tags():
    def c(tags, history=None):
        return Cosmetic.from_api(raw("X", "X", "outfit", "epic", history, tags=tags))

    assert prices.for_sale(c(None))  # onbekend: wel
    assert prices.for_sale(c(["Cosmetics.Source.ItemShop"]))
    assert not prices.for_sale(c(["Cosmetics.Source.Season7.BattlePass.Paid"]))
    assert not prices.for_sale(c(["Cosmetics.Source.Promo"]))
    assert prices.for_sale(c(["Cosmetics.Source.Promo"], ["2020-01-01"]))  # shopgeschiedenis wint


def test_rate_limit(monkeypatch):
    import fortnite_bot.bot as botmod

    now = [1000.0]
    monkeypatch.setattr(botmod.time, "time", lambda: now[0])
    rl = botmod.RateLimit(300)
    assert rl.retry_after(1) == 0
    rl.hit(1)
    assert rl.retry_after(1) == 300 and rl.retry_after(2) == 0
    now[0] += 301
    assert rl.retry_after(1) == 0


async def test_locker_embed_privacy(tmp_path):
    from types import SimpleNamespace

    from fortnite_bot.bot import Config, Fortnite, FortniteBot

    bot = FortniteBot(Config(token="x", data_dir=tmp_path))
    bot.api = make_api(tmp_path)
    cog = Fortnite(bot)
    try:
        bot.storage.set_account_stats(1, {"epic_name": "GeheimeNaam", "favorite": "cid_028",
                                          "vbucks_packs": [[1000, 5]], "vbucks_balance": 999})
        user = SimpleNamespace(id=1, display_name="Vriend", display_avatar=SimpleNamespace(url="https://x/a.png"))
        cs = sorted(bot.api.cosmetics.values(), key=sort_key)
        ps = [prices.price_for(c, bot.storage) for c in cs]

        mine = str(cog.locker_embed(user, cs, ps, 1, own=True).to_dict())
        assert "GeheimeNaam" in mine and "Gekochte V-bucks" in mine and "saldo" in mine

        other = cog.locker_embed(user, cs, ps, 1, own=False).to_dict()
        text = str(other)
        assert "GeheimeNaam" not in text and "Gekochte V-bucks" not in text and "saldo" not in text
        assert other["author"]["name"] == "Vriend"
        assert other["thumbnail"]["url"].endswith("CID_028.png")  # favoriete skin mag wel
    finally:
        cog.shop_task.cancel()
        await bot.close()
