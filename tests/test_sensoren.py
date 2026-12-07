"""Prijs-, tarief- en HappyPower-entiteiten: waarden en het zelf wisselen op het hele uur."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory

from homeassistant.components.recorder.models import StatisticData, StatisticMetaData
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

DOMAIN = "eneco_dashboard"
AFNAME = "sensor.p1_afname"
BTW, INKOOP, EB, VERKOOP = 1.21, 0.02412, 0.11085, 0.02412   # juni 2026


@pytest.fixture(autouse=True)
def _aan(recorder_mock, enable_custom_integrations, hass):
    for comp in ("frontend", "http", "panel_custom", "websocket_api"):
        hass.config.components.add(comp)
    with patch("custom_components.eneco_dashboard.panel_custom.async_register_panel", AsyncMock()), \
         patch("custom_components.eneco_dashboard.websocket_api.async_register_command"):
        hass.http = AsyncMock()
        yield


def _prijs(h: int) -> float:
    """Marktprijs excl. btw in EUR/MWh: oplopend over de dag, piek om 18 uur."""
    return 50.0 + 10.0 * h - (80.0 if h > 18 else 0.0)


def _allin(h: int) -> float:
    return round(_prijs(h) / 1000 * BTW + INKOOP + EB, 5)


async def _opzetten(hass: HomeAssistant, freezer: FrozenDateTimeFactory, opties: dict) -> MockConfigEntry:
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    tz = dt_util.get_default_time_zone()
    freezer.move_to("2026-06-03T10:30:00+02:00")

    async def nordpool(call: ServiceCall):
        dag = datetime.fromisoformat(call.data["date"]).date()
        begin = datetime(dag.year, dag.month, dag.day, tzinfo=tz).astimezone(timezone.utc)
        return {"NL": [{"start": (begin + timedelta(hours=h)).isoformat(), "price": _prijs(h)} for h in range(24)]}
    hass.services.async_register("nordpool", "get_price_indices_for_date", nordpool, supports_response=SupportsResponse.ONLY)

    meta = StatisticMetaData(has_mean=False, has_sum=True, name=None, source="recorder", statistic_id=AFNAME,
                             unit_of_measurement="kWh", unit_class="energy", mean_type=0)
    t, som, stats = datetime(2026, 5, 18, 21, tzinfo=timezone.utc), 0.0, []
    while t < datetime(2026, 6, 3, 8, tzinfo=timezone.utc):
        som += 0.5
        stats.append(StatisticData(start=t, state=som, sum=som))
        t += timedelta(hours=1)
    async_import_statistics(hass, meta, stats)
    await async_wait_recording_done(hass)

    entry = MockConfigEntry(domain=DOMAIN, data={
        "afname_sensoren": [AFNAME], "teruglever_sensoren": [], "nordpool_entry": "np1", "gebied": "NL",
        "afrekendag": 19, "afrekenmaand": 5, "termijnbedrag": 70, "systeembeheerder": "stedin_3x25",
    }, options=opties)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _vers(hass: HomeAssistant, freezer: FrozenDateTimeFactory, entry: MockConfigEntry, tijd: str) -> None:
    """Coordinator-ronde op ``tijd``: de volgende ronde is dan pas een kwartier later."""
    freezer.move_to(tijd)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


async def _naar(hass: HomeAssistant, freezer: FrozenDateTimeFactory, tijd: str) -> None:
    freezer.move_to(tijd)
    async_fire_time_changed(hass, dt_util.parse_datetime(tijd))
    await hass.async_block_till_done()


async def test_prijzen_tarieven_en_uurwissel(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    entry = await _opzetten(hass, freezer, {})

    afname = hass.states.get("sensor.eneco_dashboard_prijs_afname")
    assert float(afname.state) == pytest.approx(_allin(10))
    assert afname.attributes["unit_of_measurement"] == "EUR/kWh"
    assert afname.attributes["state_class"] == "measurement"
    assert afname.attributes["markt"] == pytest.approx(_prijs(10) / 1000)
    assert afname.attributes["btw"] == pytest.approx(round(_prijs(10) / 1000 * 0.21, 5))
    assert afname.attributes["energiebelasting"] == pytest.approx(EB)
    assert afname.attributes["inkoopvergoeding"] == pytest.approx(INKOOP)
    assert afname.attributes["salderen"] is True
    assert len(afname.attributes["vandaag"]) == 24 and afname.attributes["morgen"] == []
    assert afname.attributes["vandaag"][18] == {"start": "2026-06-03T18:00:00+02:00", "prijs": _allin(18)}

    # salderen: teruglevering krijgt hetzelfde uurtarief
    terug = hass.states.get("sensor.eneco_dashboard_prijs_teruglevering")
    assert float(terug.state) == pytest.approx(_allin(10))

    laag = hass.states.get("sensor.eneco_dashboard_laagste_prijs")
    hoog = hass.states.get("sensor.eneco_dashboard_hoogste_prijs")
    assert float(laag.state) == pytest.approx(_allin(0)) and laag.attributes["start"] == "2026-06-03T00:00:00+02:00"
    assert float(hoog.state) == pytest.approx(_allin(18))
    assert hoog.attributes["eind"] == "2026-06-03T19:00:00+02:00"

    assert float(hass.states.get("sensor.eneco_dashboard_inkoopvergoeding").state) == pytest.approx(INKOOP)
    assert float(hass.states.get("sensor.eneco_dashboard_verkoopvergoeding").state) == pytest.approx(VERKOOP)
    assert float(hass.states.get("sensor.eneco_dashboard_energiebelasting").state) == pytest.approx(EB)
    assert float(hass.states.get("sensor.eneco_dashboard_btw_procent").state) == pytest.approx(21.0)

    compleet = hass.states.get("binary_sensor.eneco_dashboard_tarieven_compleet")
    assert compleet.state == "off" and compleet.attributes["ontbrekende_tarieven"] == []
    assert compleet.attributes["device_class"] == "problem"
    assert hass.states.get("binary_sensor.eneco_dashboard_prijzen_morgen").state == "off"
    assert hass.states.get("binary_sensor.eneco_dashboard_happypower_actief").state == "off"
    assert hass.states.get("sensor.eneco_dashboard_happypower_volgende").state == "unknown"

    # op het hele uur wisselt de prijs zonder ronde van de coordinator
    await _vers(hass, freezer, entry, "2026-06-03T10:59:00+02:00")
    with patch.object(entry.runtime_data, "_async_update_data", side_effect=AssertionError("geen ronde")):
        await _naar(hass, freezer, "2026-06-03T11:00:00+02:00")
        assert float(hass.states.get("sensor.eneco_dashboard_prijs_afname").state) == pytest.approx(_allin(11))

    # vanaf 14 uur zijn de prijzen van morgen er
    freezer.move_to("2026-06-03T14:00:00+02:00")
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.eneco_dashboard_prijzen_morgen").state == "on"
    assert len(hass.states.get("sensor.eneco_dashboard_prijs_afname").attributes["morgen"]) == 24

    # na middernacht: morgen is vandaag geworden, ook vóór de volgende ronde
    await _vers(hass, freezer, entry, "2026-06-03T23:59:00+02:00")
    with patch.object(entry.runtime_data, "_async_update_data", side_effect=AssertionError("geen ronde")):
        await _naar(hass, freezer, "2026-06-04T00:00:00+02:00")
        assert hass.states.get("binary_sensor.eneco_dashboard_prijzen_morgen").state == "off"
        afname = hass.states.get("sensor.eneco_dashboard_prijs_afname")
        assert float(afname.state) == pytest.approx(_allin(0))
        assert afname.attributes["vandaag"][0]["start"] == "2026-06-04T00:00:00+02:00"
        assert hass.states.get("sensor.eneco_dashboard_laagste_prijs").attributes["start"] == "2026-06-04T00:00:00+02:00"


async def test_lijsten_niet_in_database():
    from custom_components.eneco_dashboard.sensor import PrijsSensor
    assert {"vandaag", "morgen"} <= PrijsSensor._unrecorded_attributes


async def test_happypower_actief_en_volgende(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    # woensdag 11:15-12:45: begint en eindigt niet op het hele uur
    entry = await _opzetten(hass, freezer, {
        "happypower": True, "happypower_vanaf": "2026-05-01", "happypower_dag": 2,
        "happypower_start": "11:15:00", "happypower_eind": "12:45:00", "happypower_max_per_uur": 2.5})

    volgende = hass.states.get("sensor.eneco_dashboard_happypower_volgende")
    assert dt_util.parse_datetime(volgende.state) == datetime(2026, 6, 3, 11, 15, tzinfo=dt_util.get_default_time_zone())
    assert volgende.attributes["device_class"] == "timestamp"
    assert hass.states.get("binary_sensor.eneco_dashboard_happypower_actief").state == "off"

    await _vers(hass, freezer, entry, "2026-06-03T11:14:00+02:00")
    with patch.object(entry.runtime_data, "_async_update_data", side_effect=AssertionError("geen ronde")):
        await _naar(hass, freezer, "2026-06-03T11:15:00+02:00")
        actief = hass.states.get("binary_sensor.eneco_dashboard_happypower_actief")
        assert actief.state == "on" and actief.attributes["eind"] == "2026-06-03T12:45:00+02:00"
        # het volgende moment is nu volgende week
        assert hass.states.get("sensor.eneco_dashboard_happypower_volgende").state.startswith("2026-06-10T09:15")

    await _vers(hass, freezer, entry, "2026-06-03T12:44:00+02:00")
    with patch.object(entry.runtime_data, "_async_update_data", side_effect=AssertionError("geen ronde")):
        await _naar(hass, freezer, "2026-06-03T12:45:00+02:00")
        assert hass.states.get("binary_sensor.eneco_dashboard_happypower_actief").state == "off"
