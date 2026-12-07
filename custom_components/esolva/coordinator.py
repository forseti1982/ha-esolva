"""Data update coordinator for eSolva."""
from __future__ import annotations

import datetime as dt
import logging
import re
import statistics as _stats

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import StatisticData, StatisticMetaData

try:  # HA >= 2025.4: mean_type replaces has_mean (has_mean is rejected since 2026.x)
    from homeassistant.components.recorder.models import StatisticMeanType
except ImportError:  # pragma: no cover - older HA
    StatisticMeanType = None
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
)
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
    DIRECTION_EXPORT,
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


def _statistic_id(domain: str, entry_id: str, suffix: str) -> str:
    """Return a valid, unique external statistic_id for this config entry."""
    slug = _NON_SLUG_RE.sub("_", entry_id.lower()).strip("_") or "entry"
    return f"{domain}:{slug}_{suffix}"



def _stat_metadata(name: str, statistic_id: str) -> StatisticMetaData:
    """Metadata for an external kWh sum statistic, valid on old and new HA.

    New HA versions refuse metadata without ``mean_type`` ("Statistics metadata
    must specify mean_type") and require ``unit_class`` for unit-bearing
    statistics, so both are set; ``has_mean`` is only used on HA without
    StatisticMeanType."""
    meta: dict = {
        "has_sum": True,
        "name": name,
        "source": DOMAIN,
        "statistic_id": statistic_id,
        "unit_of_measurement": UnitOfEnergy.KILO_WATT_HOUR,
        "unit_class": "energy",
    }
    if StatisticMeanType is not None:
        meta["mean_type"] = StatisticMeanType.NONE
    else:  # pragma: no cover - older HA
        meta["has_mean"] = False
    return StatisticMetaData(**meta)

class CHLastgangData:
    """Parsed result of one poll, with derived metrics.

    All metrics are computed from the *last day that actually has data*. Because
    the meter is T+1, that is normally yesterday (a complete day); the current
    day has no data yet and trailing upload gaps are already trimmed in parse.
    """

    def __init__(self, import_points: list[Point], export_points: list[Point]) -> None:
        self.points = import_points
        self.export_points = export_points
        self.daily = daily_kwh(import_points)
        self.daily_export = daily_kwh(export_points)
        self.latest = import_points[-1] if import_points else None
        self.total_kwh = round(sum(p.kwh for p in import_points), 3)
        self.export_total_kwh = round(sum(p.kwh for p in export_points), 3)

    # -- day selection -------------------------------------------------------
    @property
    def last_day(self) -> dt.date | None:
        return max(self.daily) if self.daily else None

    def _day_points(self, day: dt.date) -> list[Point]:
        return [p for p in self.points if p.ts.date() == day]

    # -- energy metrics ------------------------------------------------------
    @property
    def last_day_kwh(self) -> float | None:
        return self.daily.get(self.last_day) if self.last_day else None

    @property
    def prev_day_kwh(self) -> float | None:
        days = sorted(self.daily)
        return self.daily[days[-2]] if len(days) >= 2 else None

    @property
    def avg_daily_kwh(self) -> float | None:
        vals = list(self.daily.values())
        return round(_stats.fmean(vals), 3) if vals else None

    @property
    def day_over_day_pct(self) -> float | None:
        cur, prev = self.last_day_kwh, self.prev_day_kwh
        if cur is None or not prev:
            return None
        return round((cur - prev) / prev * 100.0, 1)

    @property
    def export_last_day_kwh(self) -> float | None:
        if not self.daily_export or self.last_day is None:
            return None
        return self.daily_export.get(self.last_day)

    # -- power metrics (of the last complete day) ----------------------------
    @property
    def peak(self) -> Point | None:
        if self.last_day is None:
            return None
        pts = self._day_points(self.last_day)
        return max(pts, key=lambda p: p.kw) if pts else None

    @property
    def base_load_kw(self) -> float | None:
        if self.last_day is None:
            return None
        pts = self._day_points(self.last_day)
        return round(min((p.kw for p in pts), default=0.0), 3) if pts else None

    @property
    def avg_power_kw(self) -> float | None:
        if self.last_day is None:
            return None
        pts = self._day_points(self.last_day)
        return round(_stats.fmean([p.kw for p in pts]), 3) if pts else None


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

        data = CHLastgangData(
            parse_series(raw, DIRECTION_IMPORT),
            parse_series(raw, DIRECTION_EXPORT),
        )
        await self._import_statistics(data)
        return data

    # -- statistics ----------------------------------------------------------
    async def _import_statistics(self, data: CHLastgangData) -> None:
        """Feed hourly cumulative kWh into HA long-term statistics so the value
        can be used as a grid source in the Energy Dashboard.

        The running sum is GLOBALLY MONOTONIC: each import continues from the
        last stored sum and only appends hours newer than what is already
        stored. This keeps per-period deltas correct across polls AND lets the
        one-time archive backfill share the same code path.
        """
        await self._import_range(data.points, "import", "eSolva — Netzbezug")
        if data.export_points:
            await self._import_range(data.export_points, "export", "eSolva — Einspeisung")

    async def _last_sum_and_start(self, stat_id: str) -> tuple[float, dt.datetime | None]:
        """Return (last cumulative sum, last stored hour) for a statistic, or
        (0.0, None) if it has no history yet."""
        last = await get_instance(self.hass).async_add_executor_job(
            get_last_statistics, self.hass, 1, stat_id, True, {"sum"}
        )
        rows = last.get(stat_id) if last else None
        if not rows:
            return 0.0, None
        row = rows[0]
        running = float(row.get("sum") or 0.0)
        start = row.get("start")
        if isinstance(start, (int, float)):
            start = dt_util.utc_from_timestamp(start)
        return running, start

    async def _import_range(self, points: list[Point], suffix: str, name: str) -> int:
        """Aggregate 15-min kWh to hourly buckets and append to the statistic,
        continuing the cumulative sum and skipping already-stored hours.
        Returns the number of hourly rows written."""
        if not points:
            return 0
        stat_id = _statistic_id(DOMAIN, self.entry.entry_id, suffix)
        running, last_start = await self._last_sum_and_start(stat_id)

        hourly: dict[dt.datetime, float] = {}
        for p in points:
            bucket = dt_util.as_utc(p.ts.replace(minute=0, second=0, microsecond=0))
            if last_start is not None and bucket <= last_start:
                continue  # already stored — never rewrite history
            hourly[bucket] = round(hourly.get(bucket, 0.0) + p.kwh, 4)

        if not hourly:
            return 0
        stats: list[StatisticData] = []
        for start in sorted(hourly):
            running = round(running + hourly[start], 4)
            stats.append(StatisticData(start=start, state=hourly[start], sum=running))

        metadata = _stat_metadata(name, stat_id)
        async_add_external_statistics(self.hass, metadata, stats)
        return len(stats)

    @staticmethod
    def _accumulate(hourly: dict[dt.datetime, float], points: list[Point]) -> None:
        """Add 15-min points into an hourly-bucket dict (UTC hour keys)."""
        for p in points:
            bucket = dt_util.as_utc(p.ts.replace(minute=0, second=0, microsecond=0))
            hourly[bucket] = round(hourly.get(bucket, 0.0) + p.kwh, 4)

    def _write_full_series(
        self, suffix: str, name: str, hourly: dict[dt.datetime, float]
    ) -> int:
        """Write a COMPLETE statistic in one shot with a single monotonic
        cumulative sum built from 0. Race-free (no mid-flight reads)."""
        if not hourly:
            return 0
        running = 0.0
        stats: list[StatisticData] = []
        for start in sorted(hourly):
            running = round(running + hourly[start], 4)
            stats.append(StatisticData(start=start, state=hourly[start], sum=running))
        metadata = _stat_metadata(
            name, _statistic_id(DOMAIN, self.entry.entry_id, suffix)
        )
        async_add_external_statistics(self.hass, metadata, stats)
        return len(stats)

    async def async_import_history(self, days_back: int = 730) -> dict:
        """One-time backfill: pull the archive in chunks, collect ALL hours
        first, then rebuild each statistic in a SINGLE monotonic write. Reading
        get_last_statistics between chunks races with the recorder's async
        write queue and produces a non-monotonic sum, so we never do that here."""
        now = dt_util.now()
        oldest = (now - dt.timedelta(days=days_back)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        # wipe both statistics for a clean rebuild
        get_instance(self.hass).async_clear_statistics(
            [
                _statistic_id(DOMAIN, self.entry.entry_id, "import"),
                _statistic_id(DOMAIN, self.entry.entry_id, "export"),
            ]
        )

        imp_hourly: dict[dt.datetime, float] = {}
        exp_hourly: dict[dt.datetime, float] = {}
        chunk = dt.timedelta(days=60)
        cursor = oldest
        while cursor < now:
            chunk_to = min(cursor + chunk, now)
            try:
                raw = await self.api.async_get_meterdata(cursor, chunk_to)
            except (ApiError, AuthError) as err:
                _LOGGER.warning("import_history: chunk %s..%s failed: %s", cursor, chunk_to, err)
                cursor = chunk_to
                continue
            self._accumulate(imp_hourly, parse_series(raw, DIRECTION_IMPORT))
            self._accumulate(exp_hourly, parse_series(raw, DIRECTION_EXPORT))
            cursor = chunk_to

        written_import = self._write_full_series("import", "eSolva — Netzbezug", imp_hourly)
        written_export = self._write_full_series("export", "eSolva — Einspeisung", exp_hourly)

        _LOGGER.info(
            "import_history: wrote %s import + %s export hours back to %s",
            written_import, written_export, oldest.date(),
        )
        return {
            "import_hours": written_import,
            "export_hours": written_export,
            "from": oldest.date().isoformat(),
        }
