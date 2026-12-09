"""Rekenmodule van Eneco Dashboard.

Bouwt de jaarnota van een Eneco dynamisch stroomcontract na uit uurdata (afname, teruglevering en
marktprijs per uur) en een tarieventabel met ingangsdata. De module is puur Python: geen Home
Assistant-imports, zodat hij los te testen is.

Rekenregels, zoals Eneco ze op de jaarnota toepast:

* Verbruik en teruglevering worden per uur tegen de marktprijs (incl. btw) verrekend, bruto.
* Tot de einddatum van de salderingsregeling (1-1-2027) worden inkoopvergoeding en energiebelasting
  alleen geheven over gesaldeerde kWh: per periode (maand of tariefperiode) afname min teruglevering;
  een overschot gaat naar de oudste perioden die nog netto verbruik hebben. Wat daarna overblijft is
  netto teruglevering, waarover verkoopvergoeding wordt betaald.
* Na de salderingsregeling: inkoopvergoeding en energiebelasting over alle afname,
  verkoopvergoeding over alle teruglevering.
* Vaste leveringskosten per maand, systeembeheerkosten per dag en vermindering energiebelasting
  per jaar worden naar rato van de periode berekend, per kalenderjaar.

De rekenmodule levert twee weergaven:

* ``dagen``: kosten per dag volgens het uurtarief (teruglevering krijgt tijdens het salderen
  hetzelfde uurtarief als afname, zoals Eneco het uitlegt). Hiermee maak je dag-, week- en
  maandoverzichten.
* ``nota``: de afrekenperiode tot nu, opgebouwd als de jaarnota (afronding op hele kWh en
  tarieven op 5 decimalen). Het verschil met de som van de dagen staat als ``correctie``.
"""
from __future__ import annotations

import calendar
import json
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

POSTEN = (
    "levering",          # afname x marktprijs incl. btw
    "teruglevering",     # - teruglevering x marktprijs incl. btw
    "inkoopvergoeding",
    "verkoopvergoeding",
    "energiebelasting",
    "vaste_levering",
    "systeembeheer",
    "vermindering",
)


# --------------------------------------------------------------------------- tarieven


def _datum(waarde: str | date) -> date:
    return waarde if isinstance(waarde, date) else date.fromisoformat(str(waarde))


def laad_tarieven(pad: str | Path) -> dict[str, Any]:
    """Lees het tarievenbestand (JSON)."""
    return json.loads(Path(pad).read_text(encoding="utf-8"))


def voeg_samen(basis: dict[str, Any], aanvulling: dict[str, Any] | None) -> dict[str, Any]:
    """Voeg eigen tarieven toe aan het tarievenbestand.

    Lijsten met ``vanaf`` worden samengevoegd (een regel met dezelfde ingangsdatum vervangt de
    bestaande), woordenboeken worden recursief bijgewerkt en losse waarden vervangen.
    """
    if not aanvulling:
        return basis
    resultaat = dict(basis)
    for sleutel, waarde in aanvulling.items():
        oud = resultaat.get(sleutel)
        if isinstance(oud, dict) and isinstance(waarde, dict):
            resultaat[sleutel] = voeg_samen(oud, waarde)
        elif isinstance(oud, list) and isinstance(waarde, list):
            per_datum = {str(r.get("vanaf")): r for r in oud if isinstance(r, dict)}
            for regel in waarde:
                if isinstance(regel, dict) and "vanaf" in regel:
                    per_datum[str(regel["vanaf"])] = regel
            resultaat[sleutel] = sorted(per_datum.values(), key=lambda r: str(r["vanaf"]))
        else:
            resultaat[sleutel] = waarde
    return resultaat


class Tarieven:
    """Opzoeken van tarieven op een datum."""

    def __init__(
        self,
        data: dict[str, Any],
        systeembeheerder: str,
        eigen_systeembeheer: dict[int, float] | None = None,
    ) -> None:
        self.data = data
        self.saldering_tot = _datum(data["saldering_tot"])
        lev = data["eneco_dynamisch"]
        self._inkoop = self._reeks(lev["inkoopvergoeding"])
        self._verkoop = self._reeks(lev["verkoopvergoeding"])
        self._vast = self._reeks(lev["vaste_leveringskosten_per_maand"])
        self._btw = [(_datum(r["vanaf"]), float(r["procent"])) for r in data["btw"]]
        self._btw.sort()
        self._eb = {int(j): v for j, v in data["energiebelasting"].items()}
        if eigen_systeembeheer is not None:
            self._sb = {int(j): float(v) for j, v in eigen_systeembeheer.items()}
            self.systeembeheer_naam = "Eigen tarief"
        else:
            sb = data["systeembeheer"].get(systeembeheerder)
            if sb is None:
                raise KeyError(f"Onbekende systeembeheerder: {systeembeheerder}")
            self._sb = {int(j): float(v) for j, v in sb["per_jaar"].items()}
            self.systeembeheer_naam = sb.get("naam", systeembeheerder)
        self.ontbrekend: set[str] = set()

    @staticmethod
    def _reeks(regels: list[dict[str, Any]]) -> list[tuple[date, float]]:
        return sorted((_datum(r["vanaf"]), float(r["tarief"])) for r in regels)

    def _op(self, reeks: list[tuple[date, float]], dag: date, naam: str) -> float:
        waarde = None
        for vanaf, tarief in reeks:
            if vanaf <= dag:
                waarde = tarief
            else:
                break
        if waarde is None:
            self.ontbrekend.add(f"{naam} op {dag.isoformat()}")
            return 0.0
        return waarde

    def btw_factor(self, dag: date) -> float:
        procent = 21.0
        for vanaf, pct in self._btw:
            if vanaf <= dag:
                procent = pct
        return 1 + procent / 100

    def inkoop(self, dag: date) -> float:
        return self._op(self._inkoop, dag, "inkoopvergoeding")

    def verkoop(self, dag: date) -> float:
        return self._op(self._verkoop, dag, "verkoopvergoeding")

    def vaste_levering(self, dag: date) -> float:
        return self._op(self._vast, dag, "vaste leveringskosten")

    def energiebelasting(self, dag: date) -> float:
        regel = self._eb.get(dag.year)
        if regel is None:
            self.ontbrekend.add(f"energiebelasting {dag.year}")
            return 0.0
        return float(regel["tarief"])

    def vermindering(self, jaar: int) -> float:
        regel = self._eb.get(jaar)
        if regel is None:
            self.ontbrekend.add(f"vermindering energiebelasting {jaar}")
            return 0.0
        return float(regel["vermindering"])

    def systeembeheer_jaar(self, jaar: int) -> float:
        if jaar not in self._sb:
            self.ontbrekend.add(f"systeembeheerkosten {jaar}")
            return 0.0
        return self._sb[jaar]

    def wisseldata(self) -> set[date]:
        """Alle data waarop een tarief verandert (voor de indeling in perioden)."""
        data = {d for d, _ in self._inkoop + self._verkoop + self._vast}
        data.add(self.saldering_tot)
        return data


# --------------------------------------------------------------------------- hulpfuncties


@dataclass(frozen=True)
class Uur:
    """Eén uur: start (tijdzone-bewust), kWh afname en teruglevering, marktprijs excl. btw (EUR/kWh)."""

    start: datetime
    afname: float
    terug: float
    markt: float | None


def dagen_in_jaar(jaar: int) -> int:
    return 366 if calendar.isleap(jaar) else 365


def verjaardag(start: date, jaren: int = 1) -> date:
    """Dezelfde dag en maand een aantal jaren later (29 februari wordt 28 februari)."""
    jaar = start.year + jaren
    dag = min(start.day, calendar.monthrange(jaar, start.month)[1])
    return date(jaar, start.month, dag)


def periode_start(vandaag: date, dag: int, maand: int) -> date:
    """Begindatum van de afrekenperiode waarin ``vandaag`` valt."""
    kandidaat = date(vandaag.year, maand, min(dag, calendar.monthrange(vandaag.year, maand)[1]))
    if kandidaat > vandaag:
        jaar = vandaag.year - 1
        kandidaat = date(jaar, maand, min(dag, calendar.monthrange(jaar, maand)[1]))
    return kandidaat


def _middernacht(dag: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(dag, time(), tz)


def _eerste_van_maanden(begin: date, eind: date) -> set[date]:
    data = set()
    d = date(begin.year, begin.month, 1)
    while d < eind:
        if d > begin:
            data.add(d)
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return data


def maanden_tussen(begin: datetime, eind: datetime, tz: ZoneInfo) -> float:
    """Aantal maanden tussen twee momenten: hele maanden plus het deel van de begon/eindmaand."""
    totaal = 0.0
    d = date(begin.date().year, begin.date().month, 1)
    while True:
        m_begin = _middernacht(d, tz)
        volgende = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
        m_eind = _middernacht(volgende, tz)
        if m_begin >= eind:
            break
        overlap = (min(eind, m_eind) - max(begin, m_begin)).total_seconds()
        if overlap > 0:
            totaal += overlap / (m_eind - m_begin).total_seconds()
        d = volgende
    return totaal


def dagen_tussen(begin: datetime, eind: datetime, tz: ZoneInfo) -> float:
    """Aantal (kalender)dagen tussen twee momenten, met het deel van een lopende dag."""
    if eind <= begin:
        return 0.0
    hele = (eind.date() - begin.date()).days
    dag_eind = _middernacht(eind.date(), tz)
    volgende = _middernacht(eind.date() + timedelta(days=1), tz)
    deel = (eind - dag_eind).total_seconds() / (volgende - dag_eind).total_seconds()
    dag_begin = _middernacht(begin.date(), tz)
    volgende_b = _middernacht(begin.date() + timedelta(days=1), tz)
    deel_b = (begin - dag_begin).total_seconds() / (volgende_b - dag_begin).total_seconds()
    return hele + deel - deel_b


def _r2(x: float) -> float:
    return round(x + 0.0, 2)


# --------------------------------------------------------------------------- rekenen


@dataclass
class _Dag:
    datum: date
    afname: float = 0.0
    terug: float = 0.0
    waarde_afname: float = 0.0   # som afname x marktprijs incl. btw
    waarde_terug: float = 0.0
    uren: int = 0
    uren_zonder_prijs: int = 0


@dataclass
class _Periode:
    begin: date
    eind: date            # exclusief
    afname: float = 0.0
    terug: float = 0.0
    waarde_afname: float = 0.0
    waarde_terug: float = 0.0
    salderen: bool = True
    gesaldeerd: int = 0   # gesaldeerde kWh na verdelen van overschotten
    extra: dict = field(default_factory=dict)


def _regel(omschrijving: str, begin: date, eind: date, aantal: float, eenheid: str,
           tarief: float, bedrag: float) -> dict[str, Any]:
    return {
        "omschrijving": omschrijving,
        "van": begin.isoformat(),
        "tot": eind.isoformat(),
        "aantal": aantal,
        "eenheid": eenheid,
        "tarief": tarief,
        "bedrag": _r2(bedrag),
    }


def _samenvoegen(perioden: list[tuple[date, date, int, float]], omschrijving: str) -> list[dict[str, Any]]:
    """Voeg aaneengesloten perioden met hetzelfde tarief samen tot één notaregel (kWh x tarief)."""
    regels: list[dict[str, Any]] = []
    huidig: list | None = None
    for begin, eind, kwh, tarief in perioden:
        if huidig and huidig[3] == tarief and huidig[1] == begin:
            huidig[1] = eind
            huidig[2] += kwh
        else:
            if huidig:
                regels.append(huidig)
            huidig = [begin, eind, kwh, tarief]
    if huidig:
        regels.append(huidig)
    return [_regel(omschrijving, b, e, k, "kWh", t, k * t) for b, e, k, t in regels]


def bereken(
    uren: list[Uur],
    tarieven: Tarieven,
    start: date,
    nu: datetime,
    tz: ZoneInfo,
    termijnbedrag: float = 0.0,
    happypower: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Bereken dagkosten en de nota van de afrekenperiode die op ``start`` begint, tot ``nu``.

    ``happypower`` is de uitkomst van :func:`bereken_happypower`; de korting komt als aparte
    sectie op de nota en telt mee in het totaal, zoals Eneco hem op de jaarnota verrekent.
    """
    tarieven.ontbrekend = set()
    eind_periode = verjaardag(start)
    begin_dt = _middernacht(start, tz)
    eind_dt = min(_middernacht(eind_periode, tz), nu)
    laatste_dag = (eind_dt - timedelta(microseconds=1)).date()

    # ---- uren per lokale dag
    dagen: dict[date, _Dag] = {}
    d = start
    while d <= laatste_dag:
        dagen[d] = _Dag(d)
        d += timedelta(days=1)
    for uur in uren:
        lokaal = uur.start.astimezone(tz)
        if lokaal < begin_dt or lokaal >= eind_dt:
            continue
        dag = dagen.get(lokaal.date())
        if dag is None:
            continue
        dag.uren += 1
        dag.afname += uur.afname
        dag.terug += uur.terug
        if uur.markt is None:
            if uur.afname or uur.terug:
                dag.uren_zonder_prijs += 1
            continue
        prijs = uur.markt * tarieven.btw_factor(dag.datum)
        dag.waarde_afname += uur.afname * prijs
        dag.waarde_terug += uur.terug * prijs

    # ---- kosten per dag (uurtarief)
    dag_uit: list[dict[str, Any]] = []
    for dag in dagen.values():
        dt0 = _middernacht(dag.datum, tz)
        dt1 = _middernacht(dag.datum + timedelta(days=1), tz)
        deel = 1.0 if eind_dt >= dt1 else max(0.0, (eind_dt - dt0) / (dt1 - dt0))
        diy = dagen_in_jaar(dag.datum.year)
        salderen = dag.datum < tarieven.saldering_tot
        netto = dag.afname - dag.terug
        inkoop_t = tarieven.inkoop(dag.datum)
        eb_t = tarieven.energiebelasting(dag.datum)
        posten = {
            "levering": dag.waarde_afname,
            "teruglevering": -dag.waarde_terug,
            "inkoopvergoeding": (netto if salderen else dag.afname) * inkoop_t,
            "verkoopvergoeding": 0.0 if salderen else dag.terug * tarieven.verkoop(dag.datum),
            "energiebelasting": (netto if salderen else dag.afname) * eb_t,
            "vaste_levering": tarieven.vaste_levering(dag.datum) * 12 / diy * deel,
            "systeembeheer": tarieven.systeembeheer_jaar(dag.datum.year) / diy * deel,
            "vermindering": -tarieven.vermindering(dag.datum.year) / diy * deel,
        }
        dag_uit.append({
            "datum": dag.datum.isoformat(),
            "afname": round(dag.afname, 3),
            "terug": round(dag.terug, 3),
            "posten": {k: round(v, 4) for k, v in posten.items()},
            "totaal": round(sum(posten.values()), 4),
            "uren": dag.uren,
            "uren_zonder_prijs": dag.uren_zonder_prijs,
            "deel": round(deel, 4),
        })

    # ---- nota: perioden (maanden, gesplitst op tariefwijzigingen en het einde van salderen)
    eind_nota = laatste_dag + timedelta(days=1)
    grenzen = {start, eind_nota}
    grenzen |= _eerste_van_maanden(start, eind_nota)
    grenzen |= {g for g in tarieven.wisseldata() if start < g < eind_nota}
    grenzen |= {date(j, 1, 1) for j in range(start.year + 1, eind_nota.year + 1) if start < date(j, 1, 1) < eind_nota}
    grenzen_lijst = sorted(grenzen)
    perioden = [
        _Periode(b, e, salderen=e <= tarieven.saldering_tot)
        for b, e in zip(grenzen_lijst, grenzen_lijst[1:])
    ]
    for dag in dagen.values():
        for p in perioden:
            if p.begin <= dag.datum < p.eind:
                p.afname += dag.afname
                p.terug += dag.terug
                p.waarde_afname += dag.waarde_afname
                p.waarde_terug += dag.waarde_terug
                break

    # salderen: oudste-eerst
    sal = [p for p in perioden if p.salderen]
    netto = [round(p.afname) - round(p.terug) for p in sal]
    overschot = sum(-n for n in netto if n < 0)
    for p, n in zip(sal, netto):
        p.gesaldeerd = max(n, 0)
    for p in sal:
        neem = min(p.gesaldeerd, overschot)
        p.gesaldeerd -= neem
        overschot -= neem
    netto_teruglevering = overschot

    levering: list[dict[str, Any]] = []
    for p in perioden:
        kwh = round(p.afname)
        tarief = round(p.waarde_afname / p.afname, 5) if p.afname > 0 else 0.0
        levering.append(_regel("Verbruik stroom", p.begin, p.eind, kwh, "kWh", tarief, kwh * tarief))
    for p in perioden:
        kwh = round(p.terug)
        tarief = -round(p.waarde_terug / p.terug, 5) if p.terug > 0 else 0.0
        levering.append(_regel("Terugleververgoeding (marktprijs)", p.begin, p.eind, kwh, "kWh", tarief, kwh * tarief))

    inkoop_in = [
        (p.begin, p.eind, p.gesaldeerd if p.salderen else round(p.afname), tarieven.inkoop(p.begin))
        for p in perioden
    ]
    levering += _samenvoegen(inkoop_in, "Inkoopvergoeding verbruik stroom")

    verkoop_in = [
        (p.begin, p.eind, round(p.terug), tarieven.verkoop(p.begin)) for p in perioden if not p.salderen
    ]
    if sal and netto_teruglevering > 0:
        laatste = sal[-1]
        verkoop_in.insert(0, (sal[0].begin, laatste.eind, netto_teruglevering, tarieven.verkoop(laatste.begin)))
    levering += _samenvoegen(verkoop_in, "Verkoopvergoeding stroom")

    # vaste leveringskosten per tariefperiode
    vast_grenzen = sorted({start, eind_nota} | {g for g, _ in tarieven._vast if start < g < eind_nota})
    for b, e in zip(vast_grenzen, vast_grenzen[1:]):
        t0 = _middernacht(b, tz)
        t1 = min(_middernacht(e, tz), eind_dt)
        maanden = maanden_tussen(t0, t1, tz)
        tarief = tarieven.vaste_levering(b)
        levering.append(_regel("Vaste leveringskosten stroom", b, e, round(maanden, 3), "maand", tarief, maanden * tarief))

    # systeembeheer en vermindering per kalenderjaar
    systeembeheer: list[dict[str, Any]] = []
    vermindering: list[dict[str, Any]] = []
    jaar_grenzen = sorted({start, eind_nota} | {date(j, 1, 1) for j in range(start.year + 1, eind_nota.year + 1) if start < date(j, 1, 1) < eind_nota})
    for b, e in zip(jaar_grenzen, jaar_grenzen[1:]):
        t0 = _middernacht(b, tz)
        t1 = min(_middernacht(e, tz), eind_dt)
        dagen_n = dagen_tussen(t0, t1, tz)
        diy = dagen_in_jaar(b.year)
        jaarbedrag = tarieven.systeembeheer_jaar(b.year)
        systeembeheer.append(_regel(tarieven.systeembeheer_naam, b, e, round(dagen_n, 2), "dagen",
                                    round(jaarbedrag / diy, 5), dagen_n * jaarbedrag / diy))
        verm = tarieven.vermindering(b.year)
        vermindering.append(_regel("Vermindering energiebelasting", b, e, round(dagen_n / diy, 3), "jaar",
                                   -verm, -verm * dagen_n / diy))

    eb_in = [
        (p.begin, p.eind, p.gesaldeerd if p.salderen else round(p.afname), tarieven.energiebelasting(p.begin))
        for p in perioden
    ]
    heffingen = _samenvoegen(eb_in, "Energiebelasting op levering van stroom") + vermindering

    secties = [
        {"naam": "Leveringskosten stroom incl. teruglevering", "regels": levering},
        {"naam": "Systeembeheerkosten stroom", "regels": systeembeheer},
        {"naam": "Overheidsheffingen stroom", "regels": heffingen},
    ]
    if happypower and happypower.get("aan"):
        # één regel, zoals op de jaarnota; de opbouw per maand staat in happypower["per_maand"]
        hp_kwh = happypower["kwh_korting"]
        hp_van = date.fromisoformat(happypower["nota_maanden"]["van"])
        hp_tot = _maand_plus(date.fromisoformat(happypower["nota_maanden"]["tot"]), 1)
        secties.append({"naam": "Bijzondere kortingen", "regels": [
            _regel("Korting HappyPower", hp_van, min(hp_tot, eind_nota) if hp_kwh else hp_tot, hp_kwh, "kWh",
                   -round(happypower["korting"] / hp_kwh, 5) if hp_kwh else 0.0, -happypower["korting"])
        ]})
    for s in secties:
        s["totaal"] = _r2(sum(r["bedrag"] for r in s["regels"]))
    nota_totaal = _r2(sum(s["totaal"] for s in secties))
    dag_totaal = sum(d["totaal"] for d in dag_uit)

    # termijnen: één per maand na de begindatum, t/m de huidige maand
    peildatum = min(nu.astimezone(tz).date(), eind_periode - timedelta(days=1))
    termijnen = max(0, (peildatum.year - start.year) * 12 + peildatum.month - start.month)
    betaald = _r2(termijnen * termijnbedrag)

    totaal_afname = sum(d.afname for d in dagen.values())
    totaal_terug = sum(d.terug for d in dagen.values())
    return {
        "periode": {"begin": start.isoformat(), "eind": eind_periode.isoformat(), "tot": eind_dt.isoformat()},
        "saldering_tot": tarieven.saldering_tot.isoformat(),
        "dagen": dag_uit,
        "nota": {
            "secties": secties,
            "totaal": nota_totaal,
            "som_dagen": _r2(dag_totaal),
            # HappyPower staat niet in de dagoverzichten; het verschil gaat alleen over salderen en afronding
            "correctie": _r2(nota_totaal + ((happypower or {}).get("korting", 0.0) if (happypower or {}).get("aan") else 0.0) - dag_totaal),
            "netto_teruglevering_kwh": netto_teruglevering,
        },
        "verbruik": {"afname_kwh": round(totaal_afname, 3), "terug_kwh": round(totaal_terug, 3)},
        "termijnen": {"aantal": termijnen, "bedrag": termijnbedrag, "betaald": betaald},
        "resultaat": _r2(betaald - nota_totaal),
        "happypower": happypower or {"aan": False},
        "kwaliteit": {
            "uren_zonder_prijs": sum(d.uren_zonder_prijs for d in dagen.values()),
            "dagen_zonder_data": [d.datum.isoformat() for d in dagen.values()
                                  if d.uren == 0 and _middernacht(d.datum + timedelta(days=1), tz) <= nu],
            "ontbrekende_tarieven": sorted(tarieven.ontbrekend),
        },
    }


# --------------------------------------------------------------------------- HappyPower
#
# Eneco HappyPower (productvoorwaarden november 2025):
# * per week een vast moment waarop de stroom die je van het net haalt cadeau is,
#   tot maximaal 2,5 kWh per HappyPower-uur. Eneco past dat plafond per klokuur toe: een moment
#   van 01:00 tot 02:30 telt als twee uren (01-02 en 02-02:30), elk met hun eigen plafond
#   (nagerekend op een jaarnota: 4 x 2,5 + 4 x ~0,06 = 10,25 kWh);
# * eigen opwek telt eerst, dus het gaat om netafname, gemeten per kwartier;
# * bij een dynamisch contract krijg je het gemiddelde stroomtarief van jouw verbruik van de
#   maand cadeau, inclusief btw en inkoopvergoeding (geen energiebelasting of vaste kosten);
# * de korting wordt per kalendermaand verrekend en op de jaarnota gezet: ontvang je de nota
#   op of na de 15e, dan t/m de maand ervoor, anders t/m de maand daarvoor.

DAGNAMEN = ["maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"]
MAANDNAMEN = ["januari", "februari", "maart", "april", "mei", "juni", "juli", "augustus",
              "september", "oktober", "november", "december"]


def _tijd(waarde: str) -> time:
    delen = [int(x) for x in str(waarde).split(":")]
    return time(delen[0], delen[1] if len(delen) > 1 else 0)


def _maand_plus(d: date, n: int) -> date:
    m = d.year * 12 + d.month - 1 + n
    return date(m // 12, m % 12 + 1, 1)


def happypower_maanden(start: date) -> tuple[date, date]:
    """Eerste en laatste kalendermaand waarvan de korting op de jaarnota van deze periode staat.

    De nota komt rond de begindatum van de volgende periode. Op of na de 15e: t/m de maand ervoor;
    vóór de 15e: t/m twee maanden ervoor. De vorige nota volgde dezelfde regel, dus de reeks sluit aan.
    """
    eind = verjaardag(start)
    eerste = _maand_plus(start, 0 if start.day >= 15 else -1)
    laatste = _maand_plus(eind, -1 if eind.day >= 15 else -2)
    return eerste, laatste


def happypower_momenten(
    schemas: list[dict[str, Any]],
    van: date,
    tot: date,
    tz: ZoneInfo,
    agenda: list[tuple[datetime, datetime]] | None = None,
) -> list[tuple[datetime, datetime, float]]:
    """Alle momenten (start, eind, nominale duur in uren) met een datum in [van, tot].

    ``schemas``: [{"vanaf": "2026-03-30", "dag": 6, "start": "01:00", "eind": "02:30"}, ...];
    elk schema geldt vanaf zijn datum tot het volgende. ``dag``: 0 = maandag ... 6 = zondag.
    Een schema ``{"vanaf": ..., "agenda": True}`` neemt in zijn periode de momenten uit ``agenda``
    over: (start, eind) van de HappyPower-afspraken in de agenda.
    """
    reeks = sorted((s for s in schemas if s.get("vanaf")), key=lambda s: str(s["vanaf"]))
    uit = []
    for i, schema in enumerate(reeks):
        begin = max(van, _datum(schema["vanaf"]))
        einde = min(tot, _datum(reeks[i + 1]["vanaf"]) - timedelta(days=1)) if i + 1 < len(reeks) else tot
        if schema.get("agenda"):
            for s0, s1 in sorted(set(agenda or [])):
                if begin <= s0.astimezone(tz).date() <= einde and s1 > s0:
                    uit.append((s0, s1, round((s1 - s0).total_seconds() / 3600, 4)))
            continue
        t0, t1 = _tijd(schema["start"]), _tijd(schema["eind"])
        duur = ((t1.hour * 60 + t1.minute) - (t0.hour * 60 + t0.minute)) % (24 * 60) / 60 or 24.0
        d = begin + timedelta(days=(int(schema["dag"]) - begin.weekday()) % 7)
        while d <= einde:
            s0 = datetime.combine(d, t0, tz)
            s1 = datetime.combine(d + timedelta(days=1) if t1 <= t0 else d, t1, tz)
            uit.append((s0, s1, duur))
            d += timedelta(days=7)
    return uit


def maandtarieven(uren: list[Uur], tarieven: Tarieven, tz: ZoneInfo) -> dict[str, dict[str, float]]:
    """Gemiddeld stroomtarief per kalendermaand van het eigen verbruik (markt incl. btw + inkoop)."""
    per: dict[str, list[float]] = {}
    for uur in uren:
        if uur.markt is None or uur.afname <= 0:
            continue
        dag = uur.start.astimezone(tz).date()
        sleutel = dag.strftime("%Y-%m")
        totaal = per.setdefault(sleutel, [0.0, 0.0])
        totaal[0] += uur.afname
        totaal[1] += uur.afname * (uur.markt * tarieven.btw_factor(dag) + tarieven.inkoop(dag))
    return {k: {"kwh": v[0], "tarief": round(v[1] / v[0], 5) if v[0] else 0.0} for k, v in per.items()}


def bereken_happypower(
    momenten: list[dict[str, Any]],
    uren: list[Uur],
    tarieven: Tarieven,
    start: date,
    nu: datetime,
    tz: ZoneInfo,
    max_per_uur: float = 2.5,
) -> dict[str, Any]:
    """Korting per moment en per maand voor de jaarnota van de periode die op ``start`` begint.

    ``momenten``: [{"start": datetime, "eind": datetime, "duur": uren, "kwh": float | None,
    "segmenten": [{"uren": lengte in uren, "kwh": float}], "bron": "kwartier" | "klokuur" | "uur" |
    "schatting" | "lopend"}]. Het plafond geldt per segment: ``max_per_uur`` x de lengte. Gemeten
    momenten hebben segmenten per klokkwartier (0,625 kWh bij 2,5 kWh per uur), zoals Eneco toetst;
    schattingen en oudere waarden per klokuur. Zonder segmenten geldt het plafond over het hele moment. ``uren`` moet ook de maanden
    vóór de periode bevatten die op de nota komen, voor het maandgemiddelde tarief.
    """
    eerste, laatste = happypower_maanden(start)
    tot_maand = _maand_plus(laatste, 1)
    tarief_per_maand = maandtarieven(uren, tarieven, tz)
    huidige_maand = nu.astimezone(tz).strftime("%Y-%m")
    maanden: dict[str, dict[str, Any]] = {}
    lijst = []
    for m in sorted(momenten, key=lambda x: x["start"]):
        dag = m["start"].astimezone(tz).date()
        if not (eerste <= dag < tot_maand) or m["start"] > nu:
            continue
        sleutel = dag.strftime("%Y-%m")
        maand = maanden.setdefault(sleutel, {
            "maand": sleutel, "naam": f"{MAANDNAMEN[dag.month - 1]} {dag.year}",
            "van": date(dag.year, dag.month, 1).isoformat(),
            "tot": _maand_plus(dag, 1).isoformat(),
            "momenten": 0, "gebruikt": 0, "uren": 0.0, "kwh": 0.0, "kwh_korting": 0.0,
            "tarief": tarief_per_maand.get(sleutel, {}).get("tarief", 0.0),
            "voorlopig": sleutel == huidige_maand, "schattingen": 0, "per_klokuur": 0,
        })
        kwh = max(0.0, float(m.get("kwh") or 0.0))
        plafond = max_per_uur * m["duur"]
        if m.get("segmenten"):
            korting_kwh = sum(min(max(0.0, float(seg["kwh"])), max_per_uur * float(seg["uren"]))
                              for seg in m["segmenten"])
        else:
            korting_kwh = min(kwh, plafond)
        maand["momenten"] += 1
        maand["kwh"] += kwh
        maand["kwh_korting"] += korting_kwh
        if kwh > 0:
            maand["gebruikt"] += 1
            maand["uren"] += m["duur"]
        if m.get("bron") in ("schatting", "lopend"):
            maand["schattingen"] += 1
        elif m.get("bron") in ("klokuur", "uur"):
            maand["per_klokuur"] += 1
        lijst.append({"start": m["start"].isoformat(), "eind": m["eind"].isoformat(), "kwh": round(kwh, 3),
                      "kwh_korting": round(korting_kwh, 3), "plafond": round(plafond, 3), "bron": m.get("bron", "")})
    for maand in maanden.values():
        maand["kwh"] = round(maand["kwh"], 3)
        maand["kwh_korting"] = round(maand["kwh_korting"], 3)
        # een gemiddeld tarief onder nul levert geen korting op
        maand["korting"] = _r2(maand["kwh_korting"] * max(maand["tarief"], 0.0))
    per_maand = sorted(maanden.values(), key=lambda x: x["maand"])
    return {
        "aan": True,
        "nota_maanden": {"van": eerste.isoformat(), "tot": laatste.isoformat()},
        "momenten": sum(m["momenten"] for m in per_maand),
        "gebruikt": sum(m["gebruikt"] for m in per_maand),
        "uren": round(sum(m["uren"] for m in per_maand), 2),
        "kwh": round(sum(m["kwh"] for m in per_maand), 3),
        "kwh_korting": round(sum(m["kwh_korting"] for m in per_maand), 3),
        "korting": _r2(sum(m["korting"] for m in per_maand)),
        "schattingen": sum(m["schattingen"] for m in per_maand),
        "per_klokuur": sum(m["per_klokuur"] for m in per_maand),
        "per_maand": per_maand,
        "laatste_momenten": lijst[-8:],
    }


# --------------------------------------------------------------------------- marktprijzen per uur


def marktprijzen(prijs_van, dag: date, tarieven: Tarieven, tz: ZoneInfo) -> list[dict[str, Any]]:
    """Uurprijzen van één dag, opgebouwd zoals Eneco ze toont.

    ``prijs_van(start_utc)`` geeft de marktprijs excl. btw (EUR/kWh) of ``None``. Per uur:
    marktprijs incl. btw + overheidsheffingen (energiebelasting) + inkoopvergoeding = totaal.
    De terugleverprijs is tijdens het salderen gelijk aan het totaal (zelfde uurtarief); daarna
    marktprijs incl. btw min verkoopvergoeding.
    """
    begin = _middernacht(dag, tz)
    eind = _middernacht(dag + timedelta(days=1), tz)
    btw = tarieven.btw_factor(dag)
    inkoop = tarieven.inkoop(dag)
    eb = tarieven.energiebelasting(dag)
    verkoop = tarieven.verkoop(dag)
    salderen = dag < tarieven.saldering_tot
    uit = []
    t = begin.astimezone(timezone.utc)
    while t < eind:
        markt = prijs_van(t)
        if markt is not None:
            incl = markt * btw
            totaal = incl + inkoop + eb
            uit.append({
                "start": t.astimezone(tz).isoformat(),
                "uur": t.astimezone(tz).strftime("%H"),
                "markt": round(markt, 5),
                "btw": round(incl - markt, 5),
                "markt_incl": round(incl, 5),
                "energiebelasting": round(eb, 5),
                "inkoopvergoeding": round(inkoop, 5),
                "totaal": round(totaal, 5),
                "terug": round(totaal if salderen else incl - verkoop, 5),
                "verkoopvergoeding": 0.0 if salderen else round(verkoop, 5),
                "salderen": salderen,
            })
        t += timedelta(hours=1)
    return uit
