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

### Met een custom key: gebruik de hostcode

Met een custom matchmaking key laadt iedereen tegelijk in. Dan is "de eerste speler" toeval, en kan een kijker host worden. Gebruik daarom de **hostcode**:

1. Vul bij het manager-apparaat **HostCode** in, bijvoorbeeld `314231` (alleen cijfers 1 t/m het aantal codeknoppen). Kies een code van minstens 6 cijfers.
2. Zet een paar **Button**-devices neer en voeg ze toe aan **CodeKnoppen**. De eerste knop in de lijst is cijfer 1, de tweede cijfer 2, enz. (4 knoppen is genoeg).
3. Maak de knoppen moeilijk te bespieden: zet *Visible During Game* uit (als de knop dan nog werkt) en/of verstop ze op verschillende plekken in de lobby. Alleen jij weet waar ze zitten en in welke volgorde je drukt.
4. In het spel toets je de code in door de knoppen in de juiste volgorde te gebruiken. Je wordt host en gaat naar de hostcabine.

Beveiliging: na **3 foute pogingen** (instelbaar met *MaxPogingen*) kan die speler het die sessie niet meer proberen. Gaat de host weg, dan kan hij terugkomen en opnieuw de code intoetsen. Laat het intoetsen niet op stream zien (wissel even van scène of gebruik je streamvertraging).

Laat **HostCode leeg** als je een privé-party op uitnodiging gebruikt: dan wordt gewoon de eerste speler host.

## Tegen griefers (eilandinstellingen)

Zet in UEFN bij **Island Settings** (de namen kunnen per versie iets verschillen):

- **Bouwen** uit (*Allow Building: None*) en **omgeving onverwoestbaar** (*Environment Damage: Off*).
- **Team damage / Friendly fire** uit.
- **Maximaal aantal spelers** op wat je wilt (bijvoorbeeld 16).
- Bij de fashion show: geen wapens (*Start with Pickaxe* uit, geen item spawners).

Op een gepubliceerd eiland of privéversie kunnen gasten nooit iets aan het eiland zelf veranderen. Alleen de eigenaar kan bewerken in UEFN.

## Wie mag joinen

**Custom key:** voor zover ik weet kunnen creators met toegang tot custom matchmaking die ook gebruiken voor eilanden: iedereen kiest dezelfde eilandcode en vult dezelfde key in, en komt dan in dezelfde sessie. Ik weet niet zeker wat de huidige regels en het maximum aantal spelers zijn; check dat bij Epic. Belangrijk: wie de key kent, kan joinen. Deel hem dus **niet op stream**, maar alleen privé met de spelers die je kiest. Gebruik dan altijd de hostcode (zie hierboven).

**Zonder key:**

- Speel het eiland via een **privéversie** (*Private Version* in het Creator Portal: alleen mensen die je toevoegt kunnen erop) of publiceer het en deel de eilandcode niet op stream.
- Zet je **party op privé / alleen op uitnodiging** en nodig zelf de spelers uit die je kiest (bijvoorbeeld via een `!join`-wachtrij in de stream-chat).
- Zet in Fortnite de **anonieme modus** aan en gebruik een **streamvertraging** tegen streamsnipers.

Publiceren kan alleen met een account dat in Epic's *Island Creator*-programma zit. Check de voorwaarden in het Creator Portal.

## Let op

De Verse-code is **niet getest**: UEFN draait alleen op Windows en die heb ik hier niet. Krijg je bij *Verse → Build Verse Code* een foutmelding, stuur dan de tekst van de fout, dan pas ik het aan. Dat zijn meestal kleine dingen.
