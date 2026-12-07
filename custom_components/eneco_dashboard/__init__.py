"""Eneco Dashboard: inzicht in de kosten van een Eneco dynamisch stroomcontract per afrekenperiode.

De integratie rekent de jaarnota na uit de recorder-statistieken van de P1-meter en de uurprijzen,
registreert een zijbalk-paneel en levert sensoren voor de kosten van vandaag, deze week, deze maand
en de afrekenperiode.
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.loader import async_get_integration

from . import engine
from .const import (
    CONF_ADMIN_ONLY,
    CONF_ENERGYZERO,
    CONF_GEBIED,
    CONF_ICON,
    CONF_NORDPOOL,
    CONF_PRIJS_SENSOR,
    CONF_PRIJS_SENSOR_SOORT,
    CONF_TITLE,
    DOMAIN,
    STATIC_URL,
    URL_PATH,
    WEBCOMPONENT,
)
from .coordinator import EnecoCoordinator, optie
from .prijzen import PrijsCache

_LOGGER = logging.getLogger(__name__)
MAP = Path(__file__).parent
FRONTEND_DIR = MAP / "frontend"
PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]

type EnecoConfigEntry = ConfigEntry[EnecoCoordinator]


def _bestand_hash() -> str:
    return hashlib.sha1((FRONTEND_DIR / "eneco-dashboard-panel.js").read_bytes()).hexdigest()[:8]


async def async_setup_entry(hass: HomeAssistant, entry: EnecoConfigEntry) -> bool:
    """Zet de coordinator, sensoren en het paneel op."""
    store = hass.data.setdefault(DOMAIN, {})

    basis = await hass.async_add_executor_job(engine.laad_tarieven, MAP / "tarieven.json")
    prijzen = PrijsCache(
        hass,
        optie(entry, CONF_NORDPOOL),
        optie(entry, CONF_GEBIED),
        optie(entry, CONF_ENERGYZERO),
        optie(entry, CONF_PRIJS_SENSOR),
        optie(entry, CONF_PRIJS_SENSOR_SOORT),
    )
    await prijzen.async_laden()
    coordinator = EnecoCoordinator(hass, entry, basis, prijzen)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    if not store.get("static"):
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL, str(FRONTEND_DIR), False)]
        )
        websocket_api.async_register_command(hass, ws_data)
        store["static"] = True

    integration = await async_get_integration(hass, DOMAIN)
    bestand_hash = await hass.async_add_executor_job(_bestand_hash)
    if URL_PATH in hass.data.get(frontend.DATA_PANELS, {}):
        frontend.async_remove_panel(hass, URL_PATH)
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=URL_PATH,
        webcomponent_name=WEBCOMPONENT,
        sidebar_title=optie(entry, CONF_TITLE),
        sidebar_icon=optie(entry, CONF_ICON),
        module_url=f"{STATIC_URL}/eneco-dashboard-panel.js?v={integration.version}-{bestand_hash}",
        embed_iframe=False,
        require_admin=bool(optie(entry, CONF_ADMIN_ONLY)),
        config={"versie": str(integration.version)},
    )

    entry.async_on_unload(entry.add_update_listener(_async_opties_gewijzigd))
    return True


async def _async_opties_gewijzigd(hass: HomeAssistant, entry: EnecoConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: EnecoConfigEntry) -> bool:
    """Verwijder sensoren en paneel."""
    if URL_PATH in hass.data.get(frontend.DATA_PANELS, {}):
        frontend.async_remove_panel(hass, URL_PATH)
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


@callback
def _coordinator(hass: HomeAssistant) -> EnecoCoordinator | None:
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        return entry.runtime_data
    return None


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/data", vol.Optional("vernieuwen", default=False): bool}
)
@websocket_api.async_response
async def ws_data(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Geef het paneel de berekende afrekenperiode (optioneel eerst opnieuw berekenen)."""
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "niet_ingesteld", "Eneco Dashboard is niet ingesteld")
        return
    if msg.get("vernieuwen"):
        await coordinator.async_refresh()
    connection.send_result(msg["id"], coordinator.data or {})
