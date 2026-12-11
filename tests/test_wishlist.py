"""Tests voor verlanglijstjes (nepdata, geen internet)."""
from types import SimpleNamespace

import discord

from fortnite_bot.api import FortniteAPI
from fortnite_bot.models import Shop
from fortnite_bot.storage import Storage
from fortnite_bot.wishlist import Wishlist, shop_offers

from test_bot import RAW


def make_shop():
    return Shop.from_api({"date": "2026-12-11T00:00:00Z", "entries": [
        {"regularPrice": 1200, "finalPrice": 1200, "brItems": [RAW[0]]},                     # Renegade los
        {"regularPrice": 2500, "finalPrice": 2000, "bundle": {"name": "Raider Set"},
         "brItems": [RAW[0], RAW[4]]},                                                       # + bundel
        {"regularPrice": 800, "finalPrice": 600, "brItems": [RAW[7]]},                       # Mako, korting
    ]})


def test_shop_offers():
    o = shop_offers(make_shop())
    assert (o["cid_028"].price, o["cid_028"].bundle) == (1200, None)        # los gaat voor bundel
    assert (o["pickaxe_lockjaw"].price, o["pickaxe_lockjaw"].bundle) == (2000, "Raider Set")
    assert o["glider_mako"].price == 600                                     # prijs met korting
    assert shop_offers(None) == {}


def test_storage():
    s = Storage(":memory:")
    assert s.wishlist_add(1, "CID_028") and not s.wishlist_add(1, "CID_028")
    s.wishlist_add(1, "Glider_Mako")
    s.wishlist_add(2, "CID_028")
    assert s.wishlist_get(1) == ["CID_028", "Glider_Mako"]
    assert s.wishlist_watchers(["CID_028", "Glider_Mako"]) == {1: ["CID_028", "Glider_Mako"], 2: ["CID_028"]}
    s.wishlist_set_notify(2, False)
    assert s.wishlist_watchers(["CID_028"]) == {1: ["CID_028"]}  # meldingen uit
    assert not s.wishlist_notify(2) and s.wishlist_notify(1)
    assert s.wishlist_remove(1, "CID_028") and not s.wishlist_remove(1, "CID_028")
    assert s.wishlist_watchers([]) == {}


async def test_new_shop_notifications(tmp_path, monkeypatch):
    import fortnite_bot.wishlist as wl

    async def no_sleep(_):
        pass
    monkeypatch.setattr(wl.asyncio, "sleep", no_sleep)

    dms, channel_msgs = [], []

    class User:
        def __init__(self, uid):
            self.uid = uid

        async def send(self, embed=None):
            if self.uid == 2:  # deze gebruiker heeft DM's dicht
                raise discord.Forbidden(SimpleNamespace(status=403, reason="x"), "dicht")
            dms.append((self.uid, embed.description))

    class Channel:
        async def send(self, content=None, embed=None, **k):
            channel_msgs.append((content, embed.description))

    api = FortniteAPI(None, tmp_path)
    api.set_cosmetics(RAW)
    storage = Storage(":memory:")
    bot = SimpleNamespace(api=api, storage=storage, vbucks_emoji=lambda: "💰", current_shop=None,
                          get_user=lambda uid: User(uid), get_channel=lambda cid: Channel())
    cog = Wishlist.__new__(Wishlist)
    cog.bot, cog.storage, cog.channel_id = bot, storage, 99

    storage.wishlist_add(1, "CID_028")
    storage.wishlist_add(1, "CID_035")        # niet in de shop
    storage.wishlist_add(2, "Glider_Mako")
    storage.wishlist_add(3, "Glider_Mako")
    storage.wishlist_set_notify(3, False)

    await cog.on_new_fortnite_shop(make_shop())
    assert dms == [(1, "**Renegade Raider**: 💰 1.200")]
    assert channel_msgs == [("<@2>", "**Mako**: 💰 600")]  # DM dicht -> kanaal; 3 heeft meldingen uit

    # Weergave van het lijstje
    bot.current_shop = make_shop()
    user = SimpleNamespace(display_name="Gilian")
    e = cog.wishlist_embed(user, [api.get("CID_028"), api.get("CID_035")]).to_dict()
    fields = {f["name"]: f["value"] for f in e["fields"]}
    assert "Renegade Raider" in fields["🛒 Nu in de shop (1)"]
    assert "Black Knight (Niet te koop)" in fields["⏳ Nog niet in de shop (1)"]
