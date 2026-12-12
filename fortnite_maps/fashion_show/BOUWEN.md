# Fashion show bouwen in UEFN

## 1. Project en script

1. Open **UEFN** en maak een nieuw project (bijvoorbeeld *Blank* of een template met een eiland).
2. Ga naar **Verse → Verse Explorer**. Klik met rechts op je project → **Add new Verse file** → *Verse Device*. Noem het `fashion_show_manager`.
3. Vervang de inhoud door die van `fashion_show_manager.verse` en sla op.
4. **Verse → Build Verse Code**. Geen fouten? Dan staat `fashion_show_manager` in de *Content Browser* onder je project (*CreativeDevices*).
5. Sleep het apparaat ergens in je level (het is onzichtbaar tijdens het spel).

## 2. Bouw de plekken

Bouw met props of prefabs (alles eigen ontwerp):

| Plek | Wat het is | Tip |
|---|---|---|
| **Hostcabine** | Afgesloten ruimte met uitzicht op de catwalk | Geen deur of ingang: alleen de host komt erin via de teleporter |
| **Backstage** | Wachtruimte voor deelnemers | Afgesloten, zodat niemand zelf de catwalk op loopt |
| **Catwalk** | Podium waar één loper tegelijk loopt | Eventueel een *Barrier*-device aan het eind |
| **"Door"-ruimte** | Waar spelers staan die deze ronde door zijn | |
| **Tribune** | Voor afgevallen spelers en kijkers | Mag open zijn |
| **Winnaarspodium** | Voor de winnaar | |

Zet op elke plek een **Teleporter**-device. Die gebruikt de code als bestemming:
- Zet bij elke teleporter *Visible During Game* uit, en geef geen *Target Group*, zodat spelers er niet per ongeluk mee teleporteren door erop te stappen.

## 3. Knoppen en berichten

Zet in de **hostcabine** 7 **Button**-devices en geef ze een duidelijke tekst (*Interaction Text*):

1. Nieuwe show
2. Volgende ronde
3. Volgende loper
4. Door
5. Af
6. Winnaar
7. Nieuw thema

Zet ergens 2 **HUD Message**-devices neer:
- `Mededeling`: voor iedereen. Zet *Display Time* op bijvoorbeeld 6 seconden.
- `PriveBericht`: voor één speler. Zelfde instellingen.

## 4. Koppelen

Klik op het `fashion_show_manager`-apparaat in je level. In het **Details**-paneel zie je alle velden. Kies bij elk veld het juiste device:

- *HostRuimte, Wachtruimte, Catwalk, DoorRuimte, Tribune, Podium* → de teleporters.
- *KnopNieuweShow … KnopNieuwThema* → de knoppen.
- *Mededeling, PriveBericht* → de HUD-berichten.
- *OmkleedSeconden*: hoeveel tijd spelers krijgen om hun outfit te wisselen.
- *Themas*: hier kun je de thema's aanpassen of uitbreiden.
- *HostCode, CodeKnoppen, MaxPogingen*: alleen nodig bij een custom key. Zie "Met een custom key" in `../README.md`.

## 5. Eilandinstellingen

Zie de lijst in `../README.md` (bouwen uit, geen wapens, geen omgevingsschade). Zet ook een **Player Spawner** op de tribune, zodat iedereen daar begint.

## 6. Zo speel je het

1. Host start het eiland en wordt naar de cabine geteleporteerd (met een hostcode: na het intoetsen van de code).
2. Spelers joinen (via uitnodiging) en komen op de tribune.
3. **Nieuwe show**: iedereen behalve de host gaat backstage.
4. **Volgende ronde**: er komt een willekeurig thema in beeld en het omkleden begint (spelers passen hun outfit aan via het menu, als het eiland dat toestaat).
5. **Volgende loper**: de volgende speler gaat de catwalk op.
6. **Door** of **Af**: door = naar de "door"-ruimte, af = naar de tribune.
7. Herhaal rondes tot er één over is, zet die op de catwalk en druk op **Winnaar**.

Of spelers tijdens het spel hun outfit kunnen wisselen, hangt af van de instellingen van Fortnite en je eiland. Gaat dat niet, laat spelers dan opnieuw joinen met een andere outfit, of gebruik een lang thema per show.

## 7. Testen

Klik op **Launch Session** om het in Fortnite te testen. Met 2 accounts (of een vriend) kun je controleren dat alleen de host de knoppen kan gebruiken.
