"""Eenmalige setup: versleutelingssleutel maken en het reserve-Epic-account van de bot koppelen.

Gebruik:  python -m fortnite_bot.setup_epic
"""
from __future__ import annotations

import asyncio
import os

import aiohttp
from dotenv import load_dotenv

from .epic import EpicClient, EpicError, Vault, extract_code, login_url


async def link_bot_account() -> None:
    print("\n== Reserve-Epic-account koppelen (voor /stw vbucks en /stw missies) ==")
    print("1. Log in op https://www.epicgames.com met je RESERVE-account (niet je hoofdaccount).")
    print(f"2. Open deze link in dezelfde browser:\n   {login_url()}")
    print("3. Kopieer de code achter \"authorizationCode\" (32 tekens).")
    text = input("\nPlak de code hier: ")
    code = extract_code(text)
    if not code:
        print("Dat is geen geldige code (verwacht: 32 tekens 0-9 en a-f).")
        return
    async with aiohttp.ClientSession() as session:
        try:
            auth = await EpicClient(session).create_device_auth(code)
        except EpicError as e:
            hint = (" Codes werken maar 5 minuten en één keer; probeer een nieuwe."
                    if e.code and "authorization_code" in e.code else "")
            print(f"Mislukt: {e} ({e.code}).{hint}")
            return
    print(f"\nGekoppeld aan {auth.display_name or auth.account_id}. Zet dit in je .env:\n")
    print(f"EPIC_BOT_ACCOUNT_ID={auth.account_id}")
    print(f"EPIC_BOT_DEVICE_ID={auth.device_id}")
    print(f"EPIC_BOT_SECRET={auth.secret}")
    print("\nHoud deze gegevens geheim: wie ze heeft, kan inloggen op dat account.")


def main() -> None:
    load_dotenv()
    if os.getenv("ENCRYPTION_KEY"):
        print("ENCRYPTION_KEY staat al in .env, die laat ik ongemoeid.")
    else:
        print("== Versleutelingssleutel (voor gekoppelde accounts van gebruikers) ==")
        print("Zet deze regel in je .env en bewaar hem goed (kwijt = iedereen moet opnieuw koppelen):\n")
        print(f"ENCRYPTION_KEY={Vault.new_key()}")
    if input("\nReserve-Epic-account nu koppelen? [j/n] ").strip().lower().startswith("j"):
        asyncio.run(link_bot_account())


if __name__ == "__main__":
    main()
