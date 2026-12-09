# Eneco Dashboard voor Home Assistant

Inzicht in wat je stroom bij een **Eneco dynamisch contract** echt kost: per dag, per week, per maand
en over je eigen **afrekenperiode** (bijvoorbeeld 19 mei t/m 18 mei), inclusief marktprijs,
inkoop- en verkoopvergoeding, energiebelasting, salderen, vaste leveringskosten, systeembeheerkosten
en de vermindering energiebelasting.

Het doel: als je jaarnota van Eneco binnenkomt, leg je hem naast het dashboard en kloppen de bedragen
op afrondingsverschillen na.

![Eneco Dashboard](docs/screenshot.png)

*De screenshot gebruikt verzonnen verbruikscijfers.*

## Wat je krijgt

- **Zijbalk-paneel** met tegels (vandaag, deze week, deze maand, afrekenperiode tot nu, betaalde
  termijnen en of je terugkrijgt of bijbetaalt), een grafiek en tabel per dag, week of maand (tik of klik
  op een staaf voor de opbouw van die dag, week of maand, ook in de app), en de
  afrekenperiode tot nu **opgebouwd als de jaarnota**: dezelfde secties en regels als op de nota van Eneco.
- **Sensoren** voor gebruik in je eigen dashboards en automations:

  | Sensor | Betekenis |
  |---|---|
  | `sensor.eneco_dashboard_kosten_vandaag` | kosten vandaag tot nu |
  | `sensor.eneco_dashboard_kosten_deze_week` | kosten deze week (ma–zo) |
  | `sensor.eneco_dashboard_kosten_deze_maand` | kosten deze maand |
  | `sensor.eneco_dashboard_kosten_afrekenperiode` | afrekenperiode tot nu, zoals de jaarnota |
  | `sensor.eneco_dashboard_termijnen_betaald` | betaalde termijnbedragen in deze periode |
  | `sensor.eneco_dashboard_verwacht_resultaat` | positief = je krijgt terug, negatief = je betaalt bij |

## Hoe er gerekend wordt

De integratie bouwt de jaarnota na zoals Eneco hem opstelt (gecontroleerd tegen echte jaarnota's):

| Regel op de nota | Berekening |
|---|---|
| Verbruik stroom | afname per uur × marktprijs incl. btw (bruto) |
| Terugleververgoeding | teruglevering per uur × marktprijs incl. btw (bruto) |
| Inkoopvergoeding | tot 1-1-2027 alleen over **gesaldeerde** kWh, daarna over alle afname |
| Verkoopvergoeding | tot 1-1-2027 alleen over **netto** teruglevering, daarna over alle teruglevering |
| Energiebelasting | tot 1-1-2027 alleen over gesaldeerde kWh, daarna over alle afname |
| Vaste leveringskosten | maanden × maandtarief |
| Systeembeheerkosten | dagen × jaarbedrag / dagen in het jaar, per kalenderjaar |
| Vermindering energiebelasting | deel van het jaar × jaarbedrag, per kalenderjaar |

**Salderen (t/m 31-12-2026):** per maand wordt teruglevering van afname afgetrokken. Een maand met
een overschot geeft dat overschot aan de oudste maanden die nog netto verbruik hebben. Wat daarna
overblijft is netto teruglevering. Vanaf 1 januari 2027 stopt de salderingsregeling; dat zit in het
tarievenbestand (`saldering_tot`), dus er hoeft op nieuwjaarsnacht niets te gebeuren.

**Altijd opnieuw berekend:** elke 15 minuten wordt de hele afrekenperiode opnieuw doorgerekend uit de
statistieken van je P1-meter. Pas je een tarief aan, ook met terugwerkende kracht, dan klopt de hele
periode direct weer.

**Dagoverzicht en nota:** de dag-, week- en maandoverzichten rekenen teruglevering tijdens het
salderen tegen het volledige uurtarief (zo legt Eneco het uit). De nota-weergave verdeelt overschotten
oudste-eerst en rondt af op hele kWh. Het verschil tussen beide staat onder de nota.

## Marktprijzen per uur

Het tabblad **Markt** in de grafiek toont de uurprijzen van **vandaag** en, zodra Nord Pool ze heeft
gepubliceerd (meestal rond 13:00), van **morgen**. Per uur is de prijs opgebouwd zoals Eneco hem
toont: marktprijs incl. btw + overheidsheffingen (energiebelasting) + inkoopvergoeding. Tik of klik
op een uur voor de opbouw en de terugleverprijs (tot 1-1-2027 gelijk aan het uurtarief door het
salderen, daarna marktprijs incl. btw min verkoopvergoeding). De staven zijn de afnameprijs, de vijf
duurste uren zijn rood; zonder salderen staat de terugleverprijs als gele lijn in de grafiek. De
stippellijn is het daggemiddelde.

### Prijzen en tarieven als entiteiten

Voor je eigen automations (batterij laden, apparaten plannen) en het Energie-dashboard. De prijs-
entiteiten wisselen zelf op elk heel uur en HappyPower op begin en eind van het moment; ze wachten
niet op de berekening die elk kwartier draait. Er worden geen extra prijzen opgevraagd.

| Entiteit | Betekenis |
|---|---|
| `sensor.eneco_dashboard_prijs_afname` | all-in prijs van dit uur (EUR/kWh). Attributen: `markt`, `btw`, `energiebelasting`, `inkoopvergoeding`, `salderen`, en `vandaag` / `morgen` als lijst `[{start, prijs}]` |
| `sensor.eneco_dashboard_prijs_teruglevering` | terugleverprijs van dit uur: tijdens salderen gelijk aan de all-in prijs, daarna marktprijs incl. btw min verkoopvergoeding. Zelfde attributen, plus `verkoopvergoeding` |
| `sensor.eneco_dashboard_laagste_prijs` / `_hoogste_prijs` | all-in prijs van het goedkoopste en duurste uur van vandaag, met `start` en `eind` |
| `binary_sensor.eneco_dashboard_prijzen_morgen` | aan zodra de prijzen van morgen bekend zijn |
| `binary_sensor.eneco_dashboard_happypower_actief` | aan tijdens een HappyPower-moment |
| `sensor.eneco_dashboard_happypower_volgende` | start van het volgende HappyPower-moment (tijdstip), met `eind` |
| `sensor.eneco_dashboard_inkoopvergoeding`, `_verkoopvergoeding`, `_energiebelasting`, `_btw_procent` | tarieven die vandaag gelden (diagnostisch) |
| `binary_sensor.eneco_dashboard_tarieven_compleet` | probleem-sensor: aan als er tarieven ontbreken, met de lijst in `ontbrekende_tarieven` |

De prijs-sensoren hebben eenheid EUR/kWh en `state_class: measurement`, zodat je ze in het
Energie-dashboard als prijs kunt kiezen. De lijsten `vandaag` en `morgen` worden niet in de database
opgeslagen. Voorbeeld in een template: het goedkoopste uur van morgen is
`{{ state_attr('sensor.eneco_dashboard_prijs_afname', 'morgen') | sort(attribute='prijs') | map(attribute='start') | first }}`.

## HappyPower

Doe je mee met **Eneco HappyPower** (elke week een moment met stroom cadeau)? Zet het aan via
*Configureren*: dag, start- en eindtijd, de datum vanaf wanneer het geldt en het maximum per uur
(standaard 2,5 kWh).

- Korting op de stroom die je tijdens het moment **van het net haalt** (eigen opwek telt eerst), tot
  2,5 kWh per uur, **getoetst per klokkwartier**: elk kwartier (:00, :15, :30, :45) binnen het moment
  telt tot 0,625 kWh mee. 01:00–02:30 is dus 6 kwartieren van elk maximaal 0,625 kWh (samen 3,75 kWh);
  verbruik je in één kwartier meer, dan telt het overschot niet mee, ook niet als een ander kwartier
  van datzelfde uur onder 0,625 kWh bleef. De korting geldt tegen het **gemiddelde stroomtarief van die maand** (marktprijs incl.
  btw en inkoopvergoeding). Energiebelasting en vaste kosten blijven gelden.
- Eneco verrekent per kalendermaand en zet de korting op de jaarnota: ontvang je de nota op of na de
  15e, dan t/m de maand ervoor. Bij een afrekendatum van 19 mei komt dus **mei t/m april** op de nota.
- De integratie meet elk moment per kwartier uit de 5-minutenstatistieken en bewaart de uitkomst
  (Home Assistant ruimt die statistieken na een paar dagen op). Momenten van vóór het aanzetten worden
  geschat uit uurtotalen; het paneel laat zien hoeveel.
- Verander je je moment, pas het dan gewoon aan in de opties: het oude moment wordt automatisch
  bewaard met zijn periode.
- **Moment uit je agenda**: zet de dag op *Volg de agenda* en kies een agenda (`calendar.*`). Elke
  afspraak waarvan de titel de ingestelde tekst bevat (standaard "HappyPower", hoofdletters maken niet
  uit) telt als moment, met de begin- en eindtijd van de afspraak. Zo volgt het dashboard vanzelf als
  je je moment bij Eneco verzet. Kies je weer een vaste dag met tijden, dan gaat die boven de agenda.
  Voorbije momenten worden bewaard, ook als de afspraak later uit de agenda verdwijnt; het paneel
  laat het volgende moment zien.
- Tegels voor de HappyPower-uren en de verwachte korting, een overzicht per maand, en één regel
  *Korting HappyPower* in de nota-weergave (die telt mee in het totaal en in "je krijgt terug"). In de
  dag-, week- en maandgrafiek staat de korting niet, omdat Eneco hem pas op de jaarnota verrekent.
- Sensoren: `sensor.eneco_dashboard_happypower_korting` en `sensor.eneco_dashboard_happypower_uren`.

## Installatie

1. Voeg in HACS deze repository toe als *Custom repository* (type *Integration*):
   `https://github.com/rvdlinden/Eneco-Dashboard`
2. Installeer **Eneco Dashboard** en herstart Home Assistant.
3. Zorg dat de kernintegratie **Nord Pool** is ingesteld (gebied NL, valuta EUR).
4. Ga naar *Instellingen → Apparaten en diensten → Integratie toevoegen → Eneco Dashboard*.

### Instellen

| Veld | Wat vul je in |
|---|---|
| Meterstand afname | de totaalstanden van je slimme meter (P1), normaal- en daltarief |
| Meterstand teruglevering | idem voor teruglevering (leeg als je niet teruglevert) |
| Nord Pool-koppeling en gebied | je Nord Pool-integratie, gebied `NL` |
| Afrekendatum dag en maand | de begindatum van je jaarnota-periode (staat op je jaarnota) |
| Termijnbedrag | wat je per maand aan Eneco betaalt |
| Systeembeheerder | je netbeheerder; staat hij er niet bij, kies *Eigen tarief* |

Via **Configureren** stel je daarna extra prijsbronnen, eigen tarieven en het paneel in.

### Prijzen van langer geleden

De Nord Pool-actie levert alleen prijzen van **de afgelopen twee maanden**. Opgehaalde prijzen worden
bewaard, dus vanaf het moment van installeren raakt er niets meer kwijt. Begon je afrekenperiode
eerder, voeg dan een van deze bronnen toe via *Configureren*:

- **EnergyZero** (kernintegratie, gratis, geen account): kies de koppeling bij *EnergyZero-koppeling*.
  De integratie vraagt daar oudere dagen op; levert EnergyZero ze niet, gebruik dan een prijs-sensor.
- **Een bestaande prijs-sensor** met statistieken, bijvoorbeeld een template-sensor die je al had.
  Geef aan wat de sensor bevat: marktprijs excl. btw, marktprijs incl. btw, of de Eneco all-in prijs
  (dan worden inkoopvergoeding en energiebelasting uit het tarievenbestand eraf gehaald).

Het paneel meldt hoeveel uren met verbruik nog geen prijs hebben.

## Tarieven

De tarieven staan in [`tarieven.json`](custom_components/eneco_dashboard/tarieven.json): openbare
bedragen inclusief btw, met ingangsdatum. Elke regel geldt tot de volgende.

Verandert er een tarief voordat deze repo is bijgewerkt, voeg het dan zelf toe via *Configureren →
Eigen tarieven*. Dat gebruikt dezelfde opbouw; een regel met dezelfde ingangsdatum vervangt de
bestaande. Bijvoorbeeld een nieuwe inkoop- en verkoopvergoeding per 1 april 2027:

```yaml
eneco_dynamisch:
  inkoopvergoeding:
    - vanaf: "2027-04-01"
      tarief: 0.01000
  verkoopvergoeding:
    - vanaf: "2027-04-01"
      tarief: 0.02000
```

Of de energiebelasting en vermindering van een nieuw jaar:

```yaml
energiebelasting:
  "2028":
    tarief: 0.10000
    vermindering: 600.00
```

Systeembeheerkosten van een netbeheerder die niet in de lijst staat vul je in als jaarbedragen incl.
btw, één per regel: `2026: 476,76`.

> De tarieven voor 2027 (energiebelasting € 0,1065 en vermindering € 628,69) zijn de verwachting van
> december 2026. Controleer ze in januari en pas ze zo nodig aan.

## Beperkingen

- Alleen voor het **dynamische stroomcontract** van Eneco. Gas en vaste contracten worden niet berekend.
- Energiebelasting rekent met het tarief tot 10.000 kWh per jaar (voor huishoudens is dat één tarief).
- Eneco rekent met meterstanden in hele kWh en rondt tarieven af op 5 decimalen. Verschillen van
  enkele centen tot een paar euro over een heel jaar zijn daardoor normaal.
- De verbruiksperiode op de jaarnota loopt van meteropname tot meteropname. Die datum kan een paar
  dagen afwijken van je afrekendatum.

## Ontwikkeling

```bash
pip install -r requirements_test.txt
pytest -q
```

De rekenmodule (`engine.py`) is puur Python en los te testen. De integratietests draaien met
`pytest-homeassistant-custom-component`.
