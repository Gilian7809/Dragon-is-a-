# Hide and seek met host-bediening
# --------------------------------
# Alleen de host (de eerste speler, of wie de hostcode intoetst) kan rondes starten en stoppen.
# Plaats dit apparaat in je UEFN-project en koppel de onderdelen in het Details-paneel.
# Zie BOUWEN.md voor het stappenplan.

using { /Fortnite.com/Devices }
using { /Fortnite.com/Characters }
using { /Fortnite.com/Game }
using { /Verse.org/Simulation }
using { /Verse.org/Random }
using { /UnrealEngine.com/Temporary/Diagnostics }

Bericht<localizes>(Tekst:string):message = "{Tekst}"

# Eén codeknop: geeft zijn cijfer door aan de manager
code_knop := class:
    Manager : hide_and_seek_manager
    Cijfer : string
    OnDruk(A:agent) : void = Manager.CodeInvoer(A, Cijfer)

hide_and_seek_manager := class(creative_device):

    # ---------- Teams en uitrusting ----------
    @editable VerstopperKlasse : class_and_team_selector_device = class_and_team_selector_device{}  # team 1, geen wapen
    @editable ZoekerKlasse : class_and_team_selector_device = class_and_team_selector_device{}      # team 2, met wapen

    # ---------- Plekken (teleporters als bestemming) ----------
    @editable HostRuimte : teleporter_device = teleporter_device{}
    @editable Lobby : teleporter_device = teleporter_device{}
    @editable ZoekerHok : teleporter_device = teleporter_device{}            # afgesloten: zoekers wachten hier
    @editable ZoekerStart : []teleporter_device = array{}                    # waar zoekers losgelaten worden
    @editable VerstopStart : []teleporter_device = array{}                   # waar verstoppers beginnen (verspreid over de map)

    # ---------- Spawnpunten (in de lobby) ----------
    @editable Spawners : []player_spawner_device = array{}

    # ---------- Knoppen in de hostcabine ----------
    @editable KnopStart : button_device = button_device{}
    @editable KnopStop : button_device = button_device{}

    # ---------- Hostcode (nodig bij custom key) ----------
    # Leeg = de eerste speler wordt host (goed bij een privé-party op uitnodiging).
    # Ingevuld, bv. "314231" = alleen wie deze code intoetst op de codeknoppen wordt host.
    # Knop 1 in de lijst = cijfer 1, knop 2 = cijfer 2, enz.
    @editable HostCode : string = ""
    @editable CodeKnoppen : []button_device = array{}
    @editable MaxPogingen : int = 3

    # ---------- Berichten ----------
    @editable Mededeling : hud_message_device = hud_message_device{}
    @editable PriveBericht : hud_message_device = hud_message_device{}

    # ---------- Instellingen ----------
    @editable AantalZoekers : int = 1
    @editable VerstopSeconden : int = 60
    @editable RondeSeconden : int = 300
    @editable GevondenWordtZoeker : logic = true    # gevonden verstoppers zoeken daarna mee
    @editable HostDoetMee : logic = false           # true: de host is altijd zoeker

    # ---------- Toestand ----------
    var Host : ?agent = false
    var Ingevoerd : [agent]string = map{}
    var Pogingen : [agent]int = map{}
    var Bezig : logic = false
    var Losgelaten : logic = false
    var RondeNr : int = 0
    var Verstoppers : []agent = array{}
    var Zoekers : []agent = array{}
    var Geabonneerd : []fort_character = array{}

    OnBegin<override>()<suspends> : void =
        for (Speler : GetPlayspace().GetPlayers()):
            ZetHostAlsLeeg(Speler)
            Abonneer(Speler)
        GetPlayspace().PlayerAddedEvent().Subscribe(OnSpelerErbij)
        for (I -> Knop : CodeKnoppen):
            Knop.InteractedWithEvent.Subscribe(code_knop{Manager := Self, Cijfer := "{I + 1}"}.OnDruk)
        GetPlayspace().PlayerRemovedEvent().Subscribe(OnSpelerWeg)
        for (S : Spawners):
            S.SpawnedEvent.Subscribe(OnGespawnd)
        KnopStart.InteractedWithEvent.Subscribe(OnStart)
        KnopStop.InteractedWithEvent.Subscribe(OnStop)

    # ---------- Host ----------
    IsHost(A:agent)<decides><transacts> : void =
        H := Host?
        H = A

    ZetHostAlsLeeg(A:agent) : void =
        if (HostCode = "", not Host?):
            set Host = option{A}
            spawn { NaarHostRuimte(A) }

    CodeInvoer(A:agent, Cijfer:string) : void =
        if (HostCode = ""):
            return
        if (Host?):
            Prive(A, "Er is al een host.")
            return
        Pogingen_A := if (P := Pogingen[A]) then P else 0
        if (Pogingen_A >= MaxPogingen):
            Prive(A, "Te veel foute pogingen.")
            return
        Oud := if (X := Ingevoerd[A]) then X else ""
        Nieuw := Oud + Cijfer
        if (Nieuw = HostCode):
            if (set Ingevoerd[A] = "") {}
            set Host = option{A}
            HostRuimte.Teleport(A)
            Prive(A, "Code juist: jij bent de host.")
        else if (Nieuw.Length >= HostCode.Length):
            if (set Ingevoerd[A] = "") {}
            if (set Pogingen[A] = Pogingen_A + 1) {}
            Prive(A, "Onjuiste code.")
        else:
            if (set Ingevoerd[A] = Nieuw) {}
            Prive(A, "Cijfer {Nieuw.Length} van {HostCode.Length} ingevoerd.")

    NaarHostRuimte(A:agent)<suspends> : void =
        Sleep(2.0)
        HostRuimte.Teleport(A)
        Prive(A, "Jij bent de host. Start een ronde met de knop in je cabine.")

    NietHost(A:agent) : void =
        Prive(A, "Alleen de host kan dit bedienen.")

    OnSpelerErbij(Speler:player) : void =
        ZetHostAlsLeeg(Speler)

    OnSpelerWeg(Speler:player) : void =
        set Verstoppers = Zonder(Verstoppers, Speler)
        set Zoekers = Zonder(Zoekers, Speler)
        if (H := Host?, H = Speler):
            if (HostCode = ""):
                Iedereen("De host is weg. Start een nieuwe sessie om verder te spelen.")
            else:
                set Host = false  # de host kan terugkomen en opnieuw de code intoetsen
                Iedereen("De host is weg. Even pauze tot de host terug is.")
        if (Bezig?):
            if (Verstoppers.Length = 0):
                EindeRonde(true)
            else if (Zoekers.Length = 0):
                StopRonde("Er zijn geen zoekers meer. De ronde is gestopt.")

    # ---------- Hulpjes ----------
    Iedereen(Tekst:string) : void =
        Mededeling.SetText(Bericht(Tekst))
        Mededeling.Show()

    Prive(A:agent, Tekst:string) : void =
        PriveBericht.SetText(Bericht(Tekst))
        PriveBericht.Show(A)

    Zonder(Lijst:[]agent, A:agent) : []agent =
        for (X : Lijst, X <> A):
            X

    Bevat(Lijst:[]agent, A:agent)<decides><transacts> : void =
        Gevonden := for (X : Lijst, X = A) { X }
        Gevonden.Length > 0

    WillekeurigePlek(Plekken:[]teleporter_device, A:agent) : void =
        if (Plekken.Length > 0, T := Plekken[GetRandomInt(0, Plekken.Length - 1)]):
            T.Teleport(A)

    # Bijhouden wanneer iemand wordt uitgeschakeld (= gevonden)
    Abonneer(A:agent) : void =
        if (FC := A.GetFortCharacter[], not BevatKarakter[FC]):
            set Geabonneerd += array{FC}
            FC.EliminatedEvent().Subscribe(OnUitgeschakeld)

    BevatKarakter(FC:fort_character)<decides><transacts> : void =
        Gevonden := for (X : Geabonneerd, X = FC) { X }
        Gevonden.Length > 0

    # ---------- Spawnen en uitschakelen ----------
    OnGespawnd(A:agent) : void =
        Abonneer(A)
        if (Bezig?, Bevat[Zoekers, A]):
            # (Gevonden) zoeker: uitrusting geven en terug de map in
            ZoekerKlasse.ChangeTeamAndClass(A)
            if (Losgelaten?):
                WillekeurigePlek(ZoekerStart, A)
            else:
                ZoekerHok.Teleport(A)
        else if (Bezig?, Bevat[Verstoppers, A]):
            VerstopperKlasse.ChangeTeamAndClass(A)
            WillekeurigePlek(VerstopStart, A)
        else if (IsHost[A], not HostDoetMee?):
            HostRuimte.Teleport(A)
        else if (Bezig?):
            Prive(A, "Er is een ronde bezig. Je doet mee in de volgende ronde.")

    OnUitgeschakeld(Resultaat:elimination_result) : void =
        if (Bezig?, A := Resultaat.EliminatedCharacter.GetAgent[], Bevat[Verstoppers, A]):
            set Verstoppers = Zonder(Verstoppers, A)
            if (GevondenWordtZoeker?):
                set Zoekers += array{A}
                Prive(A, "Je bent gevonden! Nu ben jij ook zoeker.")
            else:
                Prive(A, "Je bent gevonden! Kijk mee vanuit de lobby.")
            Iedereen("Verstopper gevonden! Nog {Verstoppers.Length} over.")
            if (Verstoppers.Length = 0):
                EindeRonde(true)

    # ---------- Ronde ----------
    OnStart(A:agent) : void =
        if (not IsHost[A]):
            NietHost(A)
        else if (Bezig?):
            Prive(A, "Er is al een ronde bezig.")
        else:
            Spelers : []agent = for (S : GetPlayspace().GetPlayers(), (HostDoetMee? or not IsHost[S])) { S }
            if (Spelers.Length < 2):
                Prive(A, "Er zijn minstens 2 spelers nodig.")
            else:
                var NieuweZoekers : []agent = array{}
                if (HostDoetMee?, H := Host?):
                    set NieuweZoekers = array{H}
                for (S : Shuffle(Spelers)):
                    if (NieuweZoekers.Length < AantalZoekers, not Bevat[NieuweZoekers, S]):
                        set NieuweZoekers += array{S}
                NieuweVerstoppers : []agent = for (S : Spelers, not Bevat[NieuweZoekers, S]) { S }
                if (NieuweVerstoppers.Length = 0):
                    Prive(A, "Er blijven geen verstoppers over. Zet 'AantalZoekers' lager.")
                else:
                    set Zoekers = NieuweZoekers
                    set Verstoppers = NieuweVerstoppers
                    set Bezig = true
                    set Losgelaten = false
                    set RondeNr += 1
                    spawn { RondeVerloop(RondeNr) }

    OnStop(A:agent) : void =
        if (not IsHost[A]):
            NietHost(A)
        else if (Bezig?):
            StopRonde("De host heeft de ronde gestopt.")

    NogBezig(R:int)<decides><transacts> : void =
        Bezig?
        R = RondeNr

    RondeVerloop(R:int)<suspends> : void =
        for (Z : Zoekers):
            ZoekerKlasse.ChangeTeamAndClass(Z)
            ZoekerHok.Teleport(Z)
            Prive(Z, "Jij bent zoeker! Over {VerstopSeconden} seconden word je losgelaten.")
        for (I -> V : Verstoppers):
            VerstopperKlasse.ChangeTeamAndClass(V)
            if (T := VerstopStart[Mod[I, VerstopStart.Length]]):
                T.Teleport(V)
        Iedereen("Verstoppen! {Zoekers.Length} zoeker(s) komen over {VerstopSeconden} seconden.")

        if (VerstopSeconden > 10):
            Sleep((VerstopSeconden - 10) * 1.0)
            if (NogBezig[R]):
                Iedereen("Nog 10 seconden om je te verstoppen!")
            Sleep(10.0)
        else:
            Sleep(VerstopSeconden * 1.0)
        if (not NogBezig[R]):
            return

        set Losgelaten = true
        for (Z : Zoekers):
            WillekeurigePlek(ZoekerStart, Z)
        Iedereen("De zoekers zijn los! Nog {Verstoppers.Length} verstoppers.")

        var Over : int = RondeSeconden
        loop:
            if (not NogBezig[R]):
                break
            if (Over <= 0):
                EindeRonde(false)
                break
            if (Over = 120 or Over = 60 or Over = 30 or Over = 10):
                Iedereen("Nog {Over} seconden! Nog {Verstoppers.Length} verstoppers.")
            Sleep(1.0)
            set Over -= 1

    EindeRonde(ZoekersWinnen:logic) : void =
        if (Bezig?):
            if (ZoekersWinnen?):
                AfsluitenRonde("Alle verstoppers zijn gevonden: de zoekers winnen!")
            else:
                AfsluitenRonde("Tijd is om! De verstoppers winnen ({Verstoppers.Length} niet gevonden).")

    StopRonde(Tekst:string) : void =
        if (Bezig?):
            AfsluitenRonde(Tekst)

    AfsluitenRonde(Tekst:string) : void =
        set Bezig = false
        set Losgelaten = false
        set Zoekers = array{}
        set Verstoppers = array{}
        for (Speler : GetPlayspace().GetPlayers()):
            VerstopperKlasse.ChangeTeamAndClass(Speler)  # iedereen weer zonder wapen
            if (IsHost[Speler], not HostDoetMee?):
                HostRuimte.Teleport(Speler)
            else:
                Lobby.Teleport(Speler)
        Iedereen(Tekst)
