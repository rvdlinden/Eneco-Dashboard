"""Integratietests met Home Assistant (pytest-homeassistant-custom-component).

Verbruik en prijzen zijn verzonnen. Nord Pool wordt nagebootst met een eigen actie.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory

from homeassistant.components.recorder import Recorder
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.components.recorder.models import StatisticData, StatisticMetaData
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util

from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

DOMAIN = "eneco_dashboard"
AFNAME = "sensor.p1_afname"
TERUG = "sensor.p1_terug"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def geen_frontend(hass: HomeAssistant):
    """Sla frontend/http over: het paneel registreren testen we niet."""
    for comp in ("frontend", "http", "panel_custom", "websocket_api"):
        hass.config.components.add(comp)
    with patch("custom_components.eneco_dashboard.panel_custom.async_register_panel", AsyncMock()), \
         patch("custom_components.eneco_dashboard.websocket_api.async_register_command"):
        hass.http = AsyncMock()
        yield


async def test_config_flow(hass: HomeAssistant, recorder_mock: Recorder) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] is FlowResultType.FORM
    with patch("custom_components.eneco_dashboard.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {
            "afname_sensoren": [AFNAME], "teruglever_sensoren": [TERUG], "nordpool_entry": "np1",
            "gebied": "NL", "afrekendag": 19, "afrekenmaand": "5", "termijnbedrag": 70,
            "systeembeheerder": "stedin_3x25",
        })
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["afrekenmaand"] == 5


async def test_dubbele_sensor_geweigerd(hass: HomeAssistant, recorder_mock: Recorder) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "afname_sensoren": [AFNAME], "teruglever_sensoren": [AFNAME], "nordpool_entry": "np1",
        "gebied": "NL", "afrekendag": 19, "afrekenmaand": "5", "termijnbedrag": 0,
        "systeembeheerder": "stedin_3x25",
    })
    assert result["errors"] == {"teruglever_sensoren": "dubbele_sensor"}


def _importeer(hass: HomeAssistant, sid: str, begin: datetime, per_uur: float, uren: int) -> None:
    meta = StatisticMetaData(has_mean=False, has_sum=True, name=None, source="recorder",
                             statistic_id=sid, unit_of_measurement="kWh", unit_class="energy",
                             mean_type=0)
    stats, som = [], 1000.0
    for i in range(uren):
        som += per_uur
        stats.append(StatisticData(start=begin + timedelta(hours=i), state=som, sum=som))
    async_import_statistics(hass, meta, stats)


async def test_berekening_en_sensoren(
    hass: HomeAssistant, recorder_mock: Recorder, freezer: FrozenDateTimeFactory
) -> None:
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    freezer.move_to("2026-06-03T10:30:00+02:00")

    gevraagd: list[str] = []

    async def nordpool(call: ServiceCall):
        dag = datetime.fromisoformat(call.data["date"]).date()
        gevraagd.append(call.data["date"])
        begin = datetime(dag.year, dag.month, dag.day, tzinfo=dt_util.get_default_time_zone()).astimezone(timezone.utc)
        return {"NL": [{"start": (begin + timedelta(hours=h)).isoformat(),
                        "end": (begin + timedelta(hours=h + 1)).isoformat(),
                        "price": 100.0} for h in range(24)]}   # 0,10 EUR/kWh excl. btw

    hass.services.async_register("nordpool", "get_price_indices_for_date", nordpool,
                                 supports_response=SupportsResponse.ONLY)

    begin = datetime(2026, 5, 18, 21, tzinfo=timezone.utc)   # 18-05-2026 23:00 lokaal: één uur vóór de periode
    _importeer(hass, AFNAME, begin, 0.5, 24 * 15 + 1)        # t/m 2 juni
    _importeer(hass, TERUG, begin, 0.2, 24 * 15 + 1)
    await async_wait_recording_done(hass)

    entry = MockConfigEntry(domain=DOMAIN, data={
        "afname_sensoren": [AFNAME], "teruglever_sensoren": [TERUG], "nordpool_entry": "np1",
        "gebied": "NL", "afrekendag": 19, "afrekenmaand": 5, "termijnbedrag": 70,
        "systeembeheerder": "stedin_3x25",
    })
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    data = entry.runtime_data.data
    assert data["periode"]["begin"] == "2026-05-19"
    assert data["verbruik"]["afname_kwh"] == pytest.approx(0.5 * 24 * 15, abs=0.01)
    assert data["kwaliteit"]["uren_zonder_prijs"] == 0
    assert "2026-05-19" in gevraagd
    assert data["termijnen"] == {"aantal": 1, "bedrag": 70.0, "betaald": 70.0}

    dag = next(d for d in data["dagen"] if d["datum"] == "2026-05-20")
    # 12 kWh afname, 4,8 kWh terug, 0,121 EUR/kWh incl. btw; salderen: inkoop en EB over 7,2 kWh
    assert dag["posten"]["levering"] == pytest.approx(12 * 0.121)
    assert dag["posten"]["teruglevering"] == pytest.approx(-4.8 * 0.121)
    assert dag["posten"]["energiebelasting"] == pytest.approx(7.2 * 0.11085, abs=1e-3)

    staat = hass.states.get("sensor.eneco_dashboard_kosten_afrekenperiode")
    assert staat is not None and float(staat.state) == pytest.approx(data["nota"]["totaal"])
    assert hass.states.get("sensor.eneco_dashboard_termijnen_betaald").state == "70.0"

    # uurprijzen: vandaag wel, morgen nog niet (vóór het middaguur niet gevraagd)
    assert len(data["markt"]["vandaag"]) == 24 and data["markt"]["morgen"] == []
    assert data["markt"]["vandaag"][3]["totaal"] == pytest.approx(0.121 + 0.02412 + 0.11085)
    assert "2026-06-04" not in gevraagd

    # prijzen blijven bewaard: een nieuwe ronde vraagt oude dagen niet opnieuw op
    gevraagd.clear()
    await entry.runtime_data.async_refresh()
    assert "2026-05-19" not in gevraagd

    # na het middaguur komen de prijzen van morgen erbij
    freezer.move_to("2026-06-03T14:00:00+02:00")
    await entry.runtime_data.async_refresh()
    assert "2026-06-04" in gevraagd
    assert len(entry.runtime_data.data["markt"]["morgen"]) == 24

    # websocket voor het paneel
    from unittest.mock import MagicMock
    from custom_components.eneco_dashboard import ws_data
    verbinding = MagicMock()
    ws_data(hass, verbinding, {"id": 1, "type": "eneco_dashboard/data", "vernieuwen": True})
    await hass.async_block_till_done(wait_background_tasks=True)
    verbinding.send_result.assert_called_once()
    assert verbinding.send_result.call_args[0][1]["periode"]["begin"] == "2026-05-19"


async def test_opties_en_eigen_systeembeheer(hass: HomeAssistant, recorder_mock: Recorder) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data={
        "afname_sensoren": [AFNAME], "teruglever_sensoren": [], "nordpool_entry": "np1",
        "gebied": "NL", "afrekendag": 19, "afrekenmaand": 5, "termijnbedrag": 70,
        "systeembeheerder": "stedin_3x25",
    })
    entry.add_to_hass(hass)
    with patch("custom_components.eneco_dashboard.async_setup_entry", return_value=True):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert result["type"] is FlowResultType.FORM
        result = await hass.config_entries.options.async_configure(result["flow_id"], {
            "afname_sensoren": [AFNAME], "teruglever_sensoren": [], "nordpool_entry": "np1",
            "gebied": "NL", "afrekendag": 19, "afrekenmaand": "5", "termijnbedrag": 75,
            "systeembeheerder": "eigen", "eigen_systeembeheer": "2026: 400,00\n2027: 410",
            "prijs_sensor_soort": "eneco_all_in",
            "tarieven_aanvulling": {"eneco_dynamisch": {"inkoopvergoeding": [{"vanaf": "2027-04-01", "tarief": 0.01}]}},
            "sidebar_title": "Eneco", "sidebar_icon": "mdi:flash", "require_admin": False,
        })
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["termijnbedrag"] == 75

    from custom_components.eneco_dashboard.coordinator import lees_jaarbedragen
    assert lees_jaarbedragen(entry.options["eigen_systeembeheer"]) == {2026: 400.0, 2027: 410.0}
