"""Binary sensors for single-bit CAN signals."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import CanConfigEntry
from .entity import CanEntity
from .handlers import MessageHandler
from .kcd import Signal

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up binary sensors for flag signals of message subentries."""
    for subentry_id, handler in entry.runtime_data.handlers.items():
        if not isinstance(handler, MessageHandler):
            continue
        subentry = entry.subentries[subentry_id]
        entities = [
            CanFlagSensor(entry, subentry, handler, signal)
            for signal in handler.signals.values()
            if signal.is_flag
        ]
        if entities:
            async_add_entities(entities, config_subentry_id=subentry_id)


class CanFlagSensor(CanEntity, BinarySensorEntity):
    """A 1 bit signal; changes are written immediately."""

    def __init__(
        self,
        entry: CanConfigEntry,
        subentry: ConfigSubentry,
        handler: MessageHandler,
        signal: Signal,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(
            entry, subentry, handler, signal.name, model=handler.message.label
        )
        self._interval = 0.0
        self._signal = signal
        self._attr_name = signal.name.replace("_", " ")

    @property
    def is_on(self) -> bool | None:
        """Bit set."""
        decoded = self._handler.values.get(self._signal.name)
        return bool(decoded.raw) if decoded is not None else None
