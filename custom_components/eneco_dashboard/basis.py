"""Gedeelde onderdelen van de entiteiten: apparaat, uurprijzen en het wisselen op het hele uur."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.event import async_track_point_in_time, async_track_time_change
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import EnecoCoordinator


def apparaat(coordinator: EnecoCoordinator) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, coordinator.entry.entry_id)},
        name="Eneco Dashboard",
        manufacturer="Eneco Dashboard",
        entry_type=DeviceEntryType.SERVICE,
    )


def _tijd(iso: str) -> datetime:
    return dt_util.as_local(datetime.fromisoformat(iso))


def alle_uren(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Uurprijzen van vandaag en morgen uit de laatste berekening, op volgorde, zonder dubbele uren.

    Na middernacht is 'morgen' van de vorige berekening al vandaag: daarom wordt steeds op het uur
    zelf gekeken en niet op de lijst waarin het staat.
    """
    markt = data.get("markt") or {}
    uren: dict[str, dict[str, Any]] = {}
    for u in (markt.get("vandaag") or []) + (markt.get("morgen") or []):
        uren[u["start"]] = u
    return sorted(uren.values(), key=lambda u: _tijd(u["start"]))


def uren_op(data: dict[str, Any], dag: date) -> list[dict[str, Any]]:
    return [u for u in alle_uren(data) if _tijd(u["start"]).date() == dag]


def huidig_uur(data: dict[str, Any], nu: datetime | None = None) -> dict[str, Any] | None:
    nu = nu or dt_util.now()
    for u in alle_uren(data):
        begin = _tijd(u["start"])
        if begin <= nu < begin + timedelta(hours=1):
            return u
    return None


def happypower_momenten(data: dict[str, Any]) -> list[tuple[datetime, datetime]]:
    """Lopende en komende HappyPower-momenten (start, eind)."""
    hp = data.get("happypower") or {}
    if not hp.get("aan"):
        return []
    lijst = hp.get("komende")
    if lijst is None:   # oudere berekening zonder lijst: alleen het volgende moment
        lijst = [hp["volgende"]] if hp.get("volgende") else []
    return sorted((_tijd(m["start"]), _tijd(m["eind"])) for m in lijst)


class EnecoEntiteit(CoordinatorEntity[EnecoCoordinator]):
    """Basis met vaste entity-ID en optioneel eigen wissel op het hele uur en bij HappyPower."""

    _attr_has_entity_name = True
    _wissel_per_uur = False
    _wissel_happypower = False

    def __init__(self, coordinator: EnecoCoordinator, platform: str, key: str) -> None:
        super().__init__(coordinator)
        self._attr_translation_key = key
        self._attr_unique_id = f"{coordinator.entry.entry_id}_{key}"
        # vaste entity-ID's, los van de taal van de installatie
        self.entity_id = f"{platform}.{DOMAIN}_{key}"
        self._attr_device_info = apparaat(coordinator)
        self._hp_wissel: CALLBACK_TYPE | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._wissel_per_uur:
            # op elk heel uur zelf bijwerken, niet wachten op de ronde van de coordinator
            self.async_on_remove(async_track_time_change(self.hass, self._uur_om, minute=0, second=0))
        if self._wissel_happypower:
            self._plan_hp_wissel()
            self.async_on_remove(self._stop_hp_wissel)

    @callback
    def _uur_om(self, _nu: datetime) -> None:
        self.async_write_ha_state()

    @callback
    def _handle_coordinator_update(self) -> None:
        if self._wissel_happypower:
            self._plan_hp_wissel()
        super()._handle_coordinator_update()

    @callback
    def _stop_hp_wissel(self) -> None:
        if self._hp_wissel:
            self._hp_wissel()
            self._hp_wissel = None

    @callback
    def _plan_hp_wissel(self) -> None:
        """Volgende begin of eind van een HappyPower-moment inplannen."""
        self._stop_hp_wissel()
        nu = dt_util.now()
        grenzen = [t for m in happypower_momenten(self.coordinator.data or {}) for t in m if t > nu]
        if grenzen:
            self._hp_wissel = async_track_point_in_time(self.hass, self._hp_om, min(grenzen))

    @callback
    def _hp_om(self, _nu: datetime) -> None:
        self._hp_wissel = None
        self._plan_hp_wissel()
        self.async_write_ha_state()
