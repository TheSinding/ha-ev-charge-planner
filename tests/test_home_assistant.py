from unittest.mock import patch

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import ServiceRegistry
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component
import pytest

DOMAIN = "fabia_charge_controller"
DECISION = "sensor.fabia_charge_decision"
BATTERY = "sensor.simulated_fabia_battery"
LOCATION = "device_tracker.simulated_fabia"
PLUG = "binary_sensor.simulated_fabia_plug"


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_shadow_install_publishes_reserve_plan_without_calling_services(hass):
    hass.states.async_set(BATTERY, "44", {"unit_of_measurement": "%"})
    hass.states.async_set(LOCATION, "home")
    hass.states.async_set(PLUG, "on")
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": [
                {
                    "id": slug,
                    "alias": slug,
                    "initial_state": enabled,
                    "triggers": [{"trigger": "event", "event_type": "simulated_charger"}],
                    "actions": [{"delay": "00:00:01"}],
                }
                for slug, enabled in (
                    ("old_charge_start", False),
                    ("existing_current_limiter", True),
                )
            ]
        },
    )
    automations_before = {
        state.entity_id: state.state for state in hass.states.async_all("automation")
    }
    assert automations_before == {
        "automation.old_charge_start": "off",
        "automation.existing_current_limiter": "on",
    }

    with patch.object(ServiceRegistry, "async_call", autospec=True) as call:
        form = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        assert form["type"] is FlowResultType.FORM
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], {"battery": BATTERY, "at_home": LOCATION, "plugged_in": PLUG}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()

        decision = hass.states.get(DECISION)
        assert decision.state == "would_charge_now"
        assert decision.attributes["mode"] == "shadow"
        assert decision.attributes["hypothetical"] is True
        assert decision.attributes["target_percent"] == 45
        assert decision.attributes["reason"] == "Battery is below the Minimum Charge Reserve."

        for entity_id, blocked, restored, reason in (
            (BATTERY, "45", "44", "No routine grid price ceiling is set."),
            (BATTERY, "unavailable", "44", "Fabia's battery level is unverified."),
            (LOCATION, "not_home", "home", "Fabia is away from home."),
            (LOCATION, "unknown", "home", "Fabia's location is unverified."),
            (PLUG, "off", "on", "Fabia is unplugged."),
            (PLUG, "unavailable", "on", "Fabia's plug connection is unverified."),
        ):
            hass.states.async_set(entity_id, blocked)
            await hass.async_block_till_done()
            decision = hass.states.get(DECISION)
            assert decision.state == "would_wait"
            assert decision.attributes["hypothetical"] is True
            assert decision.attributes["reason"] == reason

            hass.states.async_set(entity_id, restored)
            await hass.async_block_till_done()
            assert hass.states.get(DECISION).state == "would_charge_now"

        assert await hass.config_entries.async_unload(result["result"].entry_id)
        hass.states.async_set(BATTERY, "43")
        await hass.async_block_till_done()
        assert hass.states.get(DECISION).state == STATE_UNAVAILABLE
        call.assert_not_called()

    assert {
        state.entity_id: state.state for state in hass.states.async_all("automation")
    } == automations_before
