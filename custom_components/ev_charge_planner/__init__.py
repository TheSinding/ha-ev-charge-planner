"""EV Charge Planner: shadow recommendations by default."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

DOMAIN = "ev_charge_planner"
PLATFORMS = ["select", "sensor"]
MANUAL_OVERRIDE_CHANGED = f"{DOMAIN}_manual_override_changed"
HOUSE_CURRENT_KEYS = ("house_current_l1", "house_current_l2", "house_current_l3")
CURRENT_ENTITY_KEYS = (*HOUSE_CURRENT_KEYS, "charger_current")
CURRENT_CAP_KEYS = ("equipment_cap_a", "vehicle_cap_a", "max_phase_voltage_v")


async def async_setup_entry(hass: "HomeAssistant", entry: "ConfigEntry") -> bool:
    """Set up the Manual Override, decision sensor and sidebar dashboard."""
    from .dashboard import async_register_dashboard

    entry.runtime_data = None  # The select restores the override before writes are allowed.
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    async_register_dashboard(hass, entry)
    return True


async def async_unload_entry(hass: "HomeAssistant", entry: "ConfigEntry") -> bool:
    """Unload the shadow entities."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
