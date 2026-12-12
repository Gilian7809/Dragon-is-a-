# Fortnite Discord-bot

Een Discord-bot in Python die je Fortnite-locker als afbeelding laat zien, inclusief de totale V-bucks-waarde.

## Commando's

| Commando | Wat het doet |
|---|---|
| `/locker toevoegen <item>` | Item toevoegen aan je locker (met autocomplete) |
| `/locker importeren <items>` | Meerdere items tegelijk toevoegen, gescheiden door komma's |
| `/locker verwijderen <item>` | Item uit je locker halen |
| `/locker leegmaken` | Hele locker leegmaken (met bevestiging) |
| `/locker toon [gebruiker] [soort] [prive]` | Overzicht met totale waarde, daaronder de locker-afbeeldingen; eventueel alleen één soort, of privé (alleen jij ziet het) |
| `/item <naam>` | Info over een item: zeldzaamheid, prijs, laatst in de shop |
| `/shop` | De huidige item shop als afbeelding |
| `/epic koppelen` / `ontkoppelen [account]` / `status` | Je eigen Epic-account(s) koppelen (via Epic's eigen inlogpagina) |
| `/epic hoofdaccount <account>` | Kiezen welk gekoppeld account de bot standaard gebruikt |
| `/stw vbucks` | Save the World-missies met V-bucks van vandaag |
| `/stw missies [alles]` | Mission alerts met de beste beloningen (V-bucks, legendary, PERK-UP) |
| `/stw profiel` | Je STW-profiel: commander level, research, aantal heroes, daily quests |
| `/stw grondstoffen [alle_accounts] [prive]` | Je STW-grondstoffen (gold, manuals, flux, PERK-UP, materialen…). ⭐ Premium: `alle_accounts:True` toont al je accounts plus het totaal |
| `/stw founders` ⭐ | **Premium:** welk Founder's Pack je hebt en je ongebruikte founders codes |
| `/wishlist toevoegen` / `verwijderen` | Items op je verlanglijstje zetten of eraf halen |
| `/wishlist toon [gebruiker] [prive]` | Een verlanglijstje bekijken: wat staat nu in de shop en voor hoeveel |
| `/wishlist meldingen aan:True/False` | DM als iets van je lijst in de shop komt, aan of uit |
| `/creatorcode aanmelden` / `afmelden` / `status` | Bedankbericht als je V-bucks uitgeeft met de creator code (opt-in) |
| `/creatorcode status [prive]` | Supporterkaart: prijzen, rang, puntensaldo en totaal uitgegeven |
| `/creatorcode inwisselen` | Punten inwisselen voor 1 maand of 1 jaar premium |
| `/creatorcode top` | Top supporters van de creator code |
| `/premiumbeheer punten` | Alleen voor de eigenaar: punten geven of afpakken |
| `/premium status` | Of je premium hebt en tot wanneer |
| `/premiumbeheer geven` / `afnemen` / `lijst` | Alleen voor de eigenaar: premium uitdelen |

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

## Save the World en Epic-login

De STW-commando's gebruiken Epic's eigen (onofficiële) API. Die kan zonder waarschuwing veranderen.

**Eenmalige setup:**

```bash
python -m fortnite_bot.setup_epic
```

Dit script:
1. maakt een `ENCRYPTION_KEY`. Daarmee worden de gekoppelde accounts van gebruikers versleuteld opgeslagen. Raak je hem kwijt, dan moet iedereen opnieuw koppelen.
2. koppelt je **reserve**-Epic-account aan de bot. Dat is nodig voor `/stw vbucks` en `/stw missies`. Gebruik dus niet je hoofdaccount: als Epic de bot niet toestaat, kan dat account geblokkeerd worden.

Zet de regels die het script laat zien in je `.env`. Vul optioneel `STW_CHANNEL_ID` in, dan plaatst de bot elke dag om 00:05 UTC de V-bucks-missies in dat kanaal.

**Hoe gebruikers koppelen:** met `/epic koppelen` krijgen ze een knop naar Epic's inlogpagina. Daar kopiëren ze een eenmalige code (5 minuten geldig) en kiezen ze:

- ⏱️ **Eenmalig** (veiligst): de bot slaat geen inlogsleutel op. De toegang geldt 30 minuten en wordt daarna bij Epic ingetrokken. Opgehaalde lockergegevens blijven wel bewaard. Werkt ook zonder `ENCRYPTION_KEY`.
- 🔗 **Blijvend**: de bot bewaart een versleutelde inlogsleutel. `/epic ontkoppelen` verwijdert die, ook bij Epic.

**Meerdere accounts (premium):** gratis gebruikers hebben één blijvende koppeling; een nieuw account vervangt het oude. Met premium kun je tot 10 accounts blijvend koppelen. Het eerste is je ⭐ hoofdaccount: dat gebruiken `/locker`, `/stw` en de creator code. Wisselen kan met `/epic hoofdaccount`, en `/stw grondstoffen alle_accounts:True` toont alle accounts tegelijk. Bij `/epic ontkoppelen` kies je welk account, of **Alle accounts**.

De bot ziet nooit een wachtwoord. Iedereen kan alleen zijn eigen account koppelen en bekijken.

**Privacy:** bij `/locker toon @iemand` zie je alleen de items en de waarde. Epic-naam, gekochte V-bucks en saldo zie je alleen bij je eigen locker.

**Limieten:** `/locker synchroniseren` werkt 1× per 5 minuten per persoon, `/stw info`/`profiel`/`founders`/`grondstoffen` 1× per minuut, `/locker toon`, `/shop` en `/stw vbucks`/`missies` 1× per 30 seconden.

## Verlanglijstjes

Leden zetten items op hun lijst met `/wishlist toevoegen` (max. 50). Zodra er een nieuwe item shop is, krijgt iedereen van wie iets in de shop staat één DM met het item en de prijs. Accepteert iemand geen DM's, dan komt de melding in `WISHLIST_CHANNEL_ID` (optioneel in `.env`). Met `/wishlist toon @iemand` zien vrienden wat iemand graag wil hebben.

## Creator code (Support-A-Creator)

Vul in `.env` `CREATOR_CODE` (jouw code) en `SAC_CHANNEL_ID` (kanaal voor de bedankberichten) in.

Epic vertelt een creator niet wie zijn code gebruikt. De bot ziet het dus alleen bij leden die:
1. hun account **blijvend** hebben gekoppeld (`/epic koppelen` → Blijvend), en
2. zelf `/creatorcode aanmelden` hebben gebruikt.

Elke 5 minuten kijkt de bot in de aankoopgeschiedenis van die leden. Geven ze V-bucks uit terwijl jouw code is ingesteld, dan plaatst de bot een bedankbericht met wat ze kochten (of cadeau gaven). Oude aankopen van vóór het aanmelden worden niet gemeld. Met `/creatorcode afmelden` stopt dit meteen. `/creatorcode top` toont wie het meest gesteund heeft.

**Punten en rangen:** per 100 V-bucks (`POINTS_PER_VBUCKS`) krijgt een lid 1 🎟️-punt. Punten zijn in te wisselen voor premium: 250 voor 1 maand, 2.500 voor 1 jaar (`REWARD_MONTH_POINTS`, `REWARD_YEAR_POINTS`). Met `SUPPORT_TIERS=1000:rolID,5000:rolID` krijgen leden automatisch een rol zodra ze dat totaal hebben gehaald; een rol wordt alleen afgepakt als iemand na een teruggestuurde aankoop onder het bedrag zakt. De bot heeft daarvoor **Rollen beheren** nodig, en zijn eigen rol moet in de serverinstellingen boven deze rollen staan. Afmelden wist geen punten.

**Teruggestuurde aankopen:** stuurt iemand een aankoop terug (binnen 30 dagen), dan trekt de bot de V-bucks en punten er weer af en plaatst hij een melding. Een aankoop die al teruggestuurd was voordat de bot hem zag, telt nooit mee. Had iemand de punten al ingewisseld, dan wordt het saldo negatief en moet het eerst weer worden aangevuld voordat er iets ingewisseld kan worden; premium die al is gegeven blijft staan (afnemen kan met `/premiumbeheer afnemen`). Dit geldt voor aankopen die vanaf deze versie geteld zijn.

⚠️ Let op: Epic's Support-A-Creator-regels verbieden mogelijk het belonen van mensen voor het gebruiken van je code. Lees de voorwaarden van het programma na: dit kan je code kosten.

Cadeaus en niet-Battle Royale-items (zoals Jam Tracks) heb ik niet tegen het echte Epic kunnen testen: de namen kunnen er minder mooi uitzien.

## Premium

Premium deel je handmatig uit, bijvoorbeeld nadat iemand betaald heeft:

- `/premiumbeheer geven @iemand dagen:30 notitie:"betaald via Tikkie"` geeft 30 dagen premium. Heeft iemand al premium, dan wordt het verlengd. Zonder `dagen` is het voor altijd.
- `/premiumbeheer afnemen @iemand` neemt premium af. `/premiumbeheer lijst` toont iedereen met premium.

Alleen de eigenaar(s) kunnen dit. Dat zijn de ID's in `OWNER_IDS`, of anders de eigenaar van de Discord-app. Eigenaren hebben zelf altijd premium. Met `PREMIUM_INFO` stel je de tekst in die mensen zonder premium te zien krijgen, bijvoorbeeld hoe ze kunnen betalen.

Let op: Epic's fan content-beleid beperkt geld verdienen met Fortnite-content. Een betaalde bot die hun onofficiële API gebruikt, is dus voor eigen risico.

## Twitch !join-wachtrij (custom games)

Kijkers melden zich aan in de **Twitch-chat** (`!join EpicNaam`) of in **Discord** (met een knop). De host kiest willekeurig spelers. De Epic-namen van de gekozen spelers komen alleen in een **privékanaal** in Discord, niet in de openbare chat.

**Commando's in de Twitch-chat**

| Wie | Commando | Wat het doet |
|---|---|---|
| Iedereen | `!join EpicNaam` | Aanmelden (of je Epic-naam aanpassen) |
| Iedereen | `!uit` / `!leave` | Afmelden |
| Iedereen | `!wachtrij` / `!plek` | Of je erin staat en hoeveel mensen er zijn |
| Streamer en mods | `!open` / `!dicht` | Wachtrij open of dicht |
| Streamer en mods | `!kies 10` | 10 willekeurige spelers kiezen; ze krijgen een nieuwe custom key privé |
| Iedereen | `!registreer EpicNaam` | Vast registreren zonder Discord (daarna volstaat `!join`) |
| Iedereen | `!registratie` / `!uitschrijven` | Je registratie bekijken of verwijderen |
| Iedereen | `!koppel 123456` | Twitch koppelen aan Discord (code via `/twitchkoppelen`) |
| Streamer en mods | `!leeg` | Wachtrij leegmaken |
| Streamer en mods | `!nieuwestream` | Iedereen weer op 0 keer gespeeld (gebeurt ook vanzelf na 8 uur zonder keuze) |
| Streamer en mods | `!blokkeer naam` / `!deblokkeer naam` | Iemand (bijv. een streamsniper) blokkeren |

De bot antwoordt niet op elke `!join` (dat zou de chat volspammen), maar zet elke 20 seconden een samenvatting in de chat. Alleen bij een probleem (bijvoorbeeld "volg eerst het kanaal") krijgt iemand direct antwoord.

**In Discord** (alleen voor beheerders, met *Server beheren*):
`/wachtrij paneel` plaatst een paneel met **Meedoen** / **Afmelden** voor Discord-leden. Verder `/wachtrij open`, `sluit`, `kies`, `toon` (met Epic-namen, alleen voor jou), `leeg`, `blokkeer` (Twitch-naam, Discord-ID of Epic-naam), `deblokkeer` en `geblokkeerd`.

**Vast registreren (zoals bij Yunite)**

Discord-leden registreren zich één keer met `/customs registreren`:
- Wie zijn Epic-account aan de bot heeft gekoppeld (`/epic koppelen`, eenmalig is genoeg), krijgt een **bevestigde** Epic-naam ✅. Een verzonnen naam is dan te herkennen. Met `JOIN_VERIFIED_ONLY=true` mogen alleen bevestigde namen meedoen.
- Gaat de wachtrij open (`!open` of `/wachtrij open`), dan staan alle geregistreerde leden er **automatisch** in. Uitzetten kan met `/customs automatisch aan:False`; dan doe je mee met één klik op **Meedoen** in het paneel.
- Wie ook zijn Twitch heeft gekoppeld (`/twitchkoppelen`), kan in de chat gewoon `!join` typen, zonder naam.
- `/customs status` en `/customs uitschrijven` voor leden; `/wachtrij geregistreerd` toont de host wie er geregistreerd is.

**Zonder Discord** registreren kijkers zich in de Twitch-chat met `!registreer EpicNaam`. Daarna:
- Gaat de wachtrij open, dan staan ze er **automatisch** in, maar alleen als ze het afgelopen half uur iets in de chat hebben gezegd. Zo gaan er geen plekken naar mensen die niet kijken. Wie stil meekijkt, typt gewoon `!join` (zonder naam).
- Hun Epic-naam is **niet bevestigd** (dat kan alleen via een Epic-koppeling in Discord). Met `JOIN_VERIFIED_ONLY=true` kunnen ze dus niet meedoen.
- De key krijgen ze als Twitch-fluisterbericht (zie hieronder).

**Eerlijk willekeurig kiezen**

Kiezen gaat willekeurig, niet op volgorde van aanmelden. Maar wie deze stream het **minst** heeft gespeeld, gaat voor: pas als iedereen in de wachtrij een keer aan de beurt is geweest, kan iemand een tweede keer gekozen worden. Daarbinnen is het willekeurig (subs eventueel met meer kans). In het overzicht zie je per speler de hoeveelste keer het is. Een nieuwe stream begint vanzelf na 8 uur zonder keuze, of met `!nieuwestream` / `/wachtrij nieuwestream`.

**De custom key privé bezorgen**

Bij elke keuze (`!kies` in de chat of `/wachtrij kies` in Discord) maakt de bot een **nieuwe willekeurige key** (of je geeft er zelf een op met `/wachtrij kies aantal:16 key:...`). Alleen de gekozen spelers krijgen hem:

- **Discord-leden**: per DM.
- **Twitch-kijkers die hun Twitch aan Discord hebben gekoppeld** (`/twitchkoppelen` in Discord, daarna `!koppel code` in de chat): per DM.
- **Twitch-kijkers zonder Discord**: als Twitch-fluisterbericht (whisper).
- Kwijt? Gekozen spelers halen de key opnieuw op met `/key` in Discord.

In het privékanaal (`JOIN_CHANNEL_ID`) ziet de host de gekozen Epic-namen, de key (verborgen tot je erop klikt) en per speler of de key is aangekomen (✉️) of niet (⚠️). Wie hem niet kreeg, krijgt in de chat de tip om Discord te joinen. Na een nieuwe ronde geldt de oude key niet meer voor `/key`; gebruik in Fortnite dus ook echt elke ronde de nieuwe key.

Over Twitch-whispers: het account waarmee de bot inlogt moet een **geverifieerd telefoonnummer** hebben, en Twitch staat maar een beperkt aantal nieuwe ontvangers per dag toe (ongeveer 40). Bij veel rondes kun je kijkers dus beter vragen hun Twitch aan Discord te koppelen. Had je `setup_twitch` al gedraaid vóór deze versie? Draai het dan opnieuw: whispers hebben een extra toestemming nodig.

**Tegen streamsnipers en griefers**
- Alleen wie het kanaal minstens 7 dagen volgt (`JOIN_MIN_FOLLOW_DAYS`) en een Twitch-account heeft van minstens 30 dagen (`JOIN_MIN_ACCOUNT_DAYS`). Of alleen subs (`JOIN_SUBS_ONLY=true`).
- Blokkeren op Twitch-naam, Discord-ID of Epic-naam. Een Epic-naam kan maar één keer in de wachtrij.
- Wie net gekozen is, slaat een ronde over (`JOIN_COOLDOWN_ROUNDS`), zodat ook anderen een kans krijgen.
- Optioneel meer kans voor subs (`JOIN_SUB_WEIGHT=2`).
- Gebruik dit samen met een custom key of een privé-party: deel de key alleen met de gekozen spelers.

**Instellen (eenmalig)**
1. Ga naar **dev.twitch.tv/console**, log in en klik op **Register Your Application**.
   - Naam: iets als "Custom games wachtrij". *OAuth Redirect URL*: `http://localhost`. *Category*: Chat Bot. **Client Type: Public**.
   - Kopieer de **Client ID** en zet die in `.env` bij `TWITCH_CLIENT_ID`.
2. Zet `TWITCH_CHANNEL` op de kanaalnaam van de streamer en `JOIN_CHANNEL_ID` op een privékanaal in Discord.
3. Draai `python -m fortnite_bot.setup_twitch` en log in op twitch.tv (met het kanaal van de streamer, of een apart bot-account). Je krijgt een code die je op de site invult; de bot ziet nooit een wachtwoord.
4. Gebruik je een apart bot-account? Maak het dan moderator met `/mod botnaam` in de chat. Anders kan de bot niet zien hoelang iemand volgt (de volgcheck gaat dan vanzelf uit).
5. Start de bot. In het logboek zie je "Twitch: verbonden met #kanaal".

Het Twitch-token staat in `data/twitch_token.json` (versleuteld als `ENCRYPTION_KEY` is ingesteld). De bot vraagt alleen: chat lezen, chat sturen, volgers bekijken en fluisterberichten sturen (voor de key).

## Fortnite-maps (fashion show en hide and seek)

In de map `fortnite_maps/` staan twee eigen spelmodi voor UEFN, waarin alleen de host het spel bedient: een fashion show en hide and seek. Ze staan los van de Discord-bot. Zie `fortnite_maps/README.md`.

## Eigen lettertype (optioneel)

Zet `bold.ttf` en/of `regular.ttf` in een map `fonts/` naast deze README. Dan gebruikt de bot dat lettertype in plaats van het standaardlettertype.

## Tests

```bash
pip install pytest pytest-asyncio
python -m pytest
```

De tests gebruiken nepdata en een nep-Epic-server (geen internet nodig) en maken een voorbeeldafbeelding in `tests/output/locker_voorbeeld.png`.

## Nog niet ingebouwd

De locker wordt nog niet automatisch opgehaald via de Epic-login. Dat kan nu wel worden toegevoegd, omdat de koppeling er al is.
