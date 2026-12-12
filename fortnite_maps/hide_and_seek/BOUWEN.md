# Hide and seek bouwen in UEFN

## 1. Project en script

1. Open **UEFN** en maak een nieuw project. Kies een eiland met genoeg verstopplekken (of bouw je eigen map).
2. **Verse → Verse Explorer** → rechtsklik op je project → **Add new Verse file** → *Verse Device*. Noem het `hide_and_seek_manager`.
3. Vervang de inhoud door die van `hide_and_seek_manager.verse` en sla op.
4. **Verse → Build Verse Code**, en sleep `hide_and_seek_manager` uit de *Content Browser* in je level.

## 2. Teams en uitrusting

Gebruik 2 teams: **team 1 = verstoppers**, **team 2 = zoekers**.

1. Zet 2 **Class Designer**-devices neer:
   - *Verstopper*: klasse 1, **geen wapens**.
   - *Zoeker*: klasse 2, met een wapen naar keuze in de startuitrusting.
2. Zet 2 **Class and Team Selector**-devices neer:
   - `VerstopperKlasse`: team 1, klasse 1.
   - `ZoekerKlasse`: team 2, klasse 2.
   - Zet ze onzichtbaar en buiten bereik: de code gebruikt ze, spelers hoeven er niet op te stappen.

**Belangrijk:** verstoppers mogen geen schade kunnen doen. Zet de pickaxe uit in de eilandinstellingen (*Start with Pickaxe* / *Harvesting Tool* uit) en geef zoekers een wapen via hun klasse. Heeft de Class Designer een optie voor schade, zet die dan voor verstoppers uit.

## 3. Bouw de plekken

| Plek | Wat het is | Tip |
|---|---|---|
| **Hostcabine** | Afgesloten ruimte met de knoppen | Geen ingang: alleen de host komt erin via de teleporter |
| **Lobby** | Waar iedereen tussen rondes staat | Zet hier de **Player Spawners** neer |
| **Zoekershok** | Afgesloten hok waar zoekers wachten tijdens het verstoppen | Echt dicht, zonder ramen |
| **Verstopstart** | Een paar plekken verspreid over de map | Spelers worden hier verdeeld |
| **Zoekerstart** | Een of meer plekken waar zoekers worden losgelaten | |

Zet op elke plek een **Teleporter**-device (bestemming), met *Visible During Game* uit en zonder *Target Group*.

## 4. Knoppen en berichten

- In de hostcabine: 2 **Button**-devices: *Start ronde* en *Stop ronde*.
- Ergens: 2 **HUD Message**-devices: `Mededeling` (voor iedereen) en `PriveBericht` (voor één speler).

## 5. Koppelen

Klik op `hide_and_seek_manager` en vul in het **Details**-paneel in:

- *VerstopperKlasse, ZoekerKlasse* → de 2 Class and Team Selectors.
- *HostRuimte, Lobby, ZoekerHok* → de teleporters.
- *ZoekerStart, VerstopStart* → klik op **+** en voeg alle betreffende teleporters toe.
- *Spawners* → alle Player Spawners in de lobby.
- *KnopStart, KnopStop, Mededeling, PriveBericht*.
- *AantalZoekers*: hoeveel zoekers per ronde (bijvoorbeeld 1 per 8 spelers).
- *VerstopSeconden* en *RondeSeconden*: tijd om te verstoppen en hoe lang een ronde duurt.
- *GevondenWordtZoeker*: aan = gevonden verstoppers zoeken mee; uit = ze kijken mee vanuit de lobby.
- *HostDoetMee*: aan = de host is altijd een van de zoekers.
- *HostCode, CodeKnoppen, MaxPogingen*: alleen nodig bij een custom key. Zie "Met een custom key" in `../README.md`.

## 6. Eilandinstellingen

- **Aantal teams**: 2. **Team damage** uit.
- **Respawn** aan, en spawnen bij de **Player Spawners** in de lobby (dan komt een gevonden speler daar terug, en de code stuurt hem door).
- **Bouwen** uit, **omgevingsschade** uit.
- **Join in progress**: spawnen (late spelers wachten in de lobby op de volgende ronde).

## 7. Zo speel je het

1. Host start het eiland en wordt naar de cabine geteleporteerd (met een hostcode: na het intoetsen van de code).
2. Spelers joinen en komen in de lobby.
3. **Start ronde**: de bot kiest willekeurig de zoekers. Verstoppers worden over de map verdeeld, zoekers gaan het hok in.
4. Na de verstoptijd worden de zoekers losgelaten. Een uitgeschakelde verstopper is "gevonden".
5. Alle verstoppers gevonden = zoekers winnen. Tijd om = verstoppers winnen.
6. Iedereen gaat terug naar de lobby. Druk weer op **Start ronde** voor de volgende.

## 8. Testen

**Launch Session** en test met minstens 2 spelers. Controleer vooral dat verstoppers geen schade doen en dat het zoekershok echt dicht is.
