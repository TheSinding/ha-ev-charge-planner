"""Exercise the sidebar and dashboard through Home Assistant's WebSocket API."""

from homeassistant.components import frontend, websocket_api
from homeassistant.helpers.template import Template
from homeassistant.setup import async_setup_component
from homeassistant.util.dt import utcnow
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.ev_charge_planner import DOMAIN

SLUG = "ev-charge-planner"


def view_cards(view):
    return [card for section in view["sections"] for card in section["cards"]]


async def request(client, kind, **data):
    await client.send_json_auto_id({"type": kind, **data})
    return await client.receive_json()


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("existing_panel", [False, True])
async def test_sidebar_lifecycle(hass, hass_ws_client, existing_panel, freezer):
    assert await async_setup_component(hass, "lovelace", {})
    # Register Core's panel handler without installing the browser asset package.
    websocket_api.async_register_command(hass, frontend.websocket_get_panels)
    client = await hass_ws_client(hass)
    if existing_panel:
        frontend.async_register_built_in_panel(hass, "map", "Existing panel", frontend_url_path=SLUG)

    entry = MockConfigEntry(domain=DOMAIN, version=2, data={
        "battery": "sensor.test_battery",
        "at_home": "binary_sensor.test_home",
        "plugged_in": "binary_sensor.test_plug",
        "price_sensor": "sensor.test_prices",
    }, options={"charger_power": "sensor.test_power"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    panels = (await request(client, "get_panels"))["result"]
    assert panels[SLUG]["title"] == ("Existing panel" if existing_panel else "EV Charge Planner")
    if not existing_panel:
        assert panels[SLUG]["component_name"] == "lovelace"
        config = await request(client, "lovelace/config", url_path=SLUG)
        assert config["success"]
        charging, diagnostics = config["result"]["views"]
        assert charging["type"] == diagnostics["type"] == "sections"
        assert [charging["path"], diagnostics["path"]] == ["charging", "diagnostics"]
        cards = view_cards(charging)
        controls = next(card for card in cards if card.get("title") == "Planning controls")
        full_by = "input_datetime.ev_charge_planner_full_by"
        assert hass.states.get(full_by) is None
        assert controls["entities"][0] == {
            "type": "conditional",
            "conditions": [{"condition": "state", "entity": full_by,
                            "state_not": ["unknown", "unavailable"]}],
            "row": {"entity": full_by, "name": "Full by (optional)"},
        }
        detail = view_cards(diagnostics)
        assert {card["type"] for card in detail} == {"heading", "markdown", "history-graph", "logbook"}
        bubbles = {card["name"]: card for card in cards if card["type"] == "custom:bubble-card"}
        assert bubbles["Manual Override"]["card_type"] == "select"
        assert bubbles["Manual Override"]["entity"] == "select.ev_charge_planner_manual_override"
        status = {name: bubbles[name] for name in ("Connection", "Charging status")}

        def state_text(name):
            card = status[name]
            return Template(card["state_content"], hass).async_render({"entity": card["entity"]})

        for card in status.values():
            assert (card["card_type"], card["button_type"]) == ("button", "state")
            for action in ("tap_action", "hold_action", "double_tap_action"):
                assert card[action] == card["button_action"][action] == {"action": "none"}
        assert state_text("Connection") == "Location unverified · Plug connection unverified"
        assert state_text("Charging status") == "Unverified"
        decision = next(card for card in cards if card.get("title") == "Decision now")
        text = Template(decision["content"], hass).async_render()
        assert "SHADOW" in text and "Battery: Unavailable" in text
        gauge = next(card for card in cards if card["type"] == "gauge")
        assert gauge["attribute"] not in hass.states.get(gauge["entity"]).attributes
        assert gauge["severity"] == {"red": 0, "yellow": 45, "green": 80}

        hass.states.async_set("sensor.test_battery", "65")
        hass.states.async_set("binary_sensor.test_home", "on")
        hass.states.async_set("binary_sensor.test_plug", "on")
        hass.states.async_set("sensor.test_power", "4100", {"unit_of_measurement": "W"})
        await hass.async_block_till_done()
        assert hass.states.get(gauge["entity"]).attributes[gauge["attribute"]] == 65
        assert state_text("Connection") == "At home · Plugged in"
        assert state_text("Charging status") == "Charging · 4100 W"

        freezer.tick(61)
        async_fire_time_changed(hass, utcnow())
        await hass.async_block_till_done()
        assert gauge["attribute"] not in hass.states.get(gauge["entity"]).attributes
        assert state_text("Connection") == "Location unverified · Plug connection unverified"
        assert state_text("Charging status") == "Unverified"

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
