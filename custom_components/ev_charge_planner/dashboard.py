"""Register the bundled native Home Assistant dashboard for this entry."""

import logging
from pathlib import Path

from homeassistant.components import frontend
from homeassistant.components.lovelace.const import LOVELACE_DATA, MODE_YAML
from homeassistant.components.lovelace.dashboard import LovelaceYAML
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback

_LOGGER = logging.getLogger(__name__)
URL_PATH = "ev-charge-planner"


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
    dashboard = LovelaceYAML(hass, URL_PATH, {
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
