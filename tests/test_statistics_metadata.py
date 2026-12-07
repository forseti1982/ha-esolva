"""The statistic metadata must satisfy current Home Assistant (mean_type, unit_class)."""
import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _coordinator():
    return importlib.import_module("custom_components.esolva.coordinator")


def test_metadata_has_mean_type_and_unit_class():
    coordinator = _coordinator()
    meta = coordinator._stat_metadata("eSolva — Netzbezug", "esolva:abc_import")
    assert meta["has_sum"] is True
    assert meta["unit_class"] == "energy"
    assert meta["unit_of_measurement"] == "kWh"
    assert meta["source"] == "esolva"
    if coordinator.StatisticMeanType is not None:
        assert meta["mean_type"] == coordinator.StatisticMeanType.NONE
        assert "has_mean" not in meta  # rejected by recent HA
    else:
        assert meta["has_mean"] is False
