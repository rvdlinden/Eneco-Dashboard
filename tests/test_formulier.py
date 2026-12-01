"""Bootst na hoe de HA-frontend een formulier opbouwt (computeInitialHaFormData).

Een verplicht veld zonder beginwaarde waarvan de selector geen startwaarde kent, laat de frontend
een fout gooien; dan wordt het hele formulier niet getekend en doet de knop niets.
"""
from __future__ import annotations

import pytest
import voluptuous_serialize
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from pytest_homeassistant_custom_component.common import MockConfigEntry

# selectors zonder startwaarde in de frontend (get-selector-initial-value.ts)
ZONDER_STARTWAARDE = {
    "automation_behavior", "app", "areas_display", "assist_pipeline", "config_entry",
    "conversation_agent", "entity_name", "statistic", "floor", "navigation", "period",
    "qr_code", "selector", "backup_location", "stt", "timezone", "button_toggle", "tts",
    "tts_voice", "location", "ui_action", "ui_clock_date_format", "ui_color",
    "ui_state_content", "ui_time_format", "unit_of_measurement",
}


@pytest.fixture(autouse=True)
def _aan(recorder_mock, enable_custom_integrations, hass):
    for comp in ("frontend", "http", "panel_custom", "websocket_api"):
        hass.config.components.add(comp)
    yield


def _frontend_kan_tekenen(schema) -> list[str]:
    problemen = []
    for veld in voluptuous_serialize.convert(schema, custom_serializer=cv.custom_serializer):
        heeft_waarde = (veld.get("description") or {}).get("suggested_value") is not None or "default" in veld
        if veld.get("required") and not heeft_waarde and "selector" in veld:
            soort = next(iter(veld["selector"]))
            if soort in ZONDER_STARTWAARDE:
                problemen.append(veld["name"])
    return problemen


@pytest.mark.parametrize("met_nordpool", [True, False])
async def test_instellingsscherm_tekenbaar(hass: HomeAssistant, met_nordpool: bool) -> None:
    if met_nordpool:
        MockConfigEntry(domain="nordpool", entry_id="np1").add_to_hass(hass)
    result = await hass.config_entries.flow.async_init("eneco_dashboard", context={"source": "user"})
    assert _frontend_kan_tekenen(result["data_schema"]) == []
    namen = [v["name"] for v in voluptuous_serialize.convert(result["data_schema"], custom_serializer=cv.custom_serializer)]
    assert len(namen) == 8
    if met_nordpool:   # vooraf ingevuld met de bestaande koppeling
        veld = next(v for v in voluptuous_serialize.convert(result["data_schema"], custom_serializer=cv.custom_serializer)
                    if v["name"] == "nordpool_entry")
        assert veld["default"] == "np1"


async def test_zonder_nordpool_foutmelding(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init("eneco_dashboard", context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "afname_sensoren": ["sensor.a"], "teruglever_sensoren": [], "gebied": "NL",
        "afrekendag": 19, "afrekenmaand": "5", "termijnbedrag": 70, "systeembeheerder": "stedin_3x25",
    })
    assert result["errors"] == {"nordpool_entry": "geen_nordpool"}


async def test_optiescherm_tekenbaar(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain="eneco_dashboard", data={
        "afname_sensoren": ["sensor.a"], "teruglever_sensoren": [], "nordpool_entry": "np1",
        "gebied": "NL", "afrekendag": 19, "afrekenmaand": 5, "termijnbedrag": 70,
        "systeembeheerder": "stedin_3x25",
    })
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert _frontend_kan_tekenen(result["data_schema"]) == []
