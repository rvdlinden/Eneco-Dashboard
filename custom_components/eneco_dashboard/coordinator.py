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
    CONF_HP_AGENDA,
    CONF_HP_AGENDA_TEKST,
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
    HP_AGENDA,
    UPDATE_MINUTEN,
)
from .prijzen import PrijsCache, _als_datetime, uur_sleutel

_LOGGER = logging.getLogger(__name__)


def optie(entry: ConfigEntry, sleutel: str) -> Any:
    if sleutel in entry.options:
        return entry.options[sleutel]
    return entry.data.get(sleutel, DEFAULTS[sleutel])


def happypower_schemas(entry: ConfigEntry) -> list[dict[str, Any]]:
    """Alle HappyPower-momenten met hun ingangsdatum: eerdere plus het huidige.

    Staat de dag op "agenda", dan komt het huidige moment uit de HappyPower-afspraken in de agenda.
    Een vast ingevulde dag met tijden gaat daar boven: dan wordt de agenda niet gebruikt.
    """
    vanaf = optie(entry, CONF_HP_VANAF)
    if str(optie(entry, CONF_HP_DAG)) == HP_AGENDA:
        huidig: dict[str, Any] = {"vanaf": vanaf, "agenda": True}
    else:
        huidig = {"vanaf": vanaf, "dag": int(optie(entry, CONF_HP_DAG)),
                  "start": optie(entry, CONF_HP_START), "eind": optie(entry, CONF_HP_EIND)}
    eerder = [s for s in (optie(entry, CONF_HP_EERDER) or []) if isinstance(s, dict) and s.get("vanaf")]
    return eerder + ([huidig] if huidig["vanaf"] else [])


def agenda_momenten(antwoord: dict[str, Any], tekst: str) -> list[tuple[datetime, datetime]]:
    """(start, eind) van de afspraken uit calendar.get_events waarvan de titel ``tekst`` bevat.

    Hele-dag-afspraken tellen niet mee: een HappyPower-moment heeft altijd een begin- en eindtijd.
    """
    zoek = (tekst or "").strip().casefold()
    uit = set()
    for agenda in (antwoord or {}).values():
        for afspraak in (agenda or {}).get("events", []):
            if zoek and zoek not in str(afspraak.get("summary") or "").casefold():
                continue
            s0, s1 = str(afspraak.get("start") or ""), str(afspraak.get("end") or "")
            if len(s0) <= 10 or len(s1) <= 10:
                continue
            begin, eind = dt_util.parse_datetime(s0), dt_util.parse_datetime(s1)
            if begin is None or eind is None or eind <= begin:
                continue
            if begin.tzinfo is None:
                begin = begin.replace(tzinfo=dt_util.get_default_time_zone())
                eind = eind.replace(tzinfo=dt_util.get_default_time_zone())
            uit.add((begin, eind))
    return sorted(uit)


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
        # HappyPower-afspraken uit de agenda; voorbije momenten blijven bewaard, ook als de agenda ze kwijtraakt
        self._agenda_store: Store = Store(hass, 1, f"{DOMAIN}.happypower_agenda")
        self._agenda_cache: dict[str, str] | None = None
        self.agenda_fout: str | None = None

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
    def _kwartieren(s0: datetime, s1: datetime) -> list[tuple[str, datetime, datetime]]:
        """De klokkwartieren (UTC-sleutel, begin, eind) die een moment raakt, afgekapt op het moment."""
        uit = []
        t = s0.astimezone(timezone.utc)
        t = t.replace(minute=t.minute - t.minute % 15, second=0, microsecond=0)
        while t < s1:
            uit.append((t.isoformat(), max(t, s0), min(t + timedelta(minutes=15), s1)))
            t += timedelta(minutes=15)
        return uit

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
        """Netafname tijdens één HappyPower-moment, per klokkwartier.

        Eneco toetst het plafond per kwartier: 2,5 kWh per uur is 0,625 kWh per kwartier. Eerst de
        bewaarde waarde; anders uit de 5-minutenstatistieken, en die bewaren zodra het moment voorbij
        is; anders een schatting uit de uurtotalen naar rato van de overlap.

        Waarden van vóór versie 1.6.0 zijn per klokuur bewaard. Zolang de 5-minutenstatistieken er
        nog zijn (standaard 10 dagen) worden ze opnieuw per kwartier berekend; daarna blijft de
        waarde per klokuur staan (bron "klokuur").
        """
        if self._hp_cache is None:
            self._hp_cache = dict(await self._hp_store.async_load() or {})
        sleutel = s0.astimezone(timezone.utc).isoformat()
        bewaard = self._hp_cache.get(sleutel)
        if isinstance(bewaard, dict) and bewaard.get("blok") == 15:
            return float(bewaard["kwh"]), list(bewaard["segmenten"]), "kwartier"

        blokken = self._kwartieren(s0, s1)
        klokuren = self._klokuren(s0, s1)
        eind = min(s1, nu)
        stap = timedelta(minutes=5)
        rijen = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period, self.hass, s0 - stap, eind, set(self.afname), "5minute", None, {"sum"}
        ) if self.afname and eind > s0 else {}
        per_blok: dict[str, float] = {k: 0.0 for k, _, _ in blokken}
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
                blok = t.astimezone(timezone.utc)
                blok = blok.replace(minute=blok.minute - blok.minute % 15, second=0, microsecond=0).isoformat()
                per_blok[blok] = per_blok.get(blok, 0.0) + som - vorige
                vorige = som
                t += stap
            if not compleet or (s1 <= nu and t < s1):
                compleet = False
                break
        if compleet:
            segmenten = [{"uren": round((b - a).total_seconds() / 3600, 4), "kwh": round(per_blok.get(k, 0.0), 4)}
                         for k, a, b in blokken]
            kwh = sum(seg["kwh"] for seg in segmenten)
            if s1 <= nu:
                self._hp_cache[sleutel] = {"kwh": round(kwh, 4), "segmenten": segmenten, "blok": 15}
                await self._hp_store.async_save(self._hp_cache)
                return kwh, segmenten, "kwartier"
            return kwh, segmenten, "lopend"
        # eerder per klokuur bewaard en de 5-minutendata is opgeruimd: die waarde blijft staan
        if isinstance(bewaard, dict):
            return float(bewaard["kwh"]), list(bewaard["segmenten"]), "klokuur"
        if isinstance(bewaard, (int, float)):   # bewaard door versie 1.1.0, zonder verdeling
            return float(bewaard), [], "klokuur"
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

    async def _async_agenda(self, schemas: list[dict[str, Any]], van, nu: datetime, tz) -> list[tuple[datetime, datetime]]:
        """HappyPower-afspraken uit de gekozen agenda, van ``van`` tot twee weken vooruit."""
        if not any(s.get("agenda") for s in schemas):
            return []
        if self._agenda_cache is None:
            self._agenda_cache = dict(await self._agenda_store.async_load() or {})
        agenda = optie(self.entry, CONF_HP_AGENDA)
        self.agenda_fout = None
        gevonden: list[tuple[datetime, datetime]] = []
        if not agenda:
            self.agenda_fout = "geen_agenda"
        else:
            begin = datetime.combine(van, datetime.min.time(), tz)
            try:
                antwoord = await self.hass.services.async_call(
                    "calendar", "get_events",
                    {"entity_id": agenda, "start_date_time": begin.isoformat(),
                     "end_date_time": (nu + timedelta(days=15)).isoformat()},
                    blocking=True, return_response=True,
                )
                gevonden = agenda_momenten(antwoord, optie(self.entry, CONF_HP_AGENDA_TEKST))
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("HappyPower-agenda %s niet te lezen: %s", agenda, err)
                self.agenda_fout = "niet_bereikbaar"
        if self.agenda_fout is None:
            # toekomst volgt de agenda; het verleden blijft zoals het was (ook als een afspraak later verdwijnt)
            nieuw = {k: v for k, v in self._agenda_cache.items() if datetime.fromisoformat(k) <= nu}
            for s0, s1 in gevonden:
                nieuw[s0.astimezone(timezone.utc).isoformat()] = s1.astimezone(timezone.utc).isoformat()
            if nieuw != self._agenda_cache:
                self._agenda_cache = nieuw
                await self._agenda_store.async_save(nieuw)
        return sorted((datetime.fromisoformat(k).astimezone(tz), datetime.fromisoformat(v).astimezone(tz))
                      for k, v in self._agenda_cache.items())

    async def _async_happypower(self, uren: list[engine.Uur], start, nu: datetime, tz) -> dict[str, Any] | None:
        if not optie(self.entry, CONF_HP_AAN):
            return None
        schemas = happypower_schemas(self.entry)
        eerste, laatste = engine.happypower_maanden(start)
        tot = min(nu.astimezone(tz).date(), engine._maand_plus(laatste, 1) - timedelta(days=1))
        agenda = await self._async_agenda(schemas, eerste, nu, tz)
        afname_per_uur = {uur_sleutel(u.start): u.afname for u in uren}
        momenten = []
        for s0, s1, duur in engine.happypower_momenten(schemas, eerste, tot, tz, agenda):
            if s0 > nu:
                continue
            kwh, segmenten, bron = await self._async_hp_kwh(s0, s1, nu, afname_per_uur)
            momenten.append({"start": s0, "eind": s1, "duur": duur, "kwh": kwh, "segmenten": segmenten, "bron": bron})
        resultaat = await self.hass.async_add_executor_job(
            engine.bereken_happypower, momenten, uren, self.tarieven, start, nu, tz,
            float(optie(self.entry, CONF_HP_MAX) or 2.5),
        )
        komend = [m for m in engine.happypower_momenten(schemas, nu.astimezone(tz).date(),
                                                        nu.astimezone(tz).date() + timedelta(days=14), tz, agenda)
                  if m[1] > nu]
        resultaat["bron"] = "agenda" if schemas and schemas[-1].get("agenda") else "vast"
        resultaat["agenda"] = optie(self.entry, CONF_HP_AGENDA) if resultaat["bron"] == "agenda" else None
        resultaat["agenda_fout"] = self.agenda_fout if resultaat["bron"] == "agenda" else None
        resultaat["volgende"] = ({"start": komend[0][0].astimezone(tz).isoformat(),
                                  "eind": komend[0][1].astimezone(tz).isoformat()} if komend else None)
        # lopende en komende momenten (twee weken), voor de sensoren die op begin en eind wisselen
        resultaat["komende"] = [{"start": s0.astimezone(tz).isoformat(), "eind": s1.astimezone(tz).isoformat()}
                                for s0, s1, _ in komend]
        return resultaat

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
