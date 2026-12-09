"""HappyPower in een echte Home Assistant-omgeving: kwartierdata, schatting, plafond, maandtarief."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory

from homeassistant.components.recorder import Recorder, get_instance
from homeassistant.components.recorder.db_schema import StatisticsShortTerm
from homeassistant.components.recorder.models import StatisticData, StatisticMetaData
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.components.recorder.tasks import ImportStatisticsTask
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

from custom_components.eneco_dashboard.config_flow import hp_geschiedenis
from custom_components.eneco_dashboard.coordinator import agenda_momenten

DOMAIN = "eneco_dashboard"
AFNAME = "sensor.p1_afname"
TZ = dt_util.get_default_time_zone


@pytest.fixture(autouse=True)
def _aan(recorder_mock, enable_custom_integrations, hass):
    for comp in ("frontend", "http", "panel_custom", "websocket_api"):
        hass.config.components.add(comp)
    with patch("custom_components.eneco_dashboard.panel_custom.async_register_panel", AsyncMock()), \
         patch("custom_components.eneco_dashboard.websocket_api.async_register_command"):
        hass.http = AsyncMock()
        yield


def _meta() -> StatisticMetaData:
    return StatisticMetaData(has_mean=False, has_sum=True, name=None, source="recorder", statistic_id=AFNAME,
                             unit_of_measurement="kWh", unit_class="energy", mean_type=0)


def test_geschiedenis_bij_wisselen_van_moment():
    oud = {"happypower": True, "happypower_vanaf": "2026-03-30", "happypower_dag": 6,
           "happypower_start": "01:00:00", "happypower_eind": "02:30:00"}
    nieuw = {**oud, "happypower_dag": 5, "happypower_start": "13:00:00", "happypower_eind": "14:30:00"}
    uit = hp_geschiedenis(oud, nieuw, "2026-12-02")
    assert uit["happypower_eerder"] == [{"vanaf": "2026-03-30", "dag": 6, "start": "01:00", "eind": "02:30"}]
    assert uit["happypower_vanaf"] == "2026-12-02"
    assert hp_geschiedenis(oud, dict(oud), "2026-12-02").get("happypower_eerder") is None


async def test_happypower_kwartier_schatting_en_korting(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    tz = dt_util.get_default_time_zone()
    freezer.move_to("2026-06-15T10:00:00+02:00")

    async def nordpool(call: ServiceCall):
        dag = datetime.fromisoformat(call.data["date"]).date()
        begin = datetime(dag.year, dag.month, dag.day, tzinfo=tz).astimezone(timezone.utc)
        return {"NL": [{"start": (begin + timedelta(hours=h)).isoformat(), "price": 100.0} for h in range(25)]}
    hass.services.async_register("nordpool", "get_price_indices_for_date", nordpool, supports_response=SupportsResponse.ONLY)

    # uurdata vanaf 30 april 23:00: 0,5 kWh/uur, op zondag 01-03 uur 3 kWh/uur (batterijen laden)
    stats, som = [], 1000.0
    t = datetime(2026, 4, 30, 21, tzinfo=timezone.utc)
    while t < datetime(2026, 6, 15, 7, tzinfo=timezone.utc):
        lokaal = t.astimezone(tz)
        som += 3.0 if lokaal.weekday() == 6 and lokaal.hour in (1, 2) else 0.5
        stats.append(StatisticData(start=t, state=som, sum=som))
        t += timedelta(hours=1)
    async_import_statistics(hass, _meta(), stats)

    # kwartierdata van zondag 14 juni 00:55-02:30: 0,15 kWh per 5 minuten -> 2,7 kWh in het moment;
    # de uurdata (3 kWh in 01-02 en 02-03) geeft een schatting van 2,5 + 1,25 = 3,75 kWh met korting
    kort, som5 = [], 5000.0
    t = datetime(2026, 6, 14, 1, tzinfo=tz).astimezone(timezone.utc) - timedelta(minutes=5)
    while t < datetime(2026, 6, 14, 2, 30, tzinfo=tz).astimezone(timezone.utc):
        som5 += 0.15
        kort.append(StatisticData(start=t, state=som5, sum=som5))
        t += timedelta(minutes=5)
    get_instance(hass).queue_task(ImportStatisticsTask(_meta(), kort, StatisticsShortTerm))
    await async_wait_recording_done(hass)

    entry = MockConfigEntry(domain=DOMAIN, data={
        "afname_sensoren": [AFNAME], "teruglever_sensoren": [], "nordpool_entry": "np1", "gebied": "NL",
        "afrekendag": 19, "afrekenmaand": 5, "termijnbedrag": 70, "systeembeheerder": "stedin_3x25",
    }, options={"happypower": True, "happypower_vanaf": "2026-03-30", "happypower_dag": 6,
                "happypower_start": "01:00:00", "happypower_eind": "02:30:00", "happypower_max_per_uur": 2.5})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    hp = entry.runtime_data.data["happypower"]
    assert hp["nota_maanden"] == {"van": "2026-05-01", "tot": "2027-04-01"}
    mei, juni = hp["per_maand"]
    assert mei["momenten"] == 5 and mei["kwh_korting"] == pytest.approx(5 * 3.75)   # schatting 4,5 kWh -> plafond
    assert mei["tarief"] == pytest.approx(0.14512)
    juni_momenten = [m for m in hp["laatste_momenten"] if m["start"].startswith("2026-06-1")]
    assert juni_momenten[-1]["bron"] == "kwartier" and juni_momenten[-1]["kwh"] == pytest.approx(2.7)
    # 0,15 kWh per 5 min: 1,8 kWh in 01-02 (onder 2,5) en 0,9 kWh in 02-02:30 (onder 1,25)
    assert juni["kwh_korting"] == pytest.approx(3.75 + 2.7)
    assert hp["korting"] == pytest.approx(round(18.75 * 0.14512, 2) + round(6.45 * 0.14512, 2))
    assert hp["uren"] == pytest.approx(7 * 1.5)

    data = entry.runtime_data.data
    assert data["nota"]["secties"][-1]["naam"] == "Bijzondere kortingen"
    assert float(hass.states.get("sensor.eneco_dashboard_happypower_korting").state) == pytest.approx(hp["korting"])
    assert float(hass.states.get("sensor.eneco_dashboard_happypower_uren").state) == pytest.approx(10.5)

    # de kwartierwaarde is bewaard: ook als HA de 5-minutenstatistieken opruimt blijft hij staan
    with patch("custom_components.eneco_dashboard.coordinator.statistics_during_period",
               wraps=__import__("homeassistant.components.recorder.statistics", fromlist=["x"]).statistics_during_period) as spy:
        await entry.runtime_data.async_refresh()
        vijfmin = [c for c in spy.call_args_list if c.args[5] == "5minute" and c.args[2].astimezone(tz).day == 14]
    assert vijfmin == []
    assert entry.runtime_data.data["happypower"]["korting"] == pytest.approx(hp["korting"])


def test_geschiedenis_bij_overstap_naar_agenda_en_terug():
    oud = {"happypower": True, "happypower_vanaf": "2026-03-30", "happypower_dag": 6,
           "happypower_start": "01:00:00", "happypower_eind": "02:30:00"}
    agenda = {**oud, "happypower_dag": "agenda", "happypower_agenda": "calendar.hp"}
    uit = hp_geschiedenis(oud, agenda, "2026-12-07")
    assert uit["happypower_eerder"] == [{"vanaf": "2026-03-30", "dag": 6, "start": "01:00", "eind": "02:30"}]
    assert uit["happypower_vanaf"] == "2026-12-07"
    # weer een vast moment kiezen: de agenda-periode blijft bewaard
    vast = {**uit, "happypower_dag": 0, "happypower_start": "02:00:00", "happypower_eind": "03:30:00",
            "happypower_vanaf": "2027-02-01"}
    terug = hp_geschiedenis(uit, vast, "2027-01-20")
    assert terug["happypower_eerder"][-1] == {"vanaf": "2026-12-07", "agenda": True}
    assert terug["happypower_vanaf"] == "2027-02-01"


def test_agenda_momenten_filtert_op_titel():
    antwoord = {"calendar.hp": {"events": [
        {"start": "2026-12-13T01:00:00+01:00", "end": "2026-12-13T02:30:00+01:00", "summary": "HAPPYPOWER"},
        {"start": "2026-12-14T02:00:00+01:00", "end": "2026-12-14T03:30:00+01:00", "summary": "Eneco HappyPower"},
        {"start": "2026-12-14T02:00:00+01:00", "end": "2026-12-14T03:30:00+01:00", "summary": "HappyPower"},  # dubbel
        {"start": "2026-12-04T02:45:00+01:00", "end": "2026-12-04T02:50:00+01:00", "summary": "PIB_LAAG"},
        {"start": "2026-12-20", "end": "2026-12-21", "summary": "HappyPower hele dag"},
    ]}}
    uit = agenda_momenten(antwoord, "happypower")
    assert [(a.isoformat(), b.isoformat()) for a, b in uit] == [
        ("2026-12-13T01:00:00+01:00", "2026-12-13T02:30:00+01:00"),
        ("2026-12-14T02:00:00+01:00", "2026-12-14T03:30:00+01:00")]


async def test_happypower_uit_agenda(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    tz = dt_util.get_default_time_zone()
    freezer.move_to("2026-06-15T10:00:00+02:00")

    async def nordpool(call: ServiceCall):
        dag = datetime.fromisoformat(call.data["date"]).date()
        begin = datetime(dag.year, dag.month, dag.day, tzinfo=tz).astimezone(timezone.utc)
        return {"NL": [{"start": (begin + timedelta(hours=h)).isoformat(), "price": 100.0} for h in range(25)]}
    hass.services.async_register("nordpool", "get_price_indices_for_date", nordpool, supports_response=SupportsResponse.ONLY)

    afspraken = [("2026-06-08T02:00:00+02:00", "2026-06-08T03:30:00+02:00", "HAPPYPOWER"),
                 ("2026-06-15T02:00:00+02:00", "2026-06-15T03:30:00+02:00", "HAPPYPOWER"),
                 ("2026-06-22T02:00:00+02:00", "2026-06-22T03:30:00+02:00", "HAPPYPOWER"),
                 ("2026-06-10T03:00:00+02:00", "2026-06-10T03:05:00+02:00", "PIB_LAAG")]
    storing = {"aan": False}

    async def agenda(call: ServiceCall):
        if storing["aan"]:
            raise RuntimeError("agenda niet bereikbaar")
        return {call.data["entity_id"][0]: {"events": [{"start": a, "end": b, "summary": t} for a, b, t in afspraken]}}
    hass.services.async_register("calendar", "get_events", agenda, supports_response=SupportsResponse.ONLY)

    stats, som = [], 1000.0
    t = datetime(2026, 4, 30, 21, tzinfo=timezone.utc)
    while t < datetime(2026, 6, 15, 7, tzinfo=timezone.utc):
        som += 0.5
        stats.append(StatisticData(start=t, state=som, sum=som))
        t += timedelta(hours=1)
    async_import_statistics(hass, _meta(), stats)
    await async_wait_recording_done(hass)

    entry = MockConfigEntry(domain=DOMAIN, data={
        "afname_sensoren": [AFNAME], "teruglever_sensoren": [], "nordpool_entry": "np1", "gebied": "NL",
        "afrekendag": 19, "afrekenmaand": 5, "termijnbedrag": 70, "systeembeheerder": "stedin_3x25",
    }, options={"happypower": True, "happypower_vanaf": "2026-06-08", "happypower_dag": "agenda",
                "happypower_agenda": "calendar.hp", "happypower_agenda_tekst": "HappyPower",
                "happypower_eerder": [{"vanaf": "2026-03-30", "dag": 6, "start": "01:00", "eind": "02:30"}],
                "happypower_max_per_uur": 2.5})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    hp = entry.runtime_data.data["happypower"]
    mei, juni = hp["per_maand"]
    assert mei["momenten"] == 5                       # zondagen 3 t/m 31 mei, vast moment
    starts = [m["start"][:16] for m in hp["laatste_momenten"] if m["start"].startswith("2026-06")]
    assert starts == ["2026-06-07T01:00", "2026-06-08T02:00", "2026-06-15T02:00"]   # niet zondag 14 juni
    assert hp["bron"] == "agenda" and hp["agenda"] == "calendar.hp" and hp["agenda_fout"] is None
    assert hp["volgende"]["start"].startswith("2026-06-22T02:00")
    uren = hp["uren"]

    # agenda even niet bereikbaar: voorbije momenten blijven staan
    storing["aan"] = True
    await entry.runtime_data.async_refresh()
    hp2 = entry.runtime_data.data["happypower"]
    assert hp2["agenda_fout"] == "niet_bereikbaar" and hp2["uren"] == pytest.approx(uren)


async def test_happypower_plafond_per_kwartier(hass: HomeAssistant, freezer: FrozenDateTimeFactory, hass_storage) -> None:
    """Eneco toetst 0,625 kWh per klokkwartier; oudere waarden per klokuur blijven staan als de 5-minutendata weg is."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    tz = dt_util.get_default_time_zone()
    freezer.move_to("2026-06-15T10:00:00+02:00")

    async def nordpool(call: ServiceCall):
        dag = datetime.fromisoformat(call.data["date"]).date()
        begin = datetime(dag.year, dag.month, dag.day, tzinfo=tz).astimezone(timezone.utc)
        return {"NL": [{"start": (begin + timedelta(hours=h)).isoformat(), "price": 100.0} for h in range(25)]}
    hass.services.async_register("nordpool", "get_price_indices_for_date", nordpool, supports_response=SupportsResponse.ONLY)

    stats, som = [], 1000.0
    t = datetime(2026, 4, 30, 21, tzinfo=timezone.utc)
    while t < datetime(2026, 6, 15, 7, tzinfo=timezone.utc):
        som += 0.5
        stats.append(StatisticData(start=t, state=som, sum=som))
        t += timedelta(hours=1)
    async_import_statistics(hass, _meta(), stats)

    # zondag 14 juni 01:00-02:30: kwartieren afwisselend 0,9 en 0,3 kWh (0,3 en 0,1 per 5 minuten).
    # Per klokuur 2,4 en 1,2 kWh: onder 2,5 en 1,25, dus per uur zou alles (3,6) meetellen.
    # Per kwartier: 3 x 0,625 + 3 x 0,3 = 2,775 kWh.
    kort, som5 = [], 5000.0
    t = datetime(2026, 6, 14, 1, tzinfo=tz).astimezone(timezone.utc) - timedelta(minutes=5)
    kort.append(StatisticData(start=t, state=som5, sum=som5))
    for i in range(18):
        t += timedelta(minutes=5)
        som5 += 0.3 if (i // 3) % 2 == 0 else 0.1
        kort.append(StatisticData(start=t, state=som5, sum=som5))
    get_instance(hass).queue_task(ImportStatisticsTask(_meta(), kort, StatisticsShortTerm))
    await async_wait_recording_done(hass)

    # bewaard door een oudere versie, per klokuur: 14 juni (5-minutendata nog aanwezig) en 7 juni (opgeruimd)
    oud = {"kwh": 3.6, "segmenten": [{"uren": 1.0, "kwh": 2.4}, {"uren": 0.5, "kwh": 1.2}]}
    hass_storage["eneco_dashboard.happypower"] = {"version": 1, "minor_version": 1, "key": "eneco_dashboard.happypower", "data": {
        "2026-06-13T23:00:00+00:00": oud,
        "2026-06-06T23:00:00+00:00": {"kwh": 3.0, "segmenten": [{"uren": 1.0, "kwh": 2.6}, {"uren": 0.5, "kwh": 0.4}]},
    }}

    entry = MockConfigEntry(domain=DOMAIN, data={
        "afname_sensoren": [AFNAME], "teruglever_sensoren": [], "nordpool_entry": "np1", "gebied": "NL",
        "afrekendag": 19, "afrekenmaand": 5, "termijnbedrag": 70, "systeembeheerder": "stedin_3x25",
    }, options={"happypower": True, "happypower_vanaf": "2026-03-30", "happypower_dag": 6,
                "happypower_start": "01:00:00", "happypower_eind": "02:30:00", "happypower_max_per_uur": 2.5})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    momenten = {m["start"][:10]: m for m in entry.runtime_data.data["happypower"]["laatste_momenten"]}
    veertien = momenten["2026-06-14"]
    assert veertien["bron"] == "kwartier"
    assert veertien["kwh"] == pytest.approx(3.6) and veertien["kwh_korting"] == pytest.approx(2.775)
    zeven = momenten["2026-06-07"]
    assert zeven["bron"] == "klokuur" and zeven["kwh_korting"] == pytest.approx(2.5 + 0.4)
    assert entry.runtime_data.data["happypower"]["per_klokuur"] >= 1

    # 14 juni is opnieuw bewaard, nu per kwartier
    bewaard = entry.runtime_data._hp_cache["2026-06-13T23:00:00+00:00"]
    assert bewaard["blok"] == 15 and len(bewaard["segmenten"]) == 6
    assert [s["kwh"] for s in bewaard["segmenten"]] == pytest.approx([0.9, 0.3, 0.9, 0.3, 0.9, 0.3])
