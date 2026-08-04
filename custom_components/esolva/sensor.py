"""Sensors for eSolva.

All values are derived purely from the portal's own meter data (kW / kWh, both
directions). This integration is deliberately PRICE-AGNOSTIC — it never reads a
user's tariff helpers, so it works for every household. Turning kWh into money
(CHF, HT/NT split) belongs in each user's own Home Assistant, on top of these
sensors and the Energy Dashboard.
"""
from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfEnergy, UnitOfPower, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import CHLastgangCoordinator


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: CHLastgangCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            LatestPowerSensor(coordinator, entry),
            PeakPowerSensor(coordinator, entry),
            BaseLoadSensor(coordinator, entry),
            AvgPowerSensor(coordinator, entry),
            LastDayEnergySensor(coordinator, entry),
            AvgDailyEnergySensor(coordinator, entry),
            DayOverDayTrendSensor(coordinator, entry),
            ExportLastDaySensor(coordinator, entry),
            WindowEnergySensor(coordinator, entry),
            DataAgeSensor(coordinator, entry),
        ]
    )


class _Base(CoordinatorEntity[CHLastgangCoordinator], SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator: CHLastgangCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._attr_device_info = {
            "identifiers": {(DOMAIN, entry.entry_id)},
            "name": "eSolva",
            "manufacturer": "eSolva / Optimatik ebp portal (community integration)",
        }

    def _uid(self, suffix: str) -> str:
        return f"{self._entry.entry_id}_{suffix}"


# -- power (kW) --------------------------------------------------------------
class LatestPowerSensor(_Base):
    _attr_translation_key = "latest_power"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def unique_id(self) -> str:
        return self._uid("latest_power")

    @property
    def native_value(self) -> float | None:
        latest = self.coordinator.data.latest
        return latest.kw if latest else None

    @property
    def extra_state_attributes(self) -> dict:
        latest = self.coordinator.data.latest
        return {"interval_end": latest.ts.isoformat()} if latest else {}


class PeakPowerSensor(_Base):
    """Highest 15-minute power on the last day with data (peak load)."""

    _attr_translation_key = "peak_power"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def unique_id(self) -> str:
        return self._uid("peak_power")

    @property
    def native_value(self) -> float | None:
        peak = self.coordinator.data.peak
        return peak.kw if peak else None

    @property
    def extra_state_attributes(self) -> dict:
        peak = self.coordinator.data.peak
        if not peak:
            return {}
        return {"at": peak.ts.isoformat(), "day": self.coordinator.data.last_day.isoformat()}


class BaseLoadSensor(_Base):
    """Lowest 15-minute power on the last day = standby / base load."""

    _attr_translation_key = "base_load"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def unique_id(self) -> str:
        return self._uid("base_load")

    @property
    def native_value(self) -> float | None:
        return self.coordinator.data.base_load_kw


class AvgPowerSensor(_Base):
    """Average power across the last day."""

    _attr_translation_key = "avg_power"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def unique_id(self) -> str:
        return self._uid("avg_power")

    @property
    def native_value(self) -> float | None:
        return self.coordinator.data.avg_power_kw


# -- energy (kWh) ------------------------------------------------------------
class LastDayEnergySensor(_Base):
    _attr_translation_key = "last_day_energy"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_state_class = SensorStateClass.TOTAL

    @property
    def unique_id(self) -> str:
        return self._uid("last_day")

    @property
    def native_value(self) -> float | None:
        return self.coordinator.data.last_day_kwh

    @property
    def extra_state_attributes(self) -> dict:
        day = self.coordinator.data.last_day
        return {"day": day.isoformat()} if day else {}


class AvgDailyEnergySensor(_Base):
    """Average daily consumption across the fetched window (anomaly baseline)."""

    _attr_translation_key = "avg_daily_energy"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def unique_id(self) -> str:
        return self._uid("avg_daily")

    @property
    def native_value(self) -> float | None:
        return self.coordinator.data.avg_daily_kwh


class DayOverDayTrendSensor(_Base):
    """Percent change of the last day vs. the day before (trend)."""

    _attr_translation_key = "day_over_day"
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:trending-up"

    @property
    def unique_id(self) -> str:
        return self._uid("day_over_day")

    @property
    def native_value(self) -> float | None:
        return self.coordinator.data.day_over_day_pct

    @property
    def extra_state_attributes(self) -> dict:
        data = self.coordinator.data
        return {
            "last_day_kwh": data.last_day_kwh,
            "previous_day_kwh": data.prev_day_kwh,
        }


class ExportLastDaySensor(_Base):
    """PV feed-in (Abgabe) on the last day. Stays 'unknown' without PV."""

    _attr_translation_key = "export_last_day"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_state_class = SensorStateClass.TOTAL

    @property
    def unique_id(self) -> str:
        return self._uid("export_last_day")

    @property
    def native_value(self) -> float | None:
        return self.coordinator.data.export_last_day_kwh


class WindowEnergySensor(_Base):
    """Total consumption over the whole fetched window (diagnostic)."""

    _attr_translation_key = "window_energy"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_state_class = SensorStateClass.TOTAL
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def unique_id(self) -> str:
        return self._uid("window_total")

    @property
    def native_value(self) -> float | None:
        return self.coordinator.data.total_kwh


class DataAgeSensor(_Base):
    """Hours since the latest interval end — the T+1 freshness watchdog."""

    _attr_translation_key = "data_age"
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:clock-alert-outline"

    @property
    def unique_id(self) -> str:
        return self._uid("data_age")

    @property
    def native_value(self) -> float | None:
        latest = self.coordinator.data.latest
        if not latest:
            return None
        delta = dt_util.now() - latest.ts
        return round(delta.total_seconds() / 3600.0, 1)

    @property
    def extra_state_attributes(self) -> dict:
        latest = self.coordinator.data.latest
        return {"latest_interval_end": latest.ts.isoformat()} if latest else {}
