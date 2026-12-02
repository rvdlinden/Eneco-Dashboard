"""Sensoren met de kosten volgens Eneco Dashboard."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Callable

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorEntityDescription
from homeassistant.const import UnitOfTime
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import EnecoCoordinator


def _som(data: dict[str, Any], filter_: Callable[[date], bool]) -> float | None:
    dagen = data.get("dagen") or []
    if not dagen:
        return None
    return round(sum(d["totaal"] for d in dagen if filter_(date.fromisoformat(d["datum"]))), 2)


def _vandaag(data):
    vandaag = dt_util.now().date()
    return _som(data, lambda d: d == vandaag)


def _week(data):
    jaar, week, _ = dt_util.now().date().isocalendar()
    return _som(data, lambda d: d.isocalendar()[:2] == (jaar, week))


def _maand(data):
    nu = dt_util.now().date()
    return _som(data, lambda d: (d.year, d.month) == (nu.year, nu.month))


@dataclass(frozen=True, kw_only=True)
class EnecoSensorBeschrijving(SensorEntityDescription):
    waarde: Callable[[dict[str, Any]], float | None]


SENSOREN = (
    EnecoSensorBeschrijving(key="kosten_vandaag", translation_key="kosten_vandaag", waarde=_vandaag),
    EnecoSensorBeschrijving(key="kosten_deze_week", translation_key="kosten_deze_week", waarde=_week),
    EnecoSensorBeschrijving(key="kosten_deze_maand", translation_key="kosten_deze_maand", waarde=_maand),
    EnecoSensorBeschrijving(key="kosten_afrekenperiode", translation_key="kosten_afrekenperiode",
                            waarde=lambda d: (d.get("nota") or {}).get("totaal")),
    EnecoSensorBeschrijving(key="termijnen_betaald", translation_key="termijnen_betaald",
                            waarde=lambda d: (d.get("termijnen") or {}).get("betaald")),
    EnecoSensorBeschrijving(key="verwacht_resultaat", translation_key="verwacht_resultaat",
                            waarde=lambda d: d.get("resultaat")),
    EnecoSensorBeschrijving(key="happypower_korting", translation_key="happypower_korting",
                            waarde=lambda d: (d.get("happypower") or {}).get("korting")
                            if (d.get("happypower") or {}).get("aan") else None),
    EnecoSensorBeschrijving(key="happypower_uren", translation_key="happypower_uren",
                            device_class=SensorDeviceClass.DURATION,
                            native_unit_of_measurement=UnitOfTime.HOURS,
                            waarde=lambda d: (d.get("happypower") or {}).get("uren")
                            if (d.get("happypower") or {}).get("aan") else None),
)


async def async_setup_entry(hass, entry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    coordinator: EnecoCoordinator = entry.runtime_data
    async_add_entities(EnecoSensor(coordinator, beschrijving) for beschrijving in SENSOREN)


class EnecoSensor(CoordinatorEntity[EnecoCoordinator], SensorEntity):
    """Bedrag in euro uit de berekening van de afrekenperiode."""

    _attr_has_entity_name = True
    _attr_suggested_display_precision = 2
    entity_description: EnecoSensorBeschrijving

    def __init__(self, coordinator: EnecoCoordinator, beschrijving: EnecoSensorBeschrijving) -> None:
        super().__init__(coordinator)
        self.entity_description = beschrijving
        if beschrijving.device_class is None:
            self._attr_device_class = SensorDeviceClass.MONETARY
            self._attr_native_unit_of_measurement = "EUR"
        self._attr_unique_id = f"{coordinator.entry.entry_id}_{beschrijving.key}"
        # vaste entity-ID's, los van de taal van de installatie
        self.entity_id = f"sensor.{DOMAIN}_{beschrijving.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.entry.entry_id)},
            name="Eneco Dashboard",
            manufacturer="Eneco Dashboard",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> float | None:
        return self.entity_description.waarde(self.coordinator.data or {})

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        periode = data.get("periode") or {}
        return {"periode_begin": periode.get("begin"), "periode_eind": periode.get("eind"),
                "bijgewerkt": data.get("bijgewerkt")}
