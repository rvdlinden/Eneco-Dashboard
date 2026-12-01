"""Instellingen voor Eneco Dashboard."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    ConfigEntrySelector,
    ConfigEntrySelectorConfig,
    EntitySelector,
    EntitySelectorConfig,
    IconSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    ObjectSelector,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
)

from .const import (
    CONF_AANVULLING,
    CONF_ADMIN_ONLY,
    CONF_AFNAME,
    CONF_AFREKENDAG,
    CONF_AFREKENMAAND,
    CONF_EIGEN_SYSTEEMBEHEER,
    CONF_ENERGYZERO,
    CONF_GEBIED,
    CONF_ICON,
    CONF_NORDPOOL,
    CONF_PRIJS_SENSOR,
    CONF_PRIJS_SENSOR_SOORT,
    CONF_SYSTEEMBEHEERDER,
    CONF_TERMIJN,
    CONF_TERUG,
    CONF_TITLE,
    DEFAULTS,
    DOMAIN,
    EIGEN,
    PRIJS_SOORTEN,
)

ENERGIE_SENSOREN = EntitySelector(EntitySelectorConfig(domain="sensor", device_class="energy", multiple=True))
DAG = NumberSelector(NumberSelectorConfig(min=1, max=31, step=1, mode=NumberSelectorMode.BOX))
MAAND = SelectSelector(SelectSelectorConfig(
    options=[str(m) for m in range(1, 13)], translation_key="maand", mode=SelectSelectorMode.DROPDOWN))
EURO = NumberSelector(NumberSelectorConfig(min=0, max=10000, step=0.01, mode=NumberSelectorMode.BOX,
                                           unit_of_measurement="€"))
BEHEERDER = SelectSelector(SelectSelectorConfig(
    options=["stedin_3x25", EIGEN], translation_key="systeembeheerder", mode=SelectSelectorMode.DROPDOWN))
SOORT = SelectSelector(SelectSelectorConfig(
    options=PRIJS_SOORTEN, translation_key="prijs_sensor_soort", mode=SelectSelectorMode.DROPDOWN))


def _waarde(bron: dict[str, Any], sleutel: str) -> Any:
    return bron.get(sleutel, DEFAULTS[sleutel])


def _basis_schema(d: dict[str, Any], nordpool: str | None = None) -> dict:
    # Geen verplicht veld zonder beginwaarde voor de koppelingskeuze: de HA-frontend kan daar geen
    # startwaarde voor bedenken en tekent dan het hele formulier niet. Daarom optioneel met de
    # bestaande Nord Pool-koppeling vooraf ingevuld, en de controle bij het opslaan.
    nordpool = d.get(CONF_NORDPOOL) or nordpool
    return {
        vol.Required(CONF_AFNAME, default=_waarde(d, CONF_AFNAME)): ENERGIE_SENSOREN,
        vol.Required(CONF_TERUG, default=_waarde(d, CONF_TERUG)): ENERGIE_SENSOREN,
        (vol.Optional(CONF_NORDPOOL, default=nordpool) if nordpool else vol.Optional(CONF_NORDPOOL)):
            ConfigEntrySelector(ConfigEntrySelectorConfig(integration="nordpool")),
        vol.Required(CONF_GEBIED, default=_waarde(d, CONF_GEBIED)): TextSelector(),
        vol.Required(CONF_AFREKENDAG, default=_waarde(d, CONF_AFREKENDAG)): DAG,
        vol.Required(CONF_AFREKENMAAND, default=str(_waarde(d, CONF_AFREKENMAAND))): MAAND,
        vol.Required(CONF_TERMIJN, default=_waarde(d, CONF_TERMIJN)): EURO,
        vol.Required(CONF_SYSTEEMBEHEERDER, default=_waarde(d, CONF_SYSTEEMBEHEERDER)): BEHEERDER,
    }


def _extra_schema(d: dict[str, Any]) -> dict:
    return {
        vol.Optional(CONF_EIGEN_SYSTEEMBEHEER, description={"suggested_value": d.get(CONF_EIGEN_SYSTEEMBEHEER) or ""}):
            TextSelector(TextSelectorConfig(multiline=True)),
        vol.Optional(CONF_ENERGYZERO, description={"suggested_value": d.get(CONF_ENERGYZERO)}):
            ConfigEntrySelector(ConfigEntrySelectorConfig(integration="energyzero")),
        vol.Optional(CONF_PRIJS_SENSOR, description={"suggested_value": d.get(CONF_PRIJS_SENSOR)}):
            EntitySelector(EntitySelectorConfig(domain="sensor")),
        vol.Required(CONF_PRIJS_SENSOR_SOORT, default=_waarde(d, CONF_PRIJS_SENSOR_SOORT)): SOORT,
        vol.Optional(CONF_AANVULLING, description={"suggested_value": d.get(CONF_AANVULLING) or {}}):
            ObjectSelector(),
        vol.Required(CONF_TITLE, default=_waarde(d, CONF_TITLE)): TextSelector(),
        vol.Required(CONF_ICON, default=_waarde(d, CONF_ICON)): IconSelector(),
        vol.Required(CONF_ADMIN_ONLY, default=_waarde(d, CONF_ADMIN_ONLY)): BooleanSelector(),
    }


def _controleer(invoer: dict[str, Any]) -> dict[str, str]:
    fouten: dict[str, str] = {}
    if not invoer.get(CONF_AFNAME):
        fouten[CONF_AFNAME] = "geen_sensoren"
    if not invoer.get(CONF_NORDPOOL):
        fouten[CONF_NORDPOOL] = "geen_nordpool"
    if set(invoer.get(CONF_AFNAME) or []) & set(invoer.get(CONF_TERUG) or []):
        fouten[CONF_TERUG] = "dubbele_sensor"
    return fouten


def _normaliseer(invoer: dict[str, Any]) -> dict[str, Any]:
    uit = dict(invoer)
    if CONF_AFREKENMAAND in uit:
        uit[CONF_AFREKENMAAND] = int(uit[CONF_AFREKENMAAND])
    if CONF_AFREKENDAG in uit:
        uit[CONF_AFREKENDAG] = int(uit[CONF_AFREKENDAG])
    return uit


def _nordpool_koppeling(flow: ConfigFlow | OptionsFlow) -> str | None:
    """Het entry-ID van de eerste Nord Pool-koppeling, als die er is."""
    entries = flow.hass.config_entries.async_entries("nordpool")
    return entries[0].entry_id if entries else None


class EnecoConfigFlow(ConfigFlow, domain=DOMAIN):
    """Eerste instelling."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        fouten: dict[str, str] = {}
        if user_input is not None:
            fouten = _controleer(user_input)
            if not fouten:
                return self.async_create_entry(title="Eneco Dashboard", data=_normaliseer(user_input))
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(_basis_schema(user_input or {}, _nordpool_koppeling(self))),
            errors=fouten,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return EnecoOptionsFlow()


class EnecoOptionsFlow(OptionsFlow):
    """Alles aanpassen, plus extra prijsbronnen, eigen tarieven en het paneel."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        huidig = {**self.config_entry.data, **self.config_entry.options}
        fouten: dict[str, str] = {}
        if user_input is not None:
            fouten = _controleer(user_input)
            if not fouten:
                return self.async_create_entry(data=_normaliseer(user_input))
            huidig.update(user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({**_basis_schema(huidig, _nordpool_koppeling(self)), **_extra_schema(huidig)}),
            errors=fouten,
        )
