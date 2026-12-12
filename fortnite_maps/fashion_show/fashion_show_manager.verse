# Fashion show met host-bediening
# --------------------------------
# Alleen de host (de eerste speler in de sessie) kan de show bedienen.
# Plaats dit apparaat in je UEFN-project en koppel de onderdelen in het Details-paneel.
# Zie BOUWEN.md voor het stappenplan.

using { /Fortnite.com/Devices }
using { /Verse.org/Simulation }
using { /Verse.org/Random }
using { /UnrealEngine.com/Temporary/Diagnostics }

Bericht<localizes>(Tekst:string):message = "{Tekst}"

fashion_show_manager := class(creative_device):

    # ---------- Plekken (teleporters als bestemming) ----------
    @editable HostRuimte : teleporter_device = teleporter_device{}         # afgesloten hostcabine met de knoppen
    @editable Wachtruimte : teleporter_device = teleporter_device{}        # backstage: deelnemers wachten hier
    @editable Catwalk : teleporter_device = teleporter_device{}            # begin van de catwalk
    @editable DoorRuimte : teleporter_device = teleporter_device{}         # wie deze ronde door is
    @editable Tribune : teleporter_device = teleporter_device{}            # afgevallen spelers kijken hier mee
    @editable Podium : teleporter_device = teleporter_device{}             # winnaar

    # ---------- Knoppen in de hostcabine ----------
    @editable KnopNieuweShow : button_device = button_device{}
    @editable KnopVolgendeRonde : button_device = button_device{}
    @editable KnopVolgendeLoper : button_device = button_device{}
    @editable KnopDoor : button_device = button_device{}
    @editable KnopAf : button_device = button_device{}
    @editable KnopWinnaar : button_device = button_device{}
    @editable KnopNieuwThema : button_device = button_device{}

    # ---------- Berichten ----------
    @editable Mededeling : hud_message_device = hud_message_device{}       # voor iedereen
    @editable PriveBericht : hud_message_device = hud_message_device{}     # voor één speler

    # ---------- Instellingen ----------
    @editable OmkleedSeconden : int = 60
    @editable Themas : []string = array{
        "Helemaal zwart", "Helemaal wit", "Superhelden", "Zomer en strand",
        "Griezelig", "Ridders en kastelen", "Ruimte", "Sport", "Roze",
        "Robots", "Dieren", "Winter", "Neon", "Piraten", "Een kleur naar keuze: groen",
    }

    # ---------- Toestand ----------
    var Host : ?agent = false
    var InDeShow : []agent = array{}
    var Wachtrij : []agent = array{}
    var OpCatwalk : ?agent = false
    var Ronde : int = 0
    var Thema : string = ""

    OnBegin<override>()<suspends> : void =
        for (Speler : GetPlayspace().GetPlayers()):
            ZetHostAlsLeeg(Speler)
        GetPlayspace().PlayerAddedEvent().Subscribe(OnSpelerErbij)
        GetPlayspace().PlayerRemovedEvent().Subscribe(OnSpelerWeg)
        KnopNieuweShow.InteractedWithEvent.Subscribe(OnNieuweShow)
        KnopVolgendeRonde.InteractedWithEvent.Subscribe(OnVolgendeRonde)
        KnopVolgendeLoper.InteractedWithEvent.Subscribe(OnVolgendeLoper)
        KnopDoor.InteractedWithEvent.Subscribe(OnDoor)
        KnopAf.InteractedWithEvent.Subscribe(OnAf)
        KnopWinnaar.InteractedWithEvent.Subscribe(OnWinnaar)
        KnopNieuwThema.InteractedWithEvent.Subscribe(OnNieuwThema)

    # ---------- Host ----------
    IsHost(A:agent)<decides><transacts> : void =
        H := Host?
        H = A

    ZetHostAlsLeeg(A:agent) : void =
        if (not Host?):
            set Host = option{A}
            spawn { NaarHostRuimte(A) }

    NaarHostRuimte(A:agent)<suspends> : void =
        Sleep(2.0)  # even wachten tot de speler gespawnd is
        HostRuimte.Teleport(A)
        Prive(A, "Jij bent de host. Gebruik de knoppen in je cabine om de show te bedienen.")

    NietHost(A:agent) : void =
        Prive(A, "Alleen de host kan dit bedienen.")

    OnSpelerErbij(Speler:player) : void =
        ZetHostAlsLeeg(Speler)

    OnSpelerWeg(Speler:player) : void =
        set InDeShow = Zonder(InDeShow, Speler)
        set Wachtrij = Zonder(Wachtrij, Speler)
        if (L := OpCatwalk?, L = Speler):
            set OpCatwalk = false
        # Host weg? Dan gaat de bediening op slot (niemand anders wordt host).
        # Start een nieuwe sessie om weer te kunnen hosten.
        if (H := Host?, H = Speler):
            Iedereen("De host is weg. De show is gepauzeerd.")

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

    NogHier(A:agent)<decides><transacts> : void =
        Speler := player[A]
        Speler.IsActive[]

    Deelnemers() : []agent =
        for (Speler : GetPlayspace().GetPlayers(), not IsHost[Speler]):
            Speler

    KiesThema() : void =
        if (Themas.Length > 0, T := Themas[GetRandomInt(0, Themas.Length - 1)]):
            set Thema = T

    # ---------- Knoppen ----------
    OnNieuweShow(A:agent) : void =
        if (IsHost[A]):
            set InDeShow = Deelnemers()
            set Wachtrij = array{}
            set OpCatwalk = false
            set Ronde = 0
            for (Speler : InDeShow):
                Wachtruimte.Teleport(Speler)
            Iedereen("Nieuwe fashion show met {InDeShow.Length} deelnemers! Wacht backstage op het eerste thema.")
        else:
            NietHost(A)

    OnVolgendeRonde(A:agent) : void =
        if (IsHost[A]):
            set InDeShow = for (Speler : InDeShow, NogHier[Speler]) { Speler }
            if (InDeShow.Length = 0):
                Prive(A, "Er doet niemand mee. Druk eerst op 'Nieuwe show'.")
            else:
                set Ronde += 1
                KiesThema()
                set Wachtrij = Shuffle(InDeShow)
                set OpCatwalk = false
                for (Speler : InDeShow):
                    Wachtruimte.Teleport(Speler)
                Iedereen("Ronde {Ronde}: thema '{Thema}'! Je hebt {OmkleedSeconden} seconden om je outfit aan te passen.")
                spawn { Aftellen(Ronde) }
        else:
            NietHost(A)

    Aftellen(DezeRonde:int)<suspends> : void =
        if (OmkleedSeconden > 10):
            Sleep((OmkleedSeconden - 10) * 1.0)
            if (DezeRonde = Ronde):
                Iedereen("Nog 10 seconden om je om te kleden!")
            Sleep(10.0)
        else:
            Sleep(OmkleedSeconden * 1.0)
        if (DezeRonde = Ronde):
            Iedereen("Tijd is om! Thema: '{Thema}'. De host roept de lopers één voor één op.")

    OnVolgendeLoper(A:agent) : void =
        if (IsHost[A]):
            # Vorige loper die nog op de catwalk staat: door
            if (Vorige := OpCatwalk?):
                DoorRuimte.Teleport(Vorige)
            set OpCatwalk = false
            var Volgende : ?agent = false
            loop:
                if (Eerste := Wachtrij[0]):
                    set Wachtrij = for (I -> X : Wachtrij, I > 0) { X }
                    if (NogHier[Eerste]):
                        set Volgende = option{Eerste}
                        break
                else:
                    break
            if (Loper := Volgende?):
                set OpCatwalk = option{Loper}
                Catwalk.Teleport(Loper)
                Prive(Loper, "Jij bent aan de beurt: loop de catwalk!")
                Iedereen("Volgende loper op de catwalk! Nog {Wachtrij.Length} te gaan.")
            else:
                Prive(A, "Iedereen heeft gelopen. Druk op 'Volgende ronde' of kies een winnaar.")
        else:
            NietHost(A)

    OnDoor(A:agent) : void =
        if (IsHost[A]):
            if (Loper := OpCatwalk?):
                DoorRuimte.Teleport(Loper)
                set OpCatwalk = false
                Prive(Loper, "Je bent door naar de volgende ronde!")
        else:
            NietHost(A)

    OnAf(A:agent) : void =
        if (IsHost[A]):
            if (Loper := OpCatwalk?):
                set InDeShow = Zonder(InDeShow, Loper)
                set OpCatwalk = false
                Tribune.Teleport(Loper)
                Prive(Loper, "Je bent af. Bedankt voor het meedoen!")
                Iedereen("Afgevallen! Nog {InDeShow.Length} in de show.")
                if (InDeShow.Length = 1):
                    Prive(A, "Er is nog maar één deelnemer over: druk op 'Volgende loper' en daarna 'Winnaar'.")
        else:
            NietHost(A)

    OnWinnaar(A:agent) : void =
        if (IsHost[A]):
            var Winnaar : ?agent = OpCatwalk
            if (not Winnaar?, InDeShow.Length = 1, Enige := InDeShow[0]):
                set Winnaar = option{Enige}
            if (W := Winnaar?):
                Podium.Teleport(W)
                set OpCatwalk = false
                Prive(W, "Jij hebt de fashion show gewonnen!")
                Iedereen("We hebben een winnaar! Gefeliciteerd!")
            else:
                Prive(A, "Zet eerst de winnaar op de catwalk met 'Volgende loper'.")
        else:
            NietHost(A)

    OnNieuwThema(A:agent) : void =
        if (IsHost[A]):
            KiesThema()
            Iedereen("Nieuw thema: '{Thema}'!")
        else:
            NietHost(A)
