"""Eenmalige setup: de Twitch-chatbot laten inloggen.

Gebruik:  python -m fortnite_bot.setup_twitch

Je logt in op Twitch' eigen website; de bot krijgt nooit je wachtwoord. Hij vraagt alleen:
chat lezen, chat sturen, volgers bekijken (voor de "minstens X dagen volgen"-regel) en
fluisterberichten sturen (om de custom key privé te bezorgen).
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import aiohttp
from dotenv import load_dotenv

from .epic import Vault
from .twitch import TokenStore, TwitchAuth, TwitchError


async def login(client_id: str, store: TokenStore) -> None:
    async with aiohttp.ClientSession() as session:
        auth = TwitchAuth(session, client_id, store)
        try:
            start = await auth.start_device_login()
        except TwitchError as e:
            print(f"Mislukt: {e}. Klopt TWITCH_CLIENT_ID, en staat de app op 'Public'?")
            return
        print("\n1. Log in op twitch.tv met het account dat in de chat moet praten")
        print("   (het kanaal van de streamer zelf, of een apart bot-account).")
        print(f"2. Open: {start['verification_uri']}")
        print(f"3. Vul deze code in als daarom gevraagd wordt: {start['user_code']}")
        print("\nWachten tot je op 'Toestaan' hebt geklikt...")
        try:
            token = await auth.finish_device_login(start["device_code"], int(start.get("interval", 5)),
                                                   int(start.get("expires_in", 1800)))
        except TwitchError as e:
            print(f"Mislukt: {e}")
            return
    print(f"\n✅ Ingelogd als {token.login}. Het token staat in {store.path}.")
    print("Is dit niet het kanaal van de streamer? Maak dit account dan moderator in de chat:")
    print(f"   /mod {token.login}")
    print("Anders kan de bot niet zien hoelang iemand volgt.")
    print("\nVoor whispers (key naar Twitch-kijkers zonder Discord) moet dit account een")
    print("geverifieerd telefoonnummer hebben: twitch.tv → Instellingen → Beveiliging en privacy.")


def main() -> None:
    load_dotenv()
    client_id = (os.getenv("TWITCH_CLIENT_ID") or "").strip()
    if not client_id:
        print("TWITCH_CLIENT_ID ontbreekt in .env. Zie README: 'Twitch !join-wachtrij'.")
        return
    key = os.getenv("ENCRYPTION_KEY")
    store = TokenStore(Path(os.getenv("DATA_DIR") or "data") / "twitch_token.json", Vault(key) if key else None)
    if not key:
        print("Let op: ENCRYPTION_KEY ontbreekt, het token wordt onversleuteld opgeslagen in de map data/.")
    asyncio.run(login(client_id, store))


if __name__ == "__main__":
    main()
