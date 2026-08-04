"""Data update coordinator for eSolva."""
from __future__ import annotations

import datetime as dt
import logging
import re

from homeassistant.components.recorder.models import StatisticData, StatisticMetaData
from homeassistant.components.recorder.statistics import async_add_external_statistics
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import ApiError, AuthError, CHLastgangApi
from .parse import Point, daily_kwh, parse_series
from .const import (
    CONF_REFRESH_TOKEN,
    DIRECTION_IMPORT,
    DOMAIN,
    HISTORY_DAYS,
    UPDATE_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

# HA requires an external statistic_id of the form "<domain>:<object_id>", where
# object_id is a slug: only [a-z0-9_], no leading/trailing "_", no "__". A config
# entry_id is an UPPERCASE ULID, which HA rejects verbatim ("Invalid statistic_id").
# This builds a guaranteed-valid, per-entry unique id from any entry_id.
_NON_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _statistic_id(domain: str, entry_id: str) -> str:
    """Return a valid, unique external statistic_id for this config entry."""
    slug = _NON_SLUG_RE.sub("_", entry_id.lower()).strip("_") or "entry"
    return f"{domain}:{slug}_import"


class CHLastgangData:
    """Parsed result of one poll."""

    def __init__(self, points: list[Point]) -> None:
        self.points = points
        self.daily = daily_kwh(points)
        self.latest = points[-1] if points else None
        self.total_kwh = round(sum(p.kwh for p in points), 3)


class CHLastgangCoordinator(DataUpdateCoordinator[CHLastgangData]):
    """Fetch the load curve once every few hours (data is T+1)."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: CHLastgangApi) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=UPDATE_INTERVAL)
        self.entry = entry
        self.api = api

    async def _async_update_data(self) -> CHLastgangData:
        now = dt_util.now()
        date_from = (now - dt.timedelta(days=HISTORY_DAYS)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        date_to = now.replace(hour=23, minute=59, second=59, microsecond=0)
        try:
            raw = await self.api.async_get_meterdata(date_from, date_to)
        except AuthError as err:
            # GUARDRAIL: credentials were rejected -> STOP polling and ask the
            # user to re-authenticate. Never re-try bad credentials on a schedule
            # (that is what trips Keycloak's brute-force account lockout).
            raise ConfigEntryAuthFailed(str(err)) from err
        except ApiError as err:
            # transient (network / 5xx) -> HA retries at the next interval only
            raise UpdateFailed(f"api: {err}") from err

        # persist a rotated refresh token, if any
        if self.api.refresh_token and self.api.refresh_token != self.entry.data.get(
            CONF_REFRESH_TOKEN
        ):
            self.hass.config_entries.async_update_entry(
                self.entry,
                data={**self.entry.data, CONF_REFRESH_TOKEN: self.api.refresh_token},
            )

        data = CHLastgangData(parse_series(raw, DIRECTION_IMPORT))
        await self._async_import_statistics(data)
        return data

    async def _async_import_statistics(self, data: CHLastgangData) -> None:
        """Feed hourly cumulative kWh into HA long-term statistics so the value
        can be used as a grid source in the Energy Dashboard.

        VERIFY: on first install, confirm the statistic appears under
        Developer Tools -> Statistics and that the Energy Dashboard accepts it.
        """
        if not data.points:
            return
        # aggregate 15-min kWh to hourly buckets
        hourly: dict[dt.datetime, float] = {}
        for p in data.points:
            bucket = p.ts.replace(minute=0, second=0, microsecond=0)
            hourly[bucket] = round(hourly.get(bucket, 0.0) + p.kwh, 4)

        running = 0.0
        stats: list[StatisticData] = []
        for start in sorted(hourly):
            running = round(running + hourly[start], 4)
            stats.append(StatisticData(start=start, state=hourly[start], sum=running))

        metadata = StatisticMetaData(
            has_mean=False,
            has_sum=True,
            name="eSolva — Netzbezug",
            source=DOMAIN,
            statistic_id=_statistic_id(DOMAIN, self.entry.entry_id),
            unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        )
        async_add_external_statistics(self.hass, metadata, stats)
