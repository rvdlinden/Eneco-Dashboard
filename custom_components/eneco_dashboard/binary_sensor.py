"""Binaire sensoren van Eneco Dashboard: prijzen morgen, tarieven en HappyPower."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .basis import EnecoEntiteit, happypower_momenten, uren_op
from .coordinator import EnecoCoordinator


async def async_setup_entry(hass, entry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    coordinator: EnecoCoordinator = entry.runtime_data
    async_add_entities([
        PrijzenMorgen(coordinator),
        TarievenCompleet(coordinator),
        HappyPowerActief(coordinator),
    ])


class PrijzenMorgen(EnecoEntiteit, BinarySensorEntity):
    """Aan zodra de uurprijzen van morgen bekend zijn."""

    _wissel_per_uur = True   # na middernacht direct weer uit
    _attr_icon = "mdi:calendar-arrow-right"

    def __init__(self, coordinator: EnecoCoordinator) -> None:
        super().__init__(coordinator, "binary_sensor", "prijzen_morgen")

    @property
    def is_on(self) -> bool:
        morgen = dt_util.now().date() + timedelta(days=1)
        return bool(uren_op(self.coordinator.data or {}, morgen))


class TarievenCompleet(EnecoEntiteit, BinarySensorEntity):
    """Probleem als er tarieven ontbreken in de tarieventabel."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: EnecoCoordinator) -> None:
        super().__init__(coordinator, "binary_sensor", "tarieven_compleet")

    def _ontbrekend(self) -> list[str]:
        return list(((self.coordinator.data or {}).get("kwaliteit") or {}).get("ontbrekende_tarieven") or [])

    @property
    def is_on(self) -> bool:
        return bool(self._ontbrekend())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"ontbrekende_tarieven": self._ontbrekend()}


class HappyPowerActief(EnecoEntiteit, BinarySensorEntity):
    """Aan tijdens een HappyPower-moment; wisselt precies op begin en eind."""

    _wissel_per_uur = True
    _wissel_happypower = True
    _attr_icon = "mdi:gift"

    def __init__(self, coordinator: EnecoCoordinator) -> None:
        super().__init__(coordinator, "binary_sensor", "happypower_actief")

    def _lopend(self):
        nu = dt_util.now()
        return next((m for m in happypower_momenten(self.coordinator.data or {}) if m[0] <= nu < m[1]), None)

    @property
    def is_on(self) -> bool:
        return self._lopend() is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        moment = self._lopend()
        return {"start": moment[0].isoformat() if moment else None,
                "eind": moment[1].isoformat() if moment else None}
