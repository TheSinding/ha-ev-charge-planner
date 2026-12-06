"""Exercise the sidebar and dashboard through Home Assistant's WebSocket API."""

from homeassistant.components import frontend, websocket_api
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ev_charge_planner import DOMAIN

SLUG = "ev-charge-planner"


async def request(client, kind, **data):
    await client.send_json_auto_id({"type": kind, **data})
    return await client.receive_json()


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("existing_panel", [False, True])
async def test_sidebar_lifecycle(hass, hass_ws_client, existing_panel):
    assert await async_setup_component(hass, "lovelace", {})
    # Register Core's panel handler without installing the browser asset package.
    websocket_api.async_register_command(hass, frontend.websocket_get_panels)
    client = await hass_ws_client(hass)
    if existing_panel:
        frontend.async_register_built_in_panel(hass, "map", "Existing panel", frontend_url_path=SLUG)

    entry = MockConfigEntry(domain=DOMAIN, data={
        "battery": "sensor.test_battery",
        "at_home": "binary_sensor.test_home",
        "plugged_in": "binary_sensor.test_plug",
    })
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    panels = (await request(client, "get_panels"))["result"]
    assert panels[SLUG]["title"] == ("Existing panel" if existing_panel else "EV Charge Planner")
    if not existing_panel:
        assert panels[SLUG]["component_name"] == "lovelace"
        config = await request(client, "lovelace/config", url_path=SLUG)
        assert config["success"]
        assert config["result"]["views"][0]["cards"][0]["title"] == "Decision now"
        save = await request(client, "lovelace/config/save", url_path=SLUG, config={"views": []})
        assert not save["success"]

        assert await hass.config_entries.async_reload(entry.entry_id)
        panels = (await request(client, "get_panels"))["result"]
        assert panels[SLUG]["title"] == "EV Charge Planner"

    await hass.config_entries.async_remove(entry.entry_id)
    panels = (await request(client, "get_panels"))["result"]
    if existing_panel:
        assert panels[SLUG]["title"] == "Existing panel"
    else:
        assert SLUG not in panels
        assert not (await request(client, "lovelace/config", url_path=SLUG))["success"]
