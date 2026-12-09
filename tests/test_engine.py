"""Tests voor de rekenmodule, met verzonnen verbruikscijfers.

De vaste posten worden gecontroleerd tegen de manier waarop Eneco ze op een jaarnota berekent
(dagen x jaarbedrag / dagen in het jaar, per kalenderjaar).
"""
from __future__ import annotations

import importlib.util
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

MAP = Path(__file__).resolve().parents[1] / "custom_components" / "eneco_dashboard"
_spec = importlib.util.spec_from_file_location("eneco_engine", MAP / "engine.py")
engine = importlib.util.module_from_spec(_spec)
sys.modules["eneco_engine"] = engine
_spec.loader.exec_module(engine)

TZ = ZoneInfo("Europe/Amsterdam")
DATA = engine.laad_tarieven(MAP / "tarieven.json")


def tarieven():
    return engine.Tarieven(DATA, "stedin_3x25")


def uur(dag: date, h: int, afname: float, terug: float, markt: float | None = 0.10):
    start = datetime(dag.year, dag.month, dag.day, h, tzinfo=TZ).astimezone(timezone.utc)
    return engine.Uur(start, afname, terug, markt)


def regels(res, sectie, omschrijving):
    for s in res["nota"]["secties"]:
        if s["naam"].startswith(sectie):
            return [r for r in s["regels"] if r["omschrijving"].startswith(omschrijving)]
    raise AssertionError(sectie)


def test_periode_start():
    assert engine.periode_start(date(2026, 12, 1), 19, 5) == date(2026, 5, 19)
    assert engine.periode_start(date(2026, 5, 18), 19, 5) == date(2025, 5, 19)
    assert engine.periode_start(date(2026, 5, 19), 19, 5) == date(2026, 5, 19)
    assert engine.verjaardag(date(2024, 2, 29)) == date(2025, 2, 28)


def test_vaste_posten_volle_periode():
    """Systeembeheer en vermindering per kalenderjaar, zoals op de jaarnota."""
    nu = datetime(2026, 5, 19, tzinfo=TZ)
    res = engine.bereken([], tarieven(), date(2025, 5, 19), nu, TZ)
    sb = regels(res, "Systeembeheer", "Stedin")
    assert [r["aantal"] for r in sb] == [227, 138]
    assert sb[0]["bedrag"] == pytest.approx(294.64, abs=0.005)
    assert sb[1]["bedrag"] == pytest.approx(180.25, abs=0.005)
    verm = regels(res, "Overheidsheffingen", "Vermindering")
    assert verm[0]["aantal"] == pytest.approx(0.622, abs=0.001)   # 227/365
    assert verm[1]["bedrag"] == pytest.approx(-237.80, abs=0.011)  # nota: -237,79
    # vaste leveringskosten vanaf 1-12-2025: 5,58 maand x 7,00
    vast = regels(res, "Leveringskosten", "Vaste leveringskosten")
    assert vast[-1]["aantal"] == pytest.approx(5.581, abs=0.003)
    assert vast[-1]["bedrag"] == pytest.approx(39.07, abs=0.02)


def _maanddata():
    """Verzonnen maandtotalen in één uur per maand (afname, teruglevering)."""
    return {
        date(2025, 12, 10): (500, 5),
        date(2026, 1, 10): (600, 7),
        date(2026, 2, 10): (400, 20),
        date(2026, 3, 10): (140, 110),
        date(2026, 4, 10): (70, 210),
        date(2026, 5, 10): (40, 45),
    }


def test_salderen_oudste_eerst():
    uren = [uur(d, 12, a, t) for d, (a, t) in _maanddata().items()]
    nu = datetime(2026, 5, 19, tzinfo=TZ)
    res = engine.bereken(uren, tarieven(), date(2025, 12, 1), nu, TZ)
    # netto per maand: 495, 593, 380, 30, -140, -5 -> overschot 145 gaat van december af
    inkoop = regels(res, "Leveringskosten", "Inkoopvergoeding")
    assert [(r["van"], r["tot"], r["aantal"], r["tarief"]) for r in inkoop] == [
        ("2025-12-01", "2026-02-01", 350 + 593, 0.02258),
        ("2026-02-01", "2026-05-01", 380 + 30 + 0, 0.01849),
        ("2026-05-01", "2026-05-19", 0, 0.02412),
    ]
    eb = regels(res, "Overheidsheffingen", "Energiebelasting")
    assert [(r["aantal"], r["tarief"]) for r in eb] == [(350, 0.12286), (593 + 380 + 30, 0.11085)]
    assert res["nota"]["netto_teruglevering_kwh"] == 0
    assert not regels(res, "Leveringskosten", "Verkoopvergoeding") or all(
        r["aantal"] == 0 for r in regels(res, "Leveringskosten", "Verkoopvergoeding"))


def test_netto_teruglevering_krijgt_verkoopvergoeding():
    uren = [uur(date(2026, 6, 10), 12, 100, 300), uur(date(2026, 7, 10), 12, 50, 10)]
    nu = datetime(2026, 8, 1, tzinfo=TZ)
    res = engine.bereken(uren, tarieven(), date(2026, 5, 19), nu, TZ)
    assert res["nota"]["netto_teruglevering_kwh"] == 160
    verkoop = regels(res, "Leveringskosten", "Verkoopvergoeding")
    assert verkoop[0]["aantal"] == 160
    eb = regels(res, "Overheidsheffingen", "Energiebelasting")
    assert sum(r["aantal"] for r in eb) == 0


def test_geen_salderen_vanaf_2027():
    uren = [uur(date(2026, 12, 10), 12, 100, 40), uur(date(2027, 1, 10), 12, 100, 40)]
    nu = datetime(2027, 2, 1, tzinfo=TZ)
    res = engine.bereken(uren, tarieven(), date(2026, 5, 19), nu, TZ)
    eb = regels(res, "Overheidsheffingen", "Energiebelasting")
    assert (60, 0.11085) in [(r["aantal"], r["tarief"]) for r in eb]     # 2026: gesaldeerd
    assert (100, 0.1065) in [(r["aantal"], r["tarief"]) for r in eb]     # 2027: alle afname
    verkoop = regels(res, "Leveringskosten", "Verkoopvergoeding")
    assert [(r["aantal"], r["tarief"]) for r in verkoop] == [(40, 0.02159)]
    # dagweergave: in 2027 geen teruggave van energiebelasting meer
    dag = next(d for d in res["dagen"] if d["datum"] == "2027-01-10")
    assert dag["posten"]["energiebelasting"] == pytest.approx(100 * 0.1065)
    assert dag["posten"]["verkoopvergoeding"] == pytest.approx(40 * 0.02159)


def test_marktprijs_incl_btw_en_negatief():
    uren = [uur(date(2026, 6, 1), 10, 2, 0, markt=-0.05), uur(date(2026, 6, 1), 13, 0, 3, markt=0.10)]
    nu = datetime(2026, 6, 2, tzinfo=TZ)
    res = engine.bereken(uren, tarieven(), date(2026, 5, 19), nu, TZ)
    dag = next(d for d in res["dagen"] if d["datum"] == "2026-06-01")
    assert dag["posten"]["levering"] == pytest.approx(2 * -0.05 * 1.21)
    assert dag["posten"]["teruglevering"] == pytest.approx(-3 * 0.10 * 1.21)


def test_zomertijd_dag_met_25_uur():
    dag = date(2026, 10, 25)
    start = datetime(2026, 10, 24, 22, tzinfo=timezone.utc)  # 00:00 lokaal
    uren = [engine.Uur(start + timedelta(hours=i), 1, 0, 0.1) for i in range(25)]
    nu = datetime(2026, 10, 26, tzinfo=TZ)
    res = engine.bereken(uren, tarieven(), date(2026, 5, 19), nu, TZ)
    d = next(x for x in res["dagen"] if x["datum"] == dag.isoformat())
    assert d["uren"] == 25 and d["afname"] == 25


def test_termijnen_en_resultaat():
    nu = datetime(2026, 12, 1, 12, tzinfo=TZ)
    res = engine.bereken([], tarieven(), date(2026, 5, 19), nu, TZ, termijnbedrag=70)
    assert res["termijnen"]["aantal"] == 7          # juni t/m december
    assert res["termijnen"]["betaald"] == 490
    assert res["resultaat"] == pytest.approx(490 - res["nota"]["totaal"])


def test_lopende_dag_telt_naar_rato():
    nu = datetime(2026, 6, 1, 12, tzinfo=TZ)
    res = engine.bereken([], tarieven(), date(2026, 5, 19), nu, TZ)
    vandaag = res["dagen"][-1]
    assert vandaag["datum"] == "2026-06-01" and vandaag["deel"] == pytest.approx(0.5)
    assert vandaag["posten"]["systeembeheer"] == pytest.approx(476.76 / 365 / 2, abs=1e-4)


def test_som_dagen_en_nota_sluiten_aan():
    uren = []
    d = date(2026, 5, 19)
    while d < date(2026, 8, 1):
        for h in range(24):
            uren.append(uur(d, h, 0.4, 0.3 if 10 <= h < 16 else 0.0, markt=0.08 + h / 100))
        d += timedelta(days=1)
    nu = datetime(2026, 8, 1, tzinfo=TZ)
    res = engine.bereken(uren, tarieven(), date(2026, 5, 19), nu, TZ)
    # alleen afronding (hele kWh, 5 decimalen) mag het verschil maken
    assert abs(res["nota"]["correctie"]) < 1.0
    assert res["kwaliteit"]["dagen_zonder_data"] == []
    assert res["kwaliteit"]["ontbrekende_tarieven"] == []


def test_aanvulling_tarieven():
    extra = {"eneco_dynamisch": {"inkoopvergoeding": [{"vanaf": "2027-04-01", "tarief": 0.01}]}}
    t = engine.Tarieven(engine.voeg_samen(DATA, extra), "stedin_3x25")
    assert t.inkoop(date(2027, 3, 31)) == 0.00611
    assert t.inkoop(date(2027, 4, 1)) == 0.01
    eigen = engine.Tarieven(DATA, "stedin_3x25", eigen_systeembeheer={2026: 365.0})
    assert eigen.systeembeheer_jaar(2026) == 365.0


# --------------------------------------------------------------------------- HappyPower

ZONDAG = [{"vanaf": "2026-03-30", "dag": 6, "start": "01:00", "eind": "02:30"}]


def test_happypower_maanden_op_nota():
    # nota rond 19 mei: t/m april; de vorige nota eindigde ook bij april
    assert engine.happypower_maanden(date(2026, 5, 19)) == (date(2026, 5, 1), date(2027, 4, 1))
    # nota vóór de 15e: t/m twee maanden ervoor
    assert engine.happypower_maanden(date(2026, 3, 1)) == (date(2026, 2, 1), date(2027, 1, 1))


def test_happypower_momenten_wekelijks_en_wissel():
    schemas = ZONDAG + [{"vanaf": "2026-06-15", "dag": 2, "start": "23:30", "eind": "00:30"}]
    m = engine.happypower_momenten(schemas, date(2026, 6, 1), date(2026, 6, 30), TZ)
    starts = [x[0].strftime("%a %d %H:%M") for x in m]
    assert starts == ["Sun 07 01:00", "Sun 14 01:00", "Wed 17 23:30", "Wed 24 23:30"]
    assert all(x[2] == (1.5 if i < 2 else 1.0) for i, x in enumerate(m))
    assert m[2][1] == datetime(2026, 6, 18, 0, 30, tzinfo=TZ)   # over middernacht


def test_happypower_korting_plafond_en_maandtarief():
    # juni: 10 kWh afname tegen 0,10 markt -> tarief 0,10 x 1,21 + 0,02412 = 0,14512
    uren = [uur(date(2026, 6, 3), 12, 10, 0, markt=0.10)]
    momenten = [
        {"start": datetime(2026, 6, 7, 1, tzinfo=TZ), "eind": datetime(2026, 6, 7, 2, 30, tzinfo=TZ), "duur": 1.5, "kwh": 5.0, "bron": "kwartier"},
        {"start": datetime(2026, 6, 14, 1, tzinfo=TZ), "eind": datetime(2026, 6, 14, 2, 30, tzinfo=TZ), "duur": 1.5, "kwh": 1.2, "bron": "schatting"},
        {"start": datetime(2026, 6, 21, 1, tzinfo=TZ), "eind": datetime(2026, 6, 21, 2, 30, tzinfo=TZ), "duur": 1.5, "kwh": 0.0, "bron": "kwartier"},
    ]
    nu = datetime(2026, 7, 1, tzinfo=TZ)
    hp = engine.bereken_happypower(momenten, uren, tarieven(), date(2026, 5, 19), nu, TZ)
    juni = hp["per_maand"][0]
    assert juni["tarief"] == pytest.approx(0.14512)
    assert juni["kwh_korting"] == pytest.approx(3.75 + 1.2)        # eerste moment afgetopt op 3,75
    assert juni["korting"] == pytest.approx(round(4.95 * 0.14512, 2))
    assert (hp["momenten"], hp["gebruikt"], hp["uren"], hp["schattingen"]) == (3, 2, 3.0, 1)


def test_happypower_op_nota_en_resultaat():
    uren = [uur(date(2026, 6, 3), 12, 10, 0, markt=0.10)]
    momenten = [{"start": datetime(2026, 6, 7, 1, tzinfo=TZ), "eind": datetime(2026, 6, 7, 2, 30, tzinfo=TZ),
                 "duur": 1.5, "kwh": 4.0, "bron": "kwartier"}]
    nu = datetime(2026, 7, 1, tzinfo=TZ)
    t = tarieven()
    zonder = engine.bereken(uren, t, date(2026, 5, 19), nu, TZ, termijnbedrag=70)
    hp = engine.bereken_happypower(momenten, uren, t, date(2026, 5, 19), nu, TZ)
    met = engine.bereken(uren, t, date(2026, 5, 19), nu, TZ, termijnbedrag=70, happypower=hp)
    korting = round(3.75 * 0.14512, 2)
    assert met["nota"]["totaal"] == pytest.approx(zonder["nota"]["totaal"] - korting)
    assert met["resultaat"] == pytest.approx(zonder["resultaat"] + korting)
    assert met["nota"]["correctie"] == pytest.approx(zonder["nota"]["correctie"])
    assert regels(met, "Bijzondere kortingen", "Korting HappyPower")[0]["bedrag"] == pytest.approx(-korting)


def test_happypower_buiten_notamaanden_telt_niet():
    momenten = [{"start": datetime(2026, 4, 26, 1, tzinfo=TZ), "eind": datetime(2026, 4, 26, 2, 30, tzinfo=TZ),
                 "duur": 1.5, "kwh": 3.0, "bron": "uur"}]
    hp = engine.bereken_happypower(momenten, [], tarieven(), date(2026, 5, 19), datetime(2026, 7, 1, tzinfo=TZ), TZ)
    assert hp["momenten"] == 0 and hp["korting"] == 0


def test_happypower_plafond_per_klokuur():
    """Segmenten per klokuur (schattingen, oudere waarden): plafond per segment, niet over het hele moment."""
    uren = [uur(date(2026, 6, 3), 12, 10, 0, markt=0.10)]
    momenten = [{"start": datetime(2026, 6, d, 1, tzinfo=TZ), "eind": datetime(2026, 6, d, 2, 30, tzinfo=TZ), "duur": 1.5,
                 "kwh": 2.9, "segmenten": [{"uren": 1.0, "kwh": 2.8}, {"uren": 0.5, "kwh": 0.1}], "bron": "kwartier"}
                for d in (7, 14, 21, 28)]
    hp = engine.bereken_happypower(momenten, uren, tarieven(), date(2026, 5, 19), datetime(2026, 7, 1, tzinfo=TZ), TZ)
    # per moment 2,5 (afgetopt) + 0,1 = 2,6; met een plafond over het moment zou het 2,9 zijn
    assert hp["kwh_korting"] == pytest.approx(4 * 2.6)
    # ook het halve uur heeft een eigen plafond (2,5 x 0,5)
    veel = [{**momenten[0], "segmenten": [{"uren": 1.0, "kwh": 1.0}, {"uren": 0.5, "kwh": 2.0}]}]
    hp = engine.bereken_happypower(veel, uren, tarieven(), date(2026, 5, 19), datetime(2026, 7, 1, tzinfo=TZ), TZ)
    assert hp["kwh_korting"] == pytest.approx(1.0 + 1.25)


# --------------------------------------------------------------------------- marktprijzen


def test_marktprijzen_opbouw_en_terugleverprijs():
    t = tarieven()
    dec = engine.marktprijzen(lambda _: 0.10, date(2026, 12, 4), t, TZ)
    assert len(dec) == 24 and dec[0]["uur"] == "00" and dec[0]["start"].startswith("2026-12-04T00:00")
    assert dec[5]["markt_incl"] == pytest.approx(0.121)
    assert dec[5]["totaal"] == pytest.approx(0.121 + 0.0189 + 0.11085)
    assert dec[5]["terug"] == dec[5]["totaal"]                       # salderen: zelfde uurtarief
    jan = engine.marktprijzen(lambda _: 0.10, date(2027, 1, 4), t, TZ)
    assert jan[5]["totaal"] == pytest.approx(0.121 + 0.00611 + 0.1065)
    assert jan[5]["terug"] == pytest.approx(0.121 - 0.02159)         # geen salderen meer
    assert dec[5]["salderen"] is True and dec[5]["verkoopvergoeding"] == 0
    assert jan[5]["salderen"] is False and jan[5]["verkoopvergoeding"] == pytest.approx(0.02159)


def test_marktprijzen_zomertijd_en_ontbrekend():
    t = tarieven()
    okt = engine.marktprijzen(lambda _: 0.10, date(2026, 10, 25), t, TZ)
    assert len(okt) == 25 and [u["uur"] for u in okt].count("02") == 2
    assert engine.marktprijzen(lambda _: None, date(2026, 12, 5), t, TZ) == []


def test_happypower_momenten_uit_agenda_na_vast_moment():
    schemas = [{"vanaf": "2026-03-30", "dag": 6, "start": "01:00", "eind": "02:30"},
               {"vanaf": "2026-12-07", "agenda": True}]
    agenda = [
        (datetime(2026, 12, 6, 1, 16, tzinfo=TZ), datetime(2026, 12, 6, 2, 30, tzinfo=TZ)),   # vóór de wissel: telt niet
        (datetime(2026, 12, 13, 1, 0, tzinfo=TZ), datetime(2026, 12, 13, 2, 30, tzinfo=TZ)),
        (datetime(2026, 12, 14, 2, 0, tzinfo=TZ), datetime(2026, 12, 14, 3, 30, tzinfo=TZ)),
    ]
    uit = engine.happypower_momenten(schemas, date(2026, 11, 29), date(2026, 12, 20), TZ, agenda)
    assert [(s0.strftime("%a %d %H:%M"), duur) for s0, _, duur in uit] == [
        ("Sun 29 01:00", 1.5), ("Sun 06 01:00", 1.5), ("Sun 13 01:00", 1.5), ("Mon 14 02:00", 1.5)]
    # zonder agenda-afspraken geen momenten na de wissel
    assert len(engine.happypower_momenten(schemas, date(2026, 12, 7), date(2026, 12, 20), TZ)) == 0


def test_happypower_plafond_per_kwartier_in_engine():
    momenten = [{"start": datetime(2026, 6, 7, 1, tzinfo=TZ), "eind": datetime(2026, 6, 7, 2, 30, tzinfo=TZ), "duur": 1.5,
                 "kwh": 3.6, "segmenten": [{"uren": 0.25, "kwh": k} for k in (0.9, 0.3, 0.9, 0.3, 0.9, 0.3)],
                 "bron": "kwartier"}]
    uren = [uur(date(2026, 6, 3), 12, 10, 0, markt=0.10)]
    hp = engine.bereken_happypower(momenten, uren, tarieven(), date(2026, 5, 19), datetime(2026, 6, 15, tzinfo=TZ), TZ)
    assert hp["kwh_korting"] == pytest.approx(3 * 0.625 + 3 * 0.3)
