"""Register the bundled native Home Assistant dashboard for this entry."""

import logging
from pathlib import Path

from homeassistant.components import frontend
from homeassistant.components.lovelace.const import LOVELACE_DATA, MODE_YAML
from homeassistant.components.lovelace.dashboard import LovelaceYAML
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.json import json_bytes, json_fragment

from . import DOMAIN
from .migration import LEGACY_VIEW_PATH, legacy_dashboard_references

_LOGGER = logging.getLogger(__name__)
URL_PATH = "ev-charge-planner"


class PlannerDashboard(LovelaceYAML):
    """Resolve registry IDs without editing the bundled YAML or user storage."""

    def __init__(self, hass, entry, config):
        super().__init__(hass, URL_PATH, config)
        self._entry = entry

    async def async_load(self, force):
        config = await super().async_load(force)
        registry = er.async_get(self.hass)
        references = {}
        for platform, suffix in (
            ("sensor", "charge_decision"), ("sensor", "grid_prices"), ("select", "manual_override"),
        ):
            unique_id = f"{DOMAIN}_{suffix}"
            if entity_id := registry.async_get_entity_id(platform, DOMAIN, unique_id):
                references[f"{platform}.{unique_id}"] = entity_id
        references.update(legacy_dashboard_references(self.hass, self._entry))

        def resolve(value):
            if isinstance(value, dict):
                return {key: resolve(item) for key, item in value.items()}
            if isinstance(value, list):
                return [resolve(item) for item in value]
            if isinstance(value, str):
                for default, actual in references.items():
                    value = value.replace(default, actual)
            return value

        config = resolve(config)
        if self._entry.data.get("legacy_helpers"):
            config["views"][0]["path"] = LEGACY_VIEW_PATH
        return config

    async def async_json(self, force):
        return json_fragment(json_bytes(await self.async_load(force)))


@callback
def async_register_dashboard(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Show a sidebar panel without writing to the user's Lovelace storage."""
    lovelace = hass.data.get(LOVELACE_DATA)
    if lovelace is None or hass.config.recovery_mode:
        return

    dashboards = lovelace.dashboards
    if URL_PATH in dashboards or URL_PATH in hass.data.get(frontend.DATA_PANELS, {}):
        _LOGGER.warning("Dashboard URL /%s is already in use; leaving it unchanged", URL_PATH)
        return

    # Core provides the native YAML dashboard loader but no public registration API
    # for the config it serves. Keep this Lovelace data access isolated here.
    dashboard = PlannerDashboard(hass, entry, {
        "filename": str(Path(__file__).with_name("dashboard.yaml")),
        "title": "EV Charge Planner",
        "show_in_sidebar": True,
        "require_admin": False,
    })
    dashboards[URL_PATH] = dashboard
    frontend.async_register_built_in_panel(
        hass, "lovelace", "EV Charge Planner", "mdi:ev-station",
        frontend_url_path=URL_PATH, config={"mode": MODE_YAML},
    )

    @callback
    def remove_dashboard() -> None:
        if dashboards.get(URL_PATH) is dashboard:
            dashboards.pop(URL_PATH)
            frontend.async_remove_panel(hass, URL_PATH)

    entry.async_on_unload(remove_dashboard)
