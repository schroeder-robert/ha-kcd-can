"""Sensors for CAN signals (message subentries and GPS extras)."""

from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import CanConfigEntry
from .const import DEFAULT_GPS_INTERVAL, DEFAULT_MIN_INTERVAL, GPS_EXTRAS
from .entity import CanEntity, unit_info
from .handlers import GpsHandler, MessageHandler
from .kcd import Signal

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up sensors for all message and GPS subentries."""
    for subentry_id, handler in entry.runtime_data.handlers.items():
        subentry = entry.subentries[subentry_id]
        entities: list[SensorEntity] = []
        if isinstance(handler, MessageHandler):
            entities = [
                CanSignalSensor(entry, subentry, handler, signal)
                for signal in handler.signals.values()
                if not signal.is_flag
            ]
        elif isinstance(handler, GpsHandler):
            entities = [
                GpsExtraSensor(entry, subentry, handler, key)
                for key in GPS_EXTRAS
                if key in handler.extras
            ]
        if entities:
            async_add_entities(entities, config_subentry_id=subentry_id)


def _configure(entity: SensorEntity, signal: Signal) -> None:
    if signal.labels:
        entity._attr_device_class = SensorDeviceClass.ENUM
        entity._attr_options = list(dict.fromkeys(signal.labels.values()))
        return
    device_class, unit = unit_info(signal.unit)
    entity._attr_device_class = device_class
    entity._attr_native_unit_of_measurement = unit
    entity._attr_state_class = SensorStateClass.MEASUREMENT
    entity._attr_suggested_display_precision = signal.decimals


def _value(signal: Signal, decoded) -> float | int | str | None:
    if decoded is None:
        return None
    if signal.labels:
        return decoded.label
    return (
        round(decoded.value, signal.decimals)
        if isinstance(decoded.value, float)
        else decoded.value
    )


class CanSignalSensor(CanEntity, SensorEntity):
    """One signal of a message."""

    def __init__(
        self,
        entry: CanConfigEntry,
        subentry: ConfigSubentry,
        handler: MessageHandler,
        signal: Signal,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(
            entry,
            subentry,
            handler,
            signal.name,
            model=handler.message.label,
            default_interval=DEFAULT_MIN_INTERVAL,
        )
        self._signal = signal
        self._attr_name = signal.name.replace("_", " ")
        _configure(self, signal)

    @property
    def native_value(self) -> float | int | str | None:
        """Latest value."""
        return _value(self._signal, self._handler.values.get(self._signal.name))


class GpsExtraSensor(CanEntity, SensorEntity):
    """Speed, altitude, heading or satellites of a GPS subentry."""

    def __init__(
        self,
        entry: CanConfigEntry,
        subentry: ConfigSubentry,
        handler: GpsHandler,
        key: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(
            entry,
            subentry,
            handler,
            key,
            model="GPS",
            default_interval=DEFAULT_GPS_INTERVAL,
        )
        self._key = key
        self._signal = handler.signals[handler.extras[key]]
        self._attr_translation_key = key
        _configure(self, self._signal)

    @property
    def native_value(self) -> float | int | str | None:
        """Latest value."""
        return _value(self._signal, self._handler.extra(self._key))
