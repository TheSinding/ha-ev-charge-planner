"""Fabia Charge Controller: shadow recommendations only."""

from typing import TYPE_CHECKING

from .planner import ManualOverride

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

DOMAIN = "fabia_charge_controller"
PLATFORMS = ["select", "sensor"]
MANUAL_OVERRIDE_CHANGED = f"{DOMAIN}_manual_override_changed"


async def async_setup_entry(hass: "HomeAssistant", entry: "ConfigEntry") -> bool:
    """Set up the shadow control and read-only decision sensor."""
    entry.runtime_data = ManualOverride.AUTOMATIC
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: "HomeAssistant", entry: "ConfigEntry") -> bool:
    """Unload the shadow entities."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
