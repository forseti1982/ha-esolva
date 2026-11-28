"""Unit tests for the pure parsing helpers (no network, no HA)."""
import datetime as dt
import importlib.util
import pathlib

# load api.py in isolation (avoid importing Home Assistant deps)
_spec = importlib.util.spec_from_file_location(
    "chl_api",
    pathlib.Path(__file__).resolve().parents[1]
    / "custom_components" / "esolva" / "api.py",
)


def _load():
    # parse.py is dependency-free (no aiohttp / HA); load it with its .const import
    import sys, types
    pkg = types.ModuleType("chl")
    sys.modules["chl"] = pkg
    base = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "esolva"
    const_spec = importlib.util.spec_from_file_location("chl.const", base / "const.py")
    const_mod = importlib.util.module_from_spec(const_spec)
    sys.modules["chl.const"] = const_mod
    const_spec.loader.exec_module(const_mod)
    src = (base / "parse.py").read_text().replace("from .const import", "from chl.const import")
    mod = types.ModuleType("chl.parse")
    sys.modules["chl.parse"] = mod  # dataclass decorator resolves cls.__module__ here
    exec(compile(src, "parse.py", "exec"), mod.__dict__)
    return mod


API = _load()

SAMPLE = [{
    "meteringpoint": "CH_test", "obis": "1-1:1.29.0*255",
    "direction": "in", "unit": "kW",
    "data": [
        {"x": "2026-07-28T00:15:00+02:00", "y": 0.244},
        {"x": "2026-07-28T00:30:00+02:00", "y": 0.240},
        {"x": "2026-07-28T18:30:00+02:00", "y": 1.480},
        {"x": "2026-07-29T00:00:00+02:00", "y": 0.200},
        {"x": "2026-07-29T00:15:00+02:00", "y": 0.0},   # not-yet-uploaded
        {"x": "2026-07-29T00:30:00+02:00", "y": 0.0},
    ],
}]


def test_trailing_zeros_trimmed():
    pts = API.parse_series(SAMPLE, "in")
    assert len(pts) == 4  # two trailing zeros dropped


def test_kwh_conversion():
    pts = API.parse_series(SAMPLE, "in")
    assert pts[2].kwh == round(1.480 * 0.25, 4)  # 0.37


def test_daily_totals():
    daily = API.daily_kwh(API.parse_series(SAMPLE, "in"))
    assert daily[dt.date(2026, 7, 28)] == round(0.061 + 0.06 + 0.37, 3)
    assert daily[dt.date(2026, 7, 29)] == 0.05


def test_missing_direction_returns_empty():
    assert API.parse_series(SAMPLE, "out") == []


if __name__ == "__main__":
    test_trailing_zeros_trimmed()
    test_kwh_conversion()
    test_daily_totals()
    test_missing_direction_returns_empty()
    print("all parse tests passed")


def test_kwh_unit_series_is_converted_to_power():
    s = [{"direction": "in", "unit": "kWh", "data": [{"x": "2026-11-26T00:15:00+01:00", "y": 0.1}]}]
    p = API.parse_series(s, "in")[0]
    assert p.kwh == 0.1 and p.kw == 0.4


def test_naive_timestamp_gets_local_zone():
    s = [{"direction": "in", "unit": "kW", "data": [{"x": "2026-11-26T00:15:00", "y": 0.4}]}]
    p = API.parse_series(s, "in")[0]
    assert p.ts.tzinfo is not None and p.ts.utcoffset() == dt.timedelta(hours=1)
