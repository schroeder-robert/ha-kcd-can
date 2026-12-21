"""Event entities for buttons and rotary knobs on the CAN bus."""

from __future__ import annotations

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import CanConfigEntry
from .entity import CanEntity
from .handlers import DECREASE, INCREASE, EncoderHandler, EventHandler

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up one event entity per buttons or encoder subentry."""
    for subentry_id, handler in entry.runtime_data.handlers.items():
        subentry = entry.subentries[subentry_id]
        if isinstance(handler, EventHandler):
            entity: EventEntity = CanButtonEvent(entry, subentry, handler)
        elif isinstance(handler, EncoderHandler):
            entity = CanEncoderEvent(entry, subentry, handler)
        else:
            continue
        async_add_entities([entity], config_subentry_id=subentry_id)


class CanButtonEvent(CanEntity, EventEntity):
    """Fires the button name on each press (``<name>_long`` when held)."""

    _attr_device_class = EventDeviceClass.BUTTON
    _attr_name = None

    def __init__(
        self, entry: CanConfigEntry, subentry: ConfigSubentry, handler: EventHandler
    ) -> None:
        """Initialize the entity."""
        super().__init__(entry, subentry, handler, "event", model="Buttons")
        self._attr_event_types = handler.event_types

    async def async_added_to_hass(self) -> None:
        """Stop a pending long press timer when the entity goes away."""
        await super().async_added_to_hass()
        self.async_on_remove(self._handler.close)

    @callback
    def _handle_update(self) -> None:
        if (event := self._handler.last_event) is not None:
            self._trigger_event(event)
            self.async_write_ha_state()


class CanEncoderEvent(CanEntity, EventEntity):
    """Fires ``increase`` / ``decrease`` with the number of steps."""

    _attr_name = None
    _attr_translation_key = "encoder"
    _attr_event_types = [INCREASE, DECREASE]

    def __init__(
        self, entry: CanConfigEntry, subentry: ConfigSubentry, handler: EncoderHandler
    ) -> None:
        """Initialize the entity."""
        super().__init__(entry, subentry, handler, "encoder", model="Rotary knob")

    @callback
    def _handle_update(self) -> None:
        steps = self._handler.last_steps
        self._trigger_event(
            INCREASE if steps > 0 else DECREASE,
            {"steps": abs(steps), "total": self._handler.total},
        )
        self.async_write_ha_state()
