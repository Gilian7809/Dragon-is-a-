# Fortnite-maps met host-bediening

Twee eigen spelmodi voor UEFN (Unreal Editor for Fortnite), waarin **alleen de host** het spel bedient:

| Map | Map in deze repo | Wat de host doet |
|---|---|---|
| Fashion show | `fashion_show/` | Thema kiezen, lopers één voor één op de catwalk zetten, "door" of "af", winnaar kiezen |
| Hide and seek | `hide_and_seek/` | Ronde starten en stoppen; zoekers worden willekeurig gekozen |

In elke map staat een `.verse`-bestand (de spelregels) en een `BOUWEN.md` (stappenplan in UEFN).

## Hoe "alleen de host" werkt

- De **eerste speler** die op het eiland komt, wordt host. Start het eiland dus zelf en nodig daarna pas spelers uit.
- De host wordt naar een **afgesloten hostcabine** geteleporteerd. Daar staan de knoppen.
- Elke knop controleert in de code of jij de host bent. Drukt iemand anders erop (bijvoorbeeld omdat hij toch de cabine in komt), dan gebeurt er niets en krijgt hij "Alleen de host kan dit bedienen".
- Verlaat de host het eiland, dan gaat de bediening **op slot**. Niemand anders wordt host, zodat een griefer het niet kan overnemen. Start dan een nieuwe sessie.

## Tegen griefers (eilandinstellingen)

Zet in UEFN bij **Island Settings** (de namen kunnen per versie iets verschillen):

- **Bouwen** uit (*Allow Building: None*) en **omgeving onverwoestbaar** (*Environment Damage: Off*).
- **Team damage / Friendly fire** uit.
- **Maximaal aantal spelers** op wat je wilt (bijvoorbeeld 16).
- Bij de fashion show: geen wapens (*Start with Pickaxe* uit, geen item spawners).

Op een gepubliceerd eiland of privéversie kunnen gasten nooit iets aan het eiland zelf veranderen. Alleen de eigenaar kan bewerken in UEFN.

## Wie mag joinen

- Speel het eiland via een **privéversie** (*Private Version* in het Creator Portal: alleen mensen die je toevoegt kunnen erop) of publiceer het en deel de eilandcode niet op stream.
- Zet je **party op privé / alleen op uitnodiging** en nodig zelf de spelers uit die je kiest (bijvoorbeeld via een `!join`-wachtrij in de stream-chat).
- Zet in Fortnite de **anonieme modus** aan en gebruik een **streamvertraging** tegen streamsnipers.

Publiceren kan alleen met een account dat in Epic's *Island Creator*-programma zit. Check de voorwaarden in het Creator Portal.

## Let op

De Verse-code is **niet getest**: UEFN draait alleen op Windows en die heb ik hier niet. Krijg je bij *Verse → Build Verse Code* een foutmelding, stuur dan de tekst van de fout, dan pas ik het aan. Dat zijn meestal kleine dingen.
