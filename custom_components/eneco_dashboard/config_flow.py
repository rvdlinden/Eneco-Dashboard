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
    DateSelector,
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
    TimeSelector,
)
from homeassistant.util import dt as dt_util

from .const import (
    CONF_AANVULLING,
    CONF_ADMIN_ONLY,
    CONF_AFNAME,
    CONF_AFREKENDAG,
    CONF_AFREKENMAAND,
    CONF_EIGEN_SYSTEEMBEHEER,
    CONF_ENERGYZERO,
    CONF_GEBIED,
    CONF_HP_AAN,
    CONF_HP_AGENDA,
    CONF_HP_AGENDA_TEKST,
    CONF_HP_DAG,
    CONF_HP_EERDER,
    CONF_HP_EIND,
    CONF_HP_MAX,
    CONF_HP_START,
    CONF_HP_VANAF,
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
    HP_AGENDA,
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
WEEKDAG = SelectSelector(SelectSelectorConfig(
    options=[HP_AGENDA] + [str(d) for d in range(7)], translation_key="weekdag", mode=SelectSelectorMode.DROPDOWN))
KWH = NumberSelector(NumberSelectorConfig(min=0, max=50, step=0.05, mode=NumberSelectorMode.BOX,
                                          unit_of_measurement="kWh"))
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
        vol.Required(CONF_HP_AAN, default=bool(_waarde(d, CONF_HP_AAN))): BooleanSelector(),
        vol.Optional(CONF_HP_AGENDA, description={"suggested_value": d.get(CONF_HP_AGENDA)}):
            EntitySelector(EntitySelectorConfig(domain="calendar")),
        vol.Required(CONF_HP_AGENDA_TEKST, default=_waarde(d, CONF_HP_AGENDA_TEKST)): TextSelector(),
        vol.Required(CONF_HP_DAG, default=str(_waarde(d, CONF_HP_DAG))): WEEKDAG,
        vol.Required(CONF_HP_START, default=_waarde(d, CONF_HP_START)): TimeSelector(),
        vol.Required(CONF_HP_EIND, default=_waarde(d, CONF_HP_EIND)): TimeSelector(),
        vol.Optional(CONF_HP_VANAF, description={"suggested_value": d.get(CONF_HP_VANAF)}): DateSelector(),
        vol.Required(CONF_HP_MAX, default=_waarde(d, CONF_HP_MAX)): KWH,
        vol.Optional(CONF_HP_EERDER, description={"suggested_value": d.get(CONF_HP_EERDER) or []}):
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
    if invoer.get(CONF_HP_AAN) and not invoer.get(CONF_HP_VANAF):
        fouten[CONF_HP_VANAF] = "geen_ingangsdatum"
    if invoer.get(CONF_HP_AAN) and str(invoer.get(CONF_HP_DAG)) == HP_AGENDA and not invoer.get(CONF_HP_AGENDA):
        fouten[CONF_HP_AGENDA] = "geen_agenda"
    if invoer.get(CONF_HP_EERDER) not in (None, "") and not isinstance(invoer.get(CONF_HP_EERDER), list):
        fouten[CONF_HP_EERDER] = "geen_lijst"
    if set(invoer.get(CONF_AFNAME) or []) & set(invoer.get(CONF_TERUG) or []):
        fouten[CONF_TERUG] = "dubbele_sensor"
    return fouten


def _normaliseer(invoer: dict[str, Any]) -> dict[str, Any]:
    uit = dict(invoer)
    if CONF_AFREKENMAAND in uit:
        uit[CONF_AFREKENMAAND] = int(uit[CONF_AFREKENMAAND])
    if CONF_AFREKENDAG in uit:
        uit[CONF_AFREKENDAG] = int(uit[CONF_AFREKENDAG])
    if CONF_HP_DAG in uit and str(uit[CONF_HP_DAG]) != HP_AGENDA:
        uit[CONF_HP_DAG] = int(uit[CONF_HP_DAG])
    return uit


def _hp_moment(bron: dict[str, Any]) -> tuple:
    if str(bron.get(CONF_HP_DAG, DEFAULTS[CONF_HP_DAG])) == HP_AGENDA:
        return (HP_AGENDA,)
    return (int(bron.get(CONF_HP_DAG, DEFAULTS[CONF_HP_DAG])), str(bron.get(CONF_HP_START, DEFAULTS[CONF_HP_START]))[:5],
            str(bron.get(CONF_HP_EIND, DEFAULTS[CONF_HP_EIND]))[:5])


def hp_geschiedenis(oud: dict[str, Any], nieuw: dict[str, Any], vandaag: str) -> dict[str, Any]:
    """Verander je het HappyPower-moment, dan gaat het oude moment met zijn ingangsdatum naar de
    lijst eerdere momenten, zodat oude weken met het oude moment gerekend blijven. Is de
    ingangsdatum niet aangepast, dan geldt het nieuwe moment vanaf vandaag."""
    uit = dict(nieuw)
    if not (oud.get(CONF_HP_AAN) and oud.get(CONF_HP_VANAF) and nieuw.get(CONF_HP_AAN)):
        return uit
    if _hp_moment(oud) == _hp_moment(nieuw):
        return uit
    moment = _hp_moment(oud)
    eerder = [m for m in (nieuw.get(CONF_HP_EERDER) or []) if isinstance(m, dict)]
    if moment == (HP_AGENDA,):
        eerder.append({"vanaf": str(oud[CONF_HP_VANAF]), "agenda": True})
    else:
        dag, start, eind = moment
        eerder.append({"vanaf": str(oud[CONF_HP_VANAF]), "dag": dag, "start": start, "eind": eind})
    uit[CONF_HP_EERDER] = eerder
    if str(nieuw.get(CONF_HP_VANAF)) == str(oud.get(CONF_HP_VANAF)):
        uit[CONF_HP_VANAF] = vandaag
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
                nieuw = hp_geschiedenis(_normaliseer(huidig), _normaliseer(user_input),
                                        dt_util.now().date().isoformat())
                return self.async_create_entry(data=nieuw)
            huidig.update(user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({**_basis_schema(huidig, _nordpool_koppeling(self)), **_extra_schema(huidig)}),
            errors=fouten,
        )
