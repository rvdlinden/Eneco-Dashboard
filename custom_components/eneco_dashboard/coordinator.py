"""Coordinator: haalt meterdata en prijzen op en laat de rekenmodule de afrekenperiode doorrekenen.

Elke ronde wordt de hele afrekenperiode opnieuw berekend uit de recorder-statistieken. Pas je een
tarief aan, dan klopt de hele periode dus direct weer.
"""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import engine
from .const import (
    CONF_AANVULLING,
    CONF_AFNAME,
    CONF_AFREKENDAG,
    CONF_AFREKENMAAND,
    CONF_EIGEN_SYSTEEMBEHEER,
    CONF_SYSTEEMBEHEERDER,
    CONF_TERMIJN,
    CONF_TERUG,
    DEFAULTS,
    DOMAIN,
    EIGEN,
    UPDATE_MINUTEN,
)
from .prijzen import PrijsCache, _als_datetime, uur_sleutel

_LOGGER = logging.getLogger(__name__)


def optie(entry: ConfigEntry, sleutel: str) -> Any:
    if sleutel in entry.options:
        return entry.options[sleutel]
    return entry.data.get(sleutel, DEFAULTS[sleutel])


def lees_jaarbedragen(tekst: str) -> dict[int, float]:
    """'2026: 476,76' per regel (of gescheiden door komma/puntkomma) -> {2026: 476.76}."""
    uit: dict[int, float] = {}
    for jaar, bedrag in re.findall(r"(\d{4})\s*[:=]\s*(-?\d+(?:[.,]\d+)?)", tekst or ""):
        uit[int(jaar)] = float(bedrag.replace(",", "."))
    return uit


class EnecoCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Berekent elke ronde de afrekenperiode tot nu."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, basis_tarieven: dict, prijzen: PrijsCache) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=UPDATE_MINUTEN),
        )
        self.entry = entry
        self.prijzen = prijzen
        data = engine.voeg_samen(basis_tarieven, optie(entry, CONF_AANVULLING) or {})
        beheerder = optie(entry, CONF_SYSTEEMBEHEERDER)
        eigen = lees_jaarbedragen(optie(entry, CONF_EIGEN_SYSTEEMBEHEER)) if beheerder == EIGEN else None
        self.tarieven = engine.Tarieven(data, beheerder, eigen)
        self.prijzen.tarieven = self.tarieven
        self.afname = list(optie(entry, CONF_AFNAME) or [])
        self.terug = list(optie(entry, CONF_TERUG) or [])

    async def _async_statistieken(self, begin: datetime, eind: datetime, periode: str) -> dict[str, list[dict]]:
        ids = set(self.afname) | set(self.terug)
        if not ids or eind <= begin:
            return {}
        return await get_instance(self.hass).async_add_executor_job(
            statistics_during_period, self.hass, begin, eind, ids, periode, None, {"sum"}
        )

    async def _async_uren(self, begin: datetime, nu: datetime) -> list[engine.Uur]:
        """kWh per uur uit de statistieken; het lopende uur uit de 5-minutenstatistieken.

        Het verbruik is het verschil in ``sum`` met de vorige rij (de recorder corrigeert ``sum``
        al voor meterwissels en resets). Daarom wordt één uur vóór de periode meegelezen.
        """
        per_uur: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
        vorige: dict[str, float] = {}

        def verwerk(rijen: dict[str, list[dict]]) -> datetime | None:
            laatste = None
            for sid, lijst in rijen.items():
                index = 0 if sid in self.afname else 1
                for rij in sorted(lijst, key=lambda r: _als_datetime(r.get("start")) or begin):
                    start = _als_datetime(rij.get("start"))
                    som = rij.get("sum")
                    if start is None or som is None:
                        continue
                    if sid in vorige and start >= begin:
                        per_uur[uur_sleutel(start)][index] += float(som) - vorige[sid]
                    vorige[sid] = float(som)
                    laatste = max(laatste or start, start)
            return laatste

        laatste = verwerk(await self._async_statistieken(begin - timedelta(hours=1), nu, "hour"))
        rest_begin = max(begin, (laatste or begin - timedelta(hours=1)) + timedelta(hours=1))
        if rest_begin < nu:
            verwerk(await self._async_statistieken(rest_begin, nu, "5minute"))

        uren = []
        for sleutel, (afname, terug) in per_uur.items():
            start = datetime.fromisoformat(sleutel)
            uren.append(engine.Uur(start, max(afname, 0.0), max(terug, 0.0), self.prijzen.prijs(start)))
        return sorted(uren, key=lambda u: u.start)

    async def _async_update_data(self) -> dict[str, Any]:
        tz = dt_util.get_default_time_zone()
        nu = dt_util.now()
        start = engine.periode_start(nu.date(), int(optie(self.entry, CONF_AFREKENDAG)),
                                     int(optie(self.entry, CONF_AFREKENMAAND)))
        begin = datetime.combine(start, datetime.min.time(), tz)
        try:
            await self.prijzen.async_bijwerken(start, nu.date(), tz)
            uren = await self._async_uren(begin.astimezone(timezone.utc), nu)
        except Exception as err:  # noqa: BLE001
            raise UpdateFailed(f"Ophalen van data mislukt: {err}") from err
        resultaat = await self.hass.async_add_executor_job(
            engine.bereken, uren, self.tarieven, start, nu, tz, float(optie(self.entry, CONF_TERMIJN) or 0)
        )
        resultaat["bijgewerkt"] = nu.isoformat()
        resultaat["prijzen"] = self.prijzen.samenvatting()
        resultaat["systeembeheerder"] = self.tarieven.systeembeheer_naam
        return resultaat
