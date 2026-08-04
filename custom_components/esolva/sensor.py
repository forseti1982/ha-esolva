"""Sensors for eSolva."""
from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import CHLastgangCoordinator


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: CHLastgangCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            LatestPowerSensor(coordinator, entry),
            LastDayEnergySensor(coordinator, entry),
            WindowEnergySensor(coordinator, entry),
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


class LatestPowerSensor(_Base):
    _attr_translation_key = "latest_power"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_latest_power"

    @property
    def native_value(self) -> float | None:
        latest = self.coordinator.data.latest
        return latest.kw if latest else None

    @property
    def extra_state_attributes(self) -> dict:
        latest = self.coordinator.data.latest
        return {"interval_end": latest.ts.isoformat()} if latest else {}


class LastDayEnergySensor(_Base):
    _attr_translation_key = "last_day_energy"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_state_class = SensorStateClass.TOTAL

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_last_day"

    @property
    def native_value(self) -> float | None:
        daily = self.coordinator.data.daily
        if not daily:
            return None
        last_day = max(daily)
        return daily[last_day]

    @property
    def extra_state_attributes(self) -> dict:
        daily = self.coordinator.data.daily
        return {"day": max(daily).isoformat()} if daily else {}


class WindowEnergySensor(_Base):
    _attr_translation_key = "window_energy"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_state_class = SensorStateClass.TOTAL
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_window_total"

    @property
    def native_value(self) -> float | None:
        return self.coordinator.data.total_kwh
