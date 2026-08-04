#!/usr/bin/env python3
"""Standalone CLI to test your eSolva/ebp portal access before wiring up Home Assistant.

Self-contained (stdlib only). Reads config from ENV so no secret ever touches disk:

  export CHL_HOST=kundenportal.ewlindau.ch
  export CHL_ISSUER=https://portalauth.esolva.ch/auth/realms/EWLPortal
  export CHL_CLIENT_ID=ebp
  export CHL_MP=CH...            # your metering point
  export CHL_SUBJECT=12345       # your subject_id
  # ONE of:
  export CHL_REFRESH_TOKEN=...    # if Google/2FA login
  #   or
  export CHL_USER=...            # if local password
  export CHL_PASS=...

  python3 tools/fetch_lastgang.py            # prints daily kWh + latest kW
  python3 tools/fetch_lastgang.py --csv out.csv   # also writes a CSV

Accesses ONLY your own data. See DISCLAIMER.md.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import urllib.parse
import urllib.request

INTERVAL_HOURS = 0.25


def _env(name: str, required: bool = True) -> str | None:
    v = os.environ.get(name)
    if required and not v:
        sys.exit(f"missing env var {name}")
    return v


def _token() -> str:
    issuer = _env("CHL_ISSUER").rstrip("/")
    client_id = os.environ.get("CHL_CLIENT_ID", "ebp")
    if os.environ.get("CHL_REFRESH_TOKEN"):
        data = {"grant_type": "refresh_token", "client_id": client_id,
                "refresh_token": os.environ["CHL_REFRESH_TOKEN"]}
    else:
        data = {"grant_type": "password", "client_id": client_id,
                "scope": "openid offline_access",
                "username": _env("CHL_USER"), "password": _env("CHL_PASS")}
    req = urllib.request.Request(
        f"{issuer}/protocol/openid-connect/token",
        data=urllib.parse.urlencode(data).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())["access_token"]


def main() -> None:
    host = _env("CHL_HOST").replace("https://", "").rstrip("/")
    mp = _env("CHL_MP")
    subject = _env("CHL_SUBJECT")
    now = dt.datetime.now()
    q = urllib.parse.urlencode({
        "subject_id": subject,
        "date_from": (now - dt.timedelta(days=7)).strftime("%Y-%m-%dT00:00:00"),
        "date_to": now.strftime("%Y-%m-%dT23:59:59"),
        "aggregation": "1",
    })
    url = f"https://{host}/ebpapi/ebp/meterdatavalues/{urllib.parse.quote(mp)}?{q}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {_token()}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = json.loads(r.read())

    series = next((s for s in raw if s.get("direction") == "in"), None)
    if not series:
        sys.exit("no import series in response")
    data = series.get("data", [])
    last = max((i for i, p in enumerate(data) if float(p.get("y") or 0) != 0.0), default=-1)
    data = data[: last + 1]

    daily: dict[str, float] = {}
    rows = []
    for p in data:
        kwh = round(float(p["y"]) * INTERVAL_HOURS, 4)
        day = p["x"][:10]
        daily[day] = round(daily.get(day, 0.0) + kwh, 3)
        rows.append((p["x"], p["y"], kwh))

    print(f"Intervalle: {len(rows)}  (nachlaufende 0.0-Luecken abgeschnitten)")
    print("Tages-kWh:")
    for day in sorted(daily):
        print(f"  {day}: {daily[day]} kWh")
    if rows:
        print(f"Letzter Wert: {rows[-1][0]}  {rows[-1][1]} kW")

    if "--csv" in sys.argv:
        path = sys.argv[sys.argv.index("--csv") + 1]
        with open(path, "w") as f:
            f.write("timestamp,kW,kWh\n")
            for ts, kw, kwh in rows:
                f.write(f"{ts},{kw},{kwh}\n")
        print(f"CSV: {path}")


if __name__ == "__main__":
    main()
