"""Pure parsing helpers for the ebp meter-data response.

No network, no aiohttp, no Home Assistant deps -> unit-testable in isolation.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
from typing import Any
from zoneinfo import ZoneInfo

from .const import DIRECTION_IMPORT, INTERVAL_HOURS


_LOCAL = ZoneInfo("Europe/Zurich")


@dataclasses.dataclass
class Point:
    """A single 15-minute interval."""

    ts: dt.datetime  # interval end, tz-aware
    kw: float        # average active power in the interval
    kwh: float       # = kw * 0.25


def _trim_trailing_zeros(data: list[dict]) -> list[dict]:
    """The meter uploads T+1..T+2 late: trailing y==0.0 are 'not yet reported',
    NOT zero consumption. Cut back to the last real value."""
    last = -1
    for i, p in enumerate(data):
        if float(p.get("y", 0) or 0) != 0.0:
            last = i
    return data[: last + 1] if last >= 0 else []


def parse_series(raw: list[dict[str, Any]], direction: str = DIRECTION_IMPORT) -> list[Point]:
    """Extract one direction ('in'=import / 'out'=export) as kW/kWh points,
    trailing upload gaps trimmed."""
    series = next((s for s in raw if s.get("direction") == direction), None)
    if not series:
        return []
    energy = str(series.get("unit") or "").lower() == "kwh"  # per-interval energy, not power
    points: list[Point] = []
    for p in _trim_trailing_zeros(series.get("data", [])):
        y = float(p["y"])
        kw = y / INTERVAL_HOURS if energy else y
        ts = dt.datetime.fromisoformat(p["x"])
        if ts.tzinfo is None:  # request times carry no zone -> portal local time
            ts = ts.replace(tzinfo=_LOCAL)
        points.append(Point(ts=ts, kw=round(kw, 4), kwh=round(kw * INTERVAL_HOURS, 4)))
    return points


def daily_kwh(points: list[Point]) -> dict[dt.date, float]:
    """Aggregate interval kWh into per-day totals."""
    out: dict[dt.date, float] = {}
    for p in points:
        out[p.ts.date()] = round(out.get(p.ts.date(), 0.0) + p.kwh, 3)
    return out
