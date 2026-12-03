"""Fabia Charge Controller: shadow recommendations only."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

DOMAIN = "fabia_charge_controller"
PLATFORMS = ["sensor"]
HOUSE_CURRENT_KEYS = ("house_current_l1", "house_current_l2", "house_current_l3")
CURRENT_ENTITY_KEYS = (*HOUSE_CURRENT_KEYS, "charger_current")
CURRENT_CAP_KEYS = ("equipment_cap_a", "vehicle_cap_a", "max_phase_voltage_v")


async def async_setup_entry(hass: "HomeAssistant", entry: "ConfigEntry") -> bool:
    """Set up the read-only decision sensor."""
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: "HomeAssistant", entry: "ConfigEntry") -> bool:
    """Unload the decision sensor."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
