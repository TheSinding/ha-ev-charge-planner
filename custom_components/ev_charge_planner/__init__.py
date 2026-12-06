"""EV Charge Planner: shadow recommendations by default."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

DOMAIN = "ev_charge_planner"
PLATFORMS = ["select", "sensor"]
PLANNER_ENTITIES = (
    ("sensor", "charge_decision"), ("sensor", "grid_prices"), ("select", "manual_override"),
)
MANUAL_OVERRIDE_CHANGED = f"{DOMAIN}_manual_override_changed"
HOUSE_CURRENT_KEYS = ("house_current_l1", "house_current_l2", "house_current_l3")
CURRENT_ENTITY_KEYS = (*HOUSE_CURRENT_KEYS, "charger_current")
CURRENT_CAP_KEYS = ("equipment_cap_a", "vehicle_cap_a", "max_phase_voltage_v")
FULL_BY = "input_datetime.ev_charge_planner_full_by"
PRICE_SENSOR_ISSUE = "select_price_sensor"


def price_source(entry):
    return entry.options.get("price_sensor", entry.data.get("price_sensor"))


async def async_migrate_entry(hass: "HomeAssistant", entry: "ConfigEntry") -> bool:
    from .migration import async_migrate_v1

    if entry.version == 1:
        await async_migrate_v1(hass, entry)
    return entry.version == 2


async def async_setup_entry(hass: "HomeAssistant", entry: "ConfigEntry") -> bool:
    """Set up the Manual Override, decision sensor and sidebar dashboard."""
    from homeassistant.helpers import issue_registry as ir

    from .dashboard import async_register_dashboard

    if price_source(entry):
        ir.async_delete_issue(hass, DOMAIN, PRICE_SENSOR_ISSUE)
    else:
        ir.async_create_issue(
            hass, DOMAIN, PRICE_SENSOR_ISSUE, is_fixable=False,
            severity=ir.IssueSeverity.WARNING, translation_key=PRICE_SENSOR_ISSUE,
        )

    entry.runtime_data = None  # The select restores the override before writes are allowed.
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    async_register_dashboard(hass, entry)
    return True


async def async_unload_entry(hass: "HomeAssistant", entry: "ConfigEntry") -> bool:
    """Unload the shadow entities."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: "HomeAssistant", entry: "ConfigEntry") -> None:
    from homeassistant.helpers import issue_registry as ir

    ir.async_delete_issue(hass, DOMAIN, PRICE_SENSOR_ISSUE)
