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
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import engine
from .const import (
    CONF_AANVULLING,
    CONF_AFNAME,
    CONF_AFREKENDAG,
    CONF_AFREKENMAAND,
    CONF_EIGEN_SYSTEEMBEHEER,
    CONF_HP_AAN,
    CONF_HP_DAG,
    CONF_HP_EERDER,
    CONF_HP_EIND,
    CONF_HP_MAX,
    CONF_HP_START,
    CONF_HP_VANAF,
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


def happypower_schemas(entry: ConfigEntry) -> list[dict[str, Any]]:
    """Alle HappyPower-momenten met hun ingangsdatum: eerdere plus het huidige."""
    huidig = {"vanaf": optie(entry, CONF_HP_VANAF), "dag": int(optie(entry, CONF_HP_DAG)),
              "start": optie(entry, CONF_HP_START), "eind": optie(entry, CONF_HP_EIND)}
    eerder = [s for s in (optie(entry, CONF_HP_EERDER) or []) if isinstance(s, dict) and s.get("vanaf")]
    return eerder + ([huidig] if huidig["vanaf"] else [])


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
        # kWh per HappyPower-moment uit kwartierdata; HA bewaart 5-minutenstatistieken maar kort
        self._hp_store: Store = Store(hass, 1, f"{DOMAIN}.happypower")
        self._hp_cache: dict[str, float] | None = None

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

    @staticmethod
    def _klokuren(s0: datetime, s1: datetime) -> list[tuple[str, datetime, datetime]]:
        """De klokuren (UTC-sleutel, begin, eind) die een moment raakt, afgekapt op het moment."""
        uit = []
        t = s0.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
        while t < s1:
            uit.append((uur_sleutel(t), max(t, s0), min(t + timedelta(hours=1), s1)))
            t += timedelta(hours=1)
        return uit

    async def _async_hp_kwh(self, s0: datetime, s1: datetime, nu: datetime,
                            afname_per_uur: dict[str, float]) -> tuple[float, list[dict], str]:
        """Netafname tijdens één HappyPower-moment, per klokuur (Eneco toetst het plafond per uur).

        Eerst de bewaarde waarde; anders uit de 5-minutenstatistieken, en die bewaren zodra het
        moment voorbij is; anders een schatting uit de uurtotalen naar rato van de overlap.
        """
        if self._hp_cache is None:
            self._hp_cache = dict(await self._hp_store.async_load() or {})
        sleutel = s0.astimezone(timezone.utc).isoformat()
        bewaard = self._hp_cache.get(sleutel)
        if isinstance(bewaard, dict):
            return float(bewaard["kwh"]), list(bewaard["segmenten"]), "kwartier"
        if isinstance(bewaard, (int, float)):   # bewaard door versie 1.1.0, zonder verdeling per uur
            return float(bewaard), [], "kwartier"

        klokuren = self._klokuren(s0, s1)
        eind = min(s1, nu)
        stap = timedelta(minutes=5)
        rijen = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period, self.hass, s0 - stap, eind, set(self.afname), "5minute", None, {"sum"}
        ) if self.afname and eind > s0 else {}
        per_uur: dict[str, float] = {k: 0.0 for k, _, _ in klokuren}
        compleet = bool(self.afname)
        for sid in self.afname:
            per_start = {}
            for rij in rijen.get(sid, []):
                t = _als_datetime(rij.get("start"))
                if t is not None and rij.get("sum") is not None:
                    per_start[t] = float(rij["sum"])
            vorige = per_start.get(s0 - stap)
            if vorige is None:
                compleet = False
                break
            t = s0
            while t + stap <= eind:
                som = per_start.get(t)
                if som is None:
                    compleet = False
                    break
                per_uur[uur_sleutel(t)] = per_uur.get(uur_sleutel(t), 0.0) + som - vorige
                vorige = som
                t += stap
            if not compleet or (s1 <= nu and t < s1):
                compleet = False
                break
        if compleet:
            segmenten = [{"uren": round((b - a).total_seconds() / 3600, 4), "kwh": round(per_uur.get(k, 0.0), 4)}
                         for k, a, b in klokuren]
            kwh = sum(seg["kwh"] for seg in segmenten)
            if s1 <= nu:
                self._hp_cache[sleutel] = {"kwh": round(kwh, 4), "segmenten": segmenten}
                await self._hp_store.async_save(self._hp_cache)
                return kwh, segmenten, "kwartier"
            return kwh, segmenten, "lopend"
        # schatting uit uurdata: per klokuur naar rato van de overlap
        segmenten, precies = [], True
        for k, a, b in klokuren:
            b = min(b, nu)
            deel = max(0.0, (b - a).total_seconds() / 3600)
            if deel < 1:
                precies = False
            segmenten.append({"uren": round((min(b, s1) - a).total_seconds() / 3600, 4),
                              "kwh": afname_per_uur.get(k, 0.0) * deel})
        kwh = sum(seg["kwh"] for seg in segmenten)
        return kwh, segmenten, ("uur" if precies and s1 <= nu else "schatting" if s1 <= nu else "lopend")

    async def _async_happypower(self, uren: list[engine.Uur], start, nu: datetime, tz) -> dict[str, Any] | None:
        if not optie(self.entry, CONF_HP_AAN):
            return None
        schemas = happypower_schemas(self.entry)
        eerste, laatste = engine.happypower_maanden(start)
        tot = min(nu.astimezone(tz).date(), engine._maand_plus(laatste, 1) - timedelta(days=1))
        afname_per_uur = {uur_sleutel(u.start): u.afname for u in uren}
        momenten = []
        for s0, s1, duur in engine.happypower_momenten(schemas, eerste, tot, tz):
            if s0 > nu:
                continue
            kwh, segmenten, bron = await self._async_hp_kwh(s0, s1, nu, afname_per_uur)
            momenten.append({"start": s0, "eind": s1, "duur": duur, "kwh": kwh, "segmenten": segmenten, "bron": bron})
        return await self.hass.async_add_executor_job(
            engine.bereken_happypower, momenten, uren, self.tarieven, start, nu, tz,
            float(optie(self.entry, CONF_HP_MAX) or 2.5),
        )

    async def _async_update_data(self) -> dict[str, Any]:
        tz = dt_util.get_default_time_zone()
        nu = dt_util.now()
        start = engine.periode_start(nu.date(), int(optie(self.entry, CONF_AFREKENDAG)),
                                     int(optie(self.entry, CONF_AFREKENMAAND)))
        # met HappyPower ook de maanden vóór de periode die op deze nota komen (maandgemiddelde)
        vanaf = min(start, engine.happypower_maanden(start)[0]) if optie(self.entry, CONF_HP_AAN) else start
        begin = datetime.combine(vanaf, datetime.min.time(), tz)
        try:
            await self.prijzen.async_bijwerken(vanaf, nu.date() + timedelta(days=1), tz)
            uren = await self._async_uren(begin.astimezone(timezone.utc), nu)
            happypower = await self._async_happypower(uren, start, nu, tz)
        except Exception as err:  # noqa: BLE001
            raise UpdateFailed(f"Ophalen van data mislukt: {err}") from err
        resultaat = await self.hass.async_add_executor_job(
            engine.bereken, uren, self.tarieven, start, nu, tz, float(optie(self.entry, CONF_TERMIJN) or 0), happypower
        )
        resultaat["bijgewerkt"] = nu.isoformat()
        vandaag = nu.astimezone(tz).date()
        resultaat["markt"] = {
            "vandaag": engine.marktprijzen(self.prijzen.prijs, vandaag, self.tarieven, tz),
            "morgen": engine.marktprijzen(self.prijzen.prijs, vandaag + timedelta(days=1), self.tarieven, tz),
            "datum_vandaag": vandaag.isoformat(),
            "datum_morgen": (vandaag + timedelta(days=1)).isoformat(),
        }
        resultaat["prijzen"] = self.prijzen.samenvatting()
        resultaat["systeembeheerder"] = self.tarieven.systeembeheer_naam
        return resultaat
