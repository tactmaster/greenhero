"""Diagnostics for Green Hero: the raw payloads behind each sensor."""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import GreenHeroConfigEntry
from .const import CONF_REFRESH_TOKEN

# Personal or identifying fields. Device data adds serial numbers, ids and the
# names people give their equipment.
TO_REDACT = {
    CONF_REFRESH_TOKEN,
    "latitude",
    "longitude",
    "email",
    "place_id",
    "device_id",
    "resource_id",
    "profile_id",
    "serial_number",
    "name",
    "label",
}


def _by_index(per_device: Any, ids: list[str]) -> Any:
    """{device_id: payload} -> {"device_1": payload}. async_redact_data only
    redacts values, so device ids used as keys are swapped for numbers."""
    if not isinstance(per_device, dict):
        return per_device
    order = ids + [k for k in per_device if k not in ids]
    return {
        f"device_{order.index(k) + 1}": async_redact_data(v, TO_REDACT)
        for k, v in per_device.items()
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: GreenHeroConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    ids = [d["device_id"] for d in coordinator.devices]
    data = dict(coordinator.data or {})
    for key in ("device_energy", "device_settings"):
        if key in data:
            data[key] = _by_index(data[key], ids)
    live = coordinator.live
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "options": dict(entry.options),
        "place": async_redact_data(
            {
                "place_id": coordinator.place_id,
                "electricity_area": coordinator.electricity_area,
            },
            TO_REDACT,
        ),
        "last_update_success": coordinator.last_update_success,
        "data": async_redact_data(data, TO_REDACT),
        "live": {
            "interval": str(live.update_interval) if live else None,
            "last_update_success": live.last_update_success if live else None,
            "data": _by_index(live.data, ids) if live else None,
        },
    }
