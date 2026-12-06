"""GPS position from the CAN bus."""

from __future__ import annotations

from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import CanConfigEntry
from .const import DEFAULT_GPS_INTERVAL
from .entity import CanEntity
from .handlers import GpsHandler

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up one tracker per GPS subentry."""
    for subentry_id, handler in entry.runtime_data.handlers.items():
        if isinstance(handler, GpsHandler):
            async_add_entities(
                [CanGpsTracker(entry, entry.subentries[subentry_id], handler)],
                config_subentry_id=subentry_id,
            )


class CanGpsTracker(CanEntity, TrackerEntity):
    """Vehicle position."""

    _attr_name = None
    _attr_translation_key = "position"

    def __init__(self, entry, subentry, handler: GpsHandler) -> None:
        """Initialize the tracker."""
        super().__init__(
            entry,
            subentry,
            handler,
            "position",
            model="GPS",
            default_interval=DEFAULT_GPS_INTERVAL,
        )

    @property
    def source_type(self) -> SourceType:
        """GPS."""
        return SourceType.GPS

    @property
    def latitude(self) -> float | None:
        """Latitude."""
        position = self._handler.position
        return position.latitude if position else None

    @property
    def longitude(self) -> float | None:
        """Longitude."""
        position = self._handler.position
        return position.longitude if position else None

    @property
    def location_accuracy(self) -> float:
        """Accuracy in meters (from DOP)."""
        position = self._handler.position
        return position.accuracy if position and position.accuracy is not None else 0
