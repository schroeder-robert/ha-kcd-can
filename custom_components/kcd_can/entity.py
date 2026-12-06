"""Base entity and unit mapping for CAN signals."""

from __future__ import annotations

import time
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import (
    DEGREE,
    PERCENTAGE,
    REVOLUTIONS_PER_MINUTE,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfFrequency,
    UnitOfLength,
    UnitOfPower,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
    UnitOfTime,
    UnitOfVolume,
)
from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.event import async_call_later

from . import CanConfigEntry, Handler, bus_identifier
from .const import CONF_MIN_INTERVAL, DOMAIN

UNITS: dict[str, tuple[SensorDeviceClass | None, str]] = {
    "mph": (SensorDeviceClass.SPEED, UnitOfSpeed.MILES_PER_HOUR),
    "km/h": (SensorDeviceClass.SPEED, UnitOfSpeed.KILOMETERS_PER_HOUR),
    "kmh": (SensorDeviceClass.SPEED, UnitOfSpeed.KILOMETERS_PER_HOUR),
    "kph": (SensorDeviceClass.SPEED, UnitOfSpeed.KILOMETERS_PER_HOUR),
    "m/s": (SensorDeviceClass.SPEED, UnitOfSpeed.METERS_PER_SECOND),
    "ft": (SensorDeviceClass.DISTANCE, UnitOfLength.FEET),
    "feet": (SensorDeviceClass.DISTANCE, UnitOfLength.FEET),
    "m": (SensorDeviceClass.DISTANCE, UnitOfLength.METERS),
    "cm": (SensorDeviceClass.DISTANCE, UnitOfLength.CENTIMETERS),
    "mm": (SensorDeviceClass.DISTANCE, UnitOfLength.MILLIMETERS),
    "km": (SensorDeviceClass.DISTANCE, UnitOfLength.KILOMETERS),
    "mi": (SensorDeviceClass.DISTANCE, UnitOfLength.MILES),
    "miles": (SensorDeviceClass.DISTANCE, UnitOfLength.MILES),
    "degc": (SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS),
    "°c": (SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS),
    "celsius": (SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS),
    "degf": (SensorDeviceClass.TEMPERATURE, UnitOfTemperature.FAHRENHEIT),
    "°f": (SensorDeviceClass.TEMPERATURE, UnitOfTemperature.FAHRENHEIT),
    "v": (SensorDeviceClass.VOLTAGE, UnitOfElectricPotential.VOLT),
    "volt": (SensorDeviceClass.VOLTAGE, UnitOfElectricPotential.VOLT),
    "mv": (SensorDeviceClass.VOLTAGE, UnitOfElectricPotential.MILLIVOLT),
    "a": (SensorDeviceClass.CURRENT, UnitOfElectricCurrent.AMPERE),
    "ma": (SensorDeviceClass.CURRENT, UnitOfElectricCurrent.MILLIAMPERE),
    "w": (SensorDeviceClass.POWER, UnitOfPower.WATT),
    "kw": (SensorDeviceClass.POWER, UnitOfPower.KILO_WATT),
    "kpa": (SensorDeviceClass.PRESSURE, UnitOfPressure.KPA),
    "bar": (SensorDeviceClass.PRESSURE, UnitOfPressure.BAR),
    "psi": (SensorDeviceClass.PRESSURE, UnitOfPressure.PSI),
    "l": (SensorDeviceClass.VOLUME_STORAGE, UnitOfVolume.LITERS),
    "hz": (SensorDeviceClass.FREQUENCY, UnitOfFrequency.HERTZ),
    "s": (SensorDeviceClass.DURATION, UnitOfTime.SECONDS),
    "ms": (SensorDeviceClass.DURATION, UnitOfTime.MILLISECONDS),
    "%": (None, PERCENTAGE),
    "rpm": (None, REVOLUTIONS_PER_MINUTE),
    "deg": (None, DEGREE),
    "degrees": (None, DEGREE),
    "°": (None, DEGREE),
}


def unit_info(unit: str) -> tuple[SensorDeviceClass | None, str | None]:
    """Device class and unit for a KCD unit string."""
    if not unit:
        return None, None
    return UNITS.get(unit.strip().lower(), (None, unit))


class CanEntity(Entity):
    """An entity of a subentry; each subentry is its own device."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        entry: CanConfigEntry,
        subentry: ConfigSubentry,
        handler: Handler,
        key: str,
        *,
        model: str,
        default_interval: float = 0.0,
    ) -> None:
        """Initialize the entity."""
        self._handler = handler
        self._runtime = entry.runtime_data.runtime
        self._interval = float(subentry.data.get(CONF_MIN_INTERVAL, default_interval))
        self._last_write = 0.0
        self._pending: CALLBACK_TYPE | None = None
        self._attr_unique_id = f"{entry.entry_id}_{subentry.subentry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_{subentry.subentry_id}")},
            name=subentry.title,
            manufacturer="CAN bus",
            model=model,
            via_device=bus_identifier(entry),
        )

    @property
    def available(self) -> bool:
        """Available while the interface is up."""
        return self._runtime.connected

    async def async_added_to_hass(self) -> None:
        """Listen to the handler and the interface state."""
        self.async_on_remove(self._handler.add_listener(self._handle_update))
        self.async_on_remove(self._runtime.on_status(self._handle_status))
        self.async_on_remove(self._cancel_pending)

    @callback
    def _cancel_pending(self) -> None:
        if self._pending is not None:
            self._pending()
            self._pending = None

    @callback
    def _handle_status(self, _connected: bool) -> None:
        self.async_write_ha_state()

    @callback
    def _handle_update(self) -> None:
        """New values: write at most once per interval, the latest wins."""
        if self._interval <= 0:
            self.async_write_ha_state()
            return
        wait = self._last_write + self._interval - time.monotonic()
        if wait <= 0:
            self._write()
        elif self._pending is None:
            self._pending = async_call_later(self.hass, wait, self._write_later)

    @callback
    def _write(self) -> None:
        self._last_write = time.monotonic()
        self.async_write_ha_state()

    @callback
    def _write_later(self, _now: Any) -> None:
        self._pending = None
        self._write()
