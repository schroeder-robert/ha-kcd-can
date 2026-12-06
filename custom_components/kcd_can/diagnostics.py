"""Diagnostics: received identifiers help to write KCD files."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from . import CanConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: CanConfigEntry
) -> dict[str, Any]:
    """Interface state and statistics per identifier."""
    data = entry.runtime_data
    runtime = data.runtime
    identifiers = []
    for (can_id, extended), stats in sorted(runtime.stats.items()):
        message = data.bus.message_by_id(can_id, extended)
        identifiers.append(
            {
                "id": f"0x{can_id:08X}" if extended else f"0x{can_id:03X}",
                "message": message.name if message else None,
                "count": stats.count,
                "last_data": stats.last_data.hex(" "),
            }
        )
    return {
        "data": dict(entry.data),
        "options": dict(entry.options),
        "connected": runtime.connected,
        "bus": {"name": data.bus.name, "messages": len(data.bus.messages)},
        "subentries": [
            {
                "type": s.subentry_type,
                "title": s.title,
                "data": dict(s.data),
                "loaded": s.subentry_id in data.handlers,
            }
            for s in entry.subentries.values()
        ],
        "identifiers": identifiers,
    }
