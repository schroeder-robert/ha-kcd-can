"""CAN Bus (KCD): sensors, buttons and GPS from SocketCAN with KCD files."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
import os

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr

from .canbus import CanBusRuntime
from .const import (
    CONF_ACCURACY,
    CONF_BUS,
    CONF_CONDITION_SIGNAL,
    CONF_CONDITION_VALUE,
    CONF_ENCODER_MODE,
    CONF_FAULT,
    CONF_INTERFACE,
    CONF_INVERT,
    CONF_KCD_FILE,
    CONF_LONG_PRESS,
    CONF_MAPPING,
    CONF_MESSAGE,
    CONF_ONLY_CHANGES,
    CONF_RECORD_ALL,
    CONF_REST,
    CONF_SIGNAL,
    CONF_SIGNALS,
    DOMAIN,
    GPS_EXTRAS,
    SUBENTRY_BUTTONS,
    SUBENTRY_ENCODER,
    SUBENTRY_GPS,
    SUBENTRY_MESSAGE,
)
from .handlers import (
    Coordinate,
    EncoderHandler,
    EncoderMode,
    EventHandler,
    GpsHandler,
    MessageHandler,
    parse_mapping,
)
from .kcd import Bus, KcdError, load

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.DEVICE_TRACKER,
    Platform.EVENT,
    Platform.SENSOR,
]

type Handler = MessageHandler | EventHandler | EncoderHandler | GpsHandler


@dataclass
class CanData:
    """Runtime data of an interface."""

    runtime: CanBusRuntime
    bus: Bus
    handlers: dict[str, Handler] = field(default_factory=dict)


type CanConfigEntry = ConfigEntry[CanData]


def kcd_path(hass: HomeAssistant, name: str) -> str:
    """Absolute path of a KCD file (relative paths are below /config)."""
    return name if os.path.isabs(name) else hass.config.path(name)


def bus_identifier(entry: ConfigEntry) -> tuple[str, str]:
    """Device identifier of the interface (hub)."""
    return (DOMAIN, f"{entry.entry_id}_bus")


def _coordinate(data: dict, prefix: str) -> Coordinate:
    return Coordinate(
        degrees=data[f"{prefix}_degrees"],
        minutes=data.get(f"{prefix}_minutes") or None,
        fraction=data.get(f"{prefix}_fraction") or None,
        hemisphere=data.get(f"{prefix}_hemisphere") or None,
        negative_value=data.get(f"{prefix}_negative"),
    )


def build_handler(runtime: CanBusRuntime, subentry: ConfigSubentry) -> Handler:
    """Create the handler of a subentry."""
    data = subentry.data
    if subentry.subentry_type == SUBENTRY_MESSAGE:
        return MessageHandler(runtime, data[CONF_MESSAGE], list(data[CONF_SIGNALS]))
    if subentry.subentry_type == SUBENTRY_BUTTONS:
        condition_value = data.get(CONF_CONDITION_VALUE)
        return EventHandler(
            runtime,
            data[CONF_SIGNAL],
            parse_mapping(data[CONF_MAPPING]),
            data.get(CONF_CONDITION_SIGNAL) or None,
            int(condition_value) if condition_value is not None else None,
            long_press=float(data.get(CONF_LONG_PRESS) or 0) or None,
        )
    if subentry.subentry_type == SUBENTRY_ENCODER:
        return EncoderHandler(
            runtime,
            data[CONF_SIGNAL],
            EncoderMode(data[CONF_ENCODER_MODE]),
            rest=int(data.get(CONF_REST, 0)),
            invert=bool(data.get(CONF_INVERT, False)),
            only_changes=bool(data.get(CONF_ONLY_CHANGES, False)),
        )
    if subentry.subentry_type == SUBENTRY_GPS:
        return GpsHandler(
            runtime,
            latitude=_coordinate(data, "lat"),
            longitude=_coordinate(data, "lon"),
            extras={key: data[key] for key in GPS_EXTRAS if data.get(key)},
            accuracy=data.get(CONF_ACCURACY) or None,
            fault=data.get(CONF_FAULT) or None,
        )
    raise KcdError(f"unknown subentry type {subentry.subentry_type}")


async def async_setup_entry(hass: HomeAssistant, entry: CanConfigEntry) -> bool:
    """Load the KCD file and start reading the interface."""
    path = kcd_path(hass, entry.data[CONF_KCD_FILE])
    try:
        buses = await hass.async_add_executor_job(load, path)
    except KcdError as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="kcd_error",
            translation_placeholders={"file": path, "error": str(err)},
        ) from err
    bus = buses.get(entry.data[CONF_BUS])
    if bus is None:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="kcd_error",
            translation_placeholders={
                "file": path,
                "error": f"bus {entry.data[CONF_BUS]} missing",
            },
        )

    runtime = CanBusRuntime(
        entry.data[CONF_INTERFACE],
        bus,
        record_all=entry.options.get(CONF_RECORD_ALL, False),
    )
    data = CanData(runtime, bus)
    for subentry in entry.subentries.values():
        try:
            data.handlers[subentry.subentry_id] = build_handler(runtime, subentry)
        except (KcdError, ValueError) as err:
            _LOGGER.error(
                "%s (%s) cannot be set up: %s",
                subentry.title,
                subentry.subentry_type,
                err,
            )
    entry.runtime_data = data

    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={bus_identifier(entry)},
        name=entry.title,
        manufacturer="SocketCAN",
        model=f"{runtime.interface} - {bus.name}",
    )
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Subscriptions are complete now, so the kernel filters can be set.
    entry.async_create_background_task(
        hass, runtime.run(), f"{DOMAIN} {runtime.interface}"
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: CanConfigEntry) -> bool:
    """Unload; the reader task is cancelled with the entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_update_listener(hass: HomeAssistant, entry: CanConfigEntry) -> None:
    """Subentries or options changed."""
    await hass.config_entries.async_reload(entry.entry_id)
