"""Keep v1 registry IDs, dashboard links and externally supplied helpers working."""

from homeassistant.helpers import entity_registry as er

from . import CURRENT_CAP_KEYS, CURRENT_ENTITY_KEYS, DOMAIN, FULL_BY

LEGACY_VIEW_PATH = "fabia"
LEGACY_FULL_BY = "input_datetime.fabia_full_by"
WATCHDOG = "automation.ev_charge_planner_stop_only_watchdog"
LEGACY_WATCHDOG_ENTITIES = {
    WATCHDOG: "automation.fabia_stop_only_watchdog",
    "input_boolean.ev_charge_planner_watchdog_armed": "input_boolean.fabia_watchdog_armed",
}


def full_by_entities(entry):
    """Prefer the generic helper, but also listen to its v1 counterpart on upgrade."""
    return (FULL_BY, LEGACY_FULL_BY) if entry.data.get("legacy_helpers") else (FULL_BY,)


def legacy_dashboard_references(hass, entry):
    if not entry.data.get("legacy_helpers"):
        return {}
    references = {}
    if hass.states.get(FULL_BY) is None:
        references[FULL_BY] = LEGACY_FULL_BY
    if hass.states.get(WATCHDOG) is None:
        # The watchdog and its arming helper must come from the same configuration.
        references.update(LEGACY_WATCHDOG_ENTITIES)
    return references


async def async_migrate_v1(hass, entry):
    registry = er.async_get(hass)
    for platform, suffix in (
        ("sensor", "charge_decision"), ("sensor", "grid_prices"), ("select", "manual_override"),
    ):
        if entity_id := registry.async_get_entity_id(platform, DOMAIN, f"fabia_{suffix}"):
            registry.async_update_entity(entity_id, new_unique_id=f"{DOMAIN}_{suffix}")

    data = dict(entry.data)
    options = dict(entry.options)
    for key in ("grid_power", "charger_power", "minimum_surplus_w", *CURRENT_ENTITY_KEYS, *CURRENT_CAP_KEYS):
        if key in data:
            options[key] = data.pop(key)
    if "wall_kwh_per_percent" in data:
        options["solar_wall_kwh_per_percent"] = data.pop("wall_kwh_per_percent")
    hass.config_entries.async_update_entry(
        entry, version=2, data={**data, "legacy_helpers": True}, options=options,
        title="EV Charge Planner" if entry.title == "Fabia" else entry.title,
    )
