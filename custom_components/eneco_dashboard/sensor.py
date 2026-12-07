"""Sensoren met de kosten volgens Eneco Dashboard."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Callable

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .basis import EnecoEntiteit, apparaat, happypower_momenten, huidig_uur, uren_op
from .const import DOMAIN
from .coordinator import EnecoCoordinator

EUR_KWH = "EUR/kWh"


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
    entiteiten: list[SensorEntity] = [EnecoSensor(coordinator, beschrijving) for beschrijving in SENSOREN]
    entiteiten += [
        PrijsSensor(coordinator, "prijs_afname", "totaal"),
        PrijsSensor(coordinator, "prijs_teruglevering", "terug"),
        UitersteSensor(coordinator, "laagste_prijs", laagste=True),
        UitersteSensor(coordinator, "hoogste_prijs", laagste=False),
        *(TariefSensor(coordinator, key) for key in TARIEVEN),
        HappyPowerVolgendeSensor(coordinator),
    ]
    async_add_entities(entiteiten)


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
        self._attr_device_info = apparaat(coordinator)

    @property
    def native_value(self) -> float | None:
        return self.entity_description.waarde(self.coordinator.data or {})

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        periode = data.get("periode") or {}
        return {"periode_begin": periode.get("begin"), "periode_eind": periode.get("eind"),
                "bijgewerkt": data.get("bijgewerkt")}


def _afgerond(waarde: Any) -> float | None:
    return None if waarde is None else round(float(waarde), 5)


class PrijsSensor(EnecoEntiteit, SensorEntity):
    """Prijs per kWh van het huidige uur (afname all-in of teruglevering), wisselt op het hele uur.

    Geschikt als prijs-entiteit in het Energie-dashboard van Home Assistant.
    """

    _wissel_per_uur = True
    _attr_native_unit_of_measurement = EUR_KWH
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 5
    _attr_icon = "mdi:currency-eur"
    # de uurlijsten veranderen elk kwartier: niet in de database opslaan
    _unrecorded_attributes = frozenset({"vandaag", "morgen"})

    def __init__(self, coordinator: EnecoCoordinator, key: str, veld: str) -> None:
        super().__init__(coordinator, "sensor", key)
        self._veld = veld

    @property
    def native_value(self) -> float | None:
        uur = huidig_uur(self.coordinator.data or {})
        return _afgerond(uur.get(self._veld)) if uur else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        uur = huidig_uur(data) or {}
        vandaag = dt_util.now().date()

        def lijst(dag):
            return [{"start": u["start"], "prijs": _afgerond(u.get(self._veld))} for u in uren_op(data, dag)]

        return {
            "markt": _afgerond(uur.get("markt")),
            "btw": _afgerond(uur.get("btw")),
            "energiebelasting": _afgerond(uur.get("energiebelasting")),
            "inkoopvergoeding": _afgerond(uur.get("inkoopvergoeding")),
            "verkoopvergoeding": _afgerond(uur.get("verkoopvergoeding")),
            "salderen": uur.get("salderen"),
            "vandaag": lijst(vandaag),
            "morgen": lijst(vandaag + timedelta(days=1)),
        }


class UitersteSensor(EnecoEntiteit, SensorEntity):
    """All-in prijs van het goedkoopste of duurste uur van vandaag."""

    _wissel_per_uur = True
    _attr_native_unit_of_measurement = EUR_KWH
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 5

    def __init__(self, coordinator: EnecoCoordinator, key: str, laagste: bool) -> None:
        super().__init__(coordinator, "sensor", key)
        self._laagste = laagste
        self._attr_icon = "mdi:arrow-down-bold" if laagste else "mdi:arrow-up-bold"

    def _uur(self) -> dict[str, Any] | None:
        uren = [u for u in uren_op(self.coordinator.data or {}, dt_util.now().date()) if u.get("totaal") is not None]
        if not uren:
            return None
        kies = min if self._laagste else max
        return kies(uren, key=lambda u: u["totaal"])

    @property
    def native_value(self) -> float | None:
        uur = self._uur()
        return _afgerond(uur["totaal"]) if uur else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        uur = self._uur()
        if not uur:
            return {"start": None, "eind": None}
        begin = dt_util.as_local(datetime.fromisoformat(uur["start"]))
        return {"start": begin.isoformat(), "eind": (begin + timedelta(hours=1)).isoformat()}


# tarieven die vandaag gelden: (eenheid, functie op Tarieven)
TARIEVEN: dict[str, tuple[str, Callable[[Any, date], float]]] = {
    "inkoopvergoeding": (EUR_KWH, lambda t, d: t.inkoop(d)),
    "verkoopvergoeding": (EUR_KWH, lambda t, d: t.verkoop(d)),
    "energiebelasting": (EUR_KWH, lambda t, d: t.energiebelasting(d)),
    "btw_procent": (PERCENTAGE, lambda t, d: round((t.btw_factor(d) - 1) * 100, 2)),
}


class TariefSensor(EnecoEntiteit, SensorEntity):
    """Tarief dat vandaag geldt volgens de tarieventabel (diagnostisch)."""

    _wissel_per_uur = True   # op 1 januari en bij andere wisselingen om middernacht direct goed
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: EnecoCoordinator, key: str) -> None:
        super().__init__(coordinator, "sensor", key)
        eenheid, self._functie = TARIEVEN[key]
        self._attr_native_unit_of_measurement = eenheid
        self._attr_suggested_display_precision = 2 if eenheid == PERCENTAGE else 5

    @property
    def native_value(self) -> float | None:
        tarieven = getattr(self.coordinator, "tarieven", None)
        if tarieven is None:
            return None
        return round(float(self._functie(tarieven, dt_util.now().date())), 5)


class HappyPowerVolgendeSensor(EnecoEntiteit, SensorEntity):
    """Start van het volgende HappyPower-moment."""

    _wissel_happypower = True
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:gift-outline"

    def __init__(self, coordinator: EnecoCoordinator) -> None:
        super().__init__(coordinator, "sensor", "happypower_volgende")

    def _volgende(self) -> tuple[datetime, datetime] | None:
        nu = dt_util.now()
        return next((m for m in happypower_momenten(self.coordinator.data or {}) if m[0] > nu), None)

    @property
    def native_value(self) -> datetime | None:
        moment = self._volgende()
        return moment[0] if moment else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        moment = self._volgende()
        return {"eind": moment[1].isoformat() if moment else None}
