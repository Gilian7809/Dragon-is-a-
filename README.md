# Fortnite Discord-bot

Een Discord-bot in Python die je Fortnite-locker als afbeelding laat zien, inclusief de totale V-bucks-waarde.

## Commando's

| Commando | Wat het doet |
|---|---|
| `/locker toevoegen <item>` | Item toevoegen aan je locker (met autocomplete) |
| `/locker importeren <items>` | Meerdere items tegelijk toevoegen, gescheiden door komma's |
| `/locker verwijderen <item>` | Item uit je locker halen |
| `/locker leegmaken` | Hele locker leegmaken (met bevestiging) |
| `/locker toon [gebruiker] [soort]` | Locker-afbeelding met totale waarde; eventueel alleen outfits, emotes, enz. |
| `/item <naam>` | Info over een item: zeldzaamheid, prijs, laatst in de shop |
| `/shop` | De huidige item shop als afbeelding |

## Hoe de V-bucks-waarde werkt

De data komt van [fortnite-api.com](https://fortnite-api.com) (gratis, geen key nodig).

1. **Echte prijs:** de bot kijkt elke 30 minuten naar de item shop en slaat de prijs op van elk item dat hij ziet. Hoe langer de bot draait, hoe meer echte prijzen hij kent.
2. **Schatting (`~`):** items die ooit in de shop stonden maar die de bot nog niet gezien heeft, krijgen de standaardprijs voor hun type en zeldzaamheid (bv. legendary outfit = 2000). Die tabel staat in `fortnite_bot/prices.py`.
3. **Niet te koop:** Battle Pass-, Crew- en promo-items tellen niet mee.

Backblings die bij een outfit horen, worden getoond als "Inbegrepen".

## Installeren

1. **Bot aanmaken:** ga naar <https://discord.com/developers/applications>, klik op *New Application*, ga naar *Bot* en klik op *Reset Token*. Kopieer de token.
2. **Bot uitnodigen:** ga naar *OAuth2 → URL Generator*, vink `bot` en `applications.commands` aan, en bij de permissies *Send Messages* en *Attach Files*. Open de link en kies je server.
3. **Installeren en starten** (Python 3.10 of nieuwer):

   ```bash
   python -m venv .venv
   source .venv/bin/activate        # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   cp .env.example .env             # Windows: copy .env.example .env
   # vul DISCORD_TOKEN in .env in
   python -m fortnite_bot
   ```

Tip: vul `DEV_GUILD_ID` in met het ID van je server (rechtsklik op de server → *Server-ID kopiëren*, met ontwikkelaarsmodus aan). Dan verschijnen de commando's direct; anders kan het tot een uur duren.

Bij de eerste start downloadt de bot de lijst met alle cosmetics (~enkele MB). Die wordt 6 uur bewaard in `data/cache/`.

## Eigen lettertype (optioneel)

Zet `bold.ttf` en/of `regular.ttf` in een map `fonts/` naast deze README. Dan gebruikt de bot dat lettertype in plaats van het standaardlettertype.

## Tests

```bash
pip install pytest
python -m pytest
```

De tests gebruiken nepdata (geen internet nodig) en maken een voorbeeldafbeelding in `tests/output/locker_voorbeeld.png`.

## Nog niet ingebouwd

De echte locker automatisch ophalen via een Epic-login zit er niet in. Epic heeft daar geen officiële API voor. Dat kan later toegevoegd worden.
