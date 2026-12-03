from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import ServiceRegistry
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.fabia_charge_controller import DOMAIN

DECISION = "sensor.fabia_charge_decision"
BATTERY = "sensor.simulated_fabia_battery"
LOCATION = "device_tracker.simulated_fabia"
PLUG = "binary_sensor.simulated_fabia_plug"
GRID = "sensor.simulated_grid_power"
CHARGER = "sensor.simulated_fabia_charger_power"
HOUSE_PHASES = [f"sensor.simulated_house_l{phase}" for phase in (1, 2, 3)]
CURRENT = "sensor.simulated_fabia_current"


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
            (BATTERY, "45", "44", "Minimum Charge Reserve is met."),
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


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_shadow_solar_replans_from_fresh_meter_and_battery_reports(hass, freezer):
    start = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
    freezer.move_to(start)
    hass.states.async_set(BATTERY, "65")
    hass.states.async_set(LOCATION, "home")
    hass.states.async_set(PLUG, "on")
    hass.states.async_set(GRID, "-1.8", {"unit_of_measurement": "kW"})
    hass.states.async_set(CHARGER, "0", {"unit_of_measurement": "W"})

    with patch.object(ServiceRegistry, "async_call", autospec=True) as call:
        form = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"],
            {
                "battery": BATTERY,
                "at_home": LOCATION,
                "plugged_in": PLUG,
                "grid_power": GRID,
                "charger_power": CHARGER,
                "minimum_surplus_w": 1400,
                "wall_kwh_per_percent": 0.4,
            },
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        assert hass.states.get(DECISION).state == "would_wait"

        # The next report arrives after freshness expires but before another check.
        for seconds in (61, 120, 165, 181):
            now = start + timedelta(seconds=seconds)
            freezer.move_to(now)
            hass.states.async_set(GRID, "-1.8", {"unit_of_measurement": "kW"})
            hass.states.async_set(CHARGER, "0", {"unit_of_measurement": "W"})
            async_fire_time_changed(hass, now)
            await hass.async_block_till_done()
            if seconds < 181:
                assert hass.states.get(DECISION).state == "would_wait"

        decision = hass.states.get(DECISION)
        assert decision.state == "would_charge_solar"
        assert decision.attributes["solar_surplus_w"] == 1800
        assert decision.attributes["remaining_wall_kwh"] == 6
        assert decision.attributes["hypothetical"] is True

        hass.states.async_set(BATTERY, "70")
        await hass.async_block_till_done()
        assert hass.states.get(DECISION).attributes["remaining_wall_kwh"] == 4

        # Both state changes reach HA before its scheduled callbacks can run.
        freezer.move_to(start + timedelta(seconds=182))
        hass.states.async_set(GRID, "0.3", {"unit_of_measurement": "kW"})
        freezer.move_to(start + timedelta(seconds=183))
        hass.states.async_set(GRID, "-1.8", {"unit_of_measurement": "kW"})
        await hass.async_block_till_done()
        decision = hass.states.get(DECISION)
        assert decision.state == "would_wait"
        assert decision.attributes["reason"] == "Waiting for sustained Solar Surplus."
        assert decision.attributes["solar_surplus_w"] == 1800

        for seconds, expected in (
            (228, "would_wait"),
            (273, "would_wait"),
            (302, "would_wait"),
            (303, "would_charge_solar"),
        ):
            freezer.move_to(start + timedelta(seconds=seconds))
            hass.states.async_set(GRID, "-1.8", {"unit_of_measurement": "kW"})
            hass.states.async_set(CHARGER, "0", {"unit_of_measurement": "W"})
            await hass.async_block_till_done()
            assert hass.states.get(DECISION).state == expected

        now = start + timedelta(seconds=364)
        freezer.move_to(now)
        async_fire_time_changed(hass, now)
        await hass.async_block_till_done()
        decision = hass.states.get(DECISION)
        assert decision.state == "would_wait"
        assert decision.attributes["solar_surplus_w"] is None
        assert "unverified" in decision.attributes["reason"]
        call.assert_not_called()


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_shadow_current_reports_reduction_immediate_pause_and_staleness(hass, freezer):
    start = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
    freezer.move_to(start)
    hass.states.async_set(BATTERY, "44")
    hass.states.async_set(LOCATION, "home")
    hass.states.async_set(PLUG, "on")
    amps = {"unit_of_measurement": "A"}
    for sensor, current in zip(HOUSE_PHASES, (12, 31, 25), strict=True):
        hass.states.async_set(sensor, str(current), amps)
    hass.states.async_set(CURRENT, "16", {**amps, "phase_draw_a": [None, 12, 12]})

    with patch.object(ServiceRegistry, "async_call", autospec=True) as call:
        form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"],
            {
                "battery": BATTERY,
                "at_home": LOCATION,
                "plugged_in": PLUG,
                "house_current_l1": HOUSE_PHASES[0],
                "house_current_l2": HOUSE_PHASES[1],
                "house_current_l3": HOUSE_PHASES[2],
                "charger_current": CURRENT,
                "equipment_cap_a": 24,
                "vehicle_cap_a": 20,
                "max_phase_voltage_v": 253,
            },
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()

        decision = hass.states.get(DECISION)
        assert decision.state == "would_charge_now"
        assert decision.attributes["hypothetical"] is True
        assert decision.attributes["requested_current_a"] == 9
        assert decision.attributes["applied_current_a"] == 16
        assert decision.attributes["current_binding_constraint"] == "house_phase_l2"

        hass.states.async_set(HOUSE_PHASES[1], "35", amps)
        await hass.async_block_till_done()
        decision = hass.states.get(DECISION)
        assert decision.state == "would_pause"
        assert decision.attributes["requested_current_a"] == 0
        assert decision.attributes["applied_current_a"] == 16
        assert decision.attributes["current_binding_constraint"] == "house_phase_l2"

        now = start + timedelta(seconds=61)
        freezer.move_to(now)
        async_fire_time_changed(hass, now)
        await hass.async_block_till_done()
        decision = hass.states.get(DECISION)
        assert decision.state == "would_pause"
        assert decision.attributes["applied_current_a"] is None
        assert decision.attributes["current_binding_constraint"] == "unverified_current"
        call.assert_not_called()
