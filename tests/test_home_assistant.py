from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import ServiceRegistry
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.template import Template
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import load_yaml
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.fabia_charge_controller import DOMAIN

DECISION = "sensor.fabia_charge_decision"
BATTERY = "sensor.simulated_fabia_battery"
LOCATION = "device_tracker.simulated_fabia"
PLUG = "binary_sensor.simulated_fabia_plug"
GRID = "sensor.simulated_grid_power"
CHARGER = "sensor.simulated_fabia_charger_power"
MANUAL_OVERRIDE = "select.fabia_manual_override"
HOUSE_PHASES = [f"sensor.simulated_house_l{phase}" for phase in (1, 2, 3)]
CURRENT = "sensor.simulated_fabia_current"
DASHBOARD = Path(__file__).resolve().parents[1] / "dashboards/fabia.yaml"


async def render_dashboard_card(hass, title):
    dashboard = await hass.async_add_executor_job(load_yaml, str(DASHBOARD))
    card, = (card for card in dashboard["views"][0]["cards"] if card.get("title") == title)
    return Template(card["content"], hass).async_render(parse_result=False)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_dashboard_explains_a_shadow_wait_without_actuating(hass):
    hass.states.async_set(BATTERY, "65")
    hass.states.async_set(LOCATION, "home")
    hass.states.async_set(PLUG, "on")
    with patch.object(ServiceRegistry, "async_call", autospec=True) as call:
        form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        installed = await hass.config_entries.flow.async_configure(form["flow_id"], {
            "battery": BATTERY, "at_home": LOCATION, "plugged_in": PLUG,
        })
        assert installed["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()

        decision = await render_dashboard_card(hass, "Decision now")
        assert "SHADOW — hypothetical recommendations" in decision
        assert "Charger commands: disabled" in decision
        assert "**Would wait** — No routine grid price ceiling is set." in decision
        assert "Charging policy:" not in decision
        assert "Automatic" in decision and "45%" in decision and "80%" in decision
        call.assert_not_called()


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_shadow_manual_override_hands_control_back_to_automatic_and_resets_on_unplug(hass):
    hass.states.async_set(BATTERY, "65")
    hass.states.async_set(LOCATION, "home")
    hass.states.async_set(PLUG, "on")
    hass.states.async_set(CHARGER, "0", {"unit_of_measurement": "W"})
    form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    installed = await hass.config_entries.flow.async_configure(form["flow_id"], {
        "battery": BATTERY, "at_home": LOCATION, "plugged_in": PLUG, "charger_power": CHARGER,
    })
    assert installed["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    mode = hass.states.get(MANUAL_OVERRIDE)
    assert mode.state == "Automatic"
    assert mode.attributes["options"] == ["Automatic", "Charge now", "Pause"]
    assert hass.states.get(DECISION).state == "would_wait"
    user_call = hass.services.async_call

    async def choose(option):
        await user_call("select", "select_option", {"entity_id": MANUAL_OVERRIDE, "option": option},
                        blocking=True)
        await hass.async_block_till_done()
        assert hass.states.get(DECISION).attributes["manual_override"] == option

    with patch.object(ServiceRegistry, "async_call", autospec=True) as integration_call:
        await choose("Charge now")
        decision = hass.states.get(DECISION)
        assert decision.state == "would_charge_now"
        assert decision.attributes["target_percent"] == 80
        assert decision.attributes["hypothetical"] is True
        await choose("Automatic")
        assert hass.states.get(DECISION).state == "would_wait"

        hass.states.async_set(BATTERY, "44")
        await hass.async_block_till_done()
        await choose("Pause")
        assert hass.states.get(DECISION).state == "would_wait"
        hass.states.async_set(CHARGER, "1800", {"unit_of_measurement": "W"})
        await hass.async_block_till_done()
        assert hass.states.get(DECISION).state == "would_pause"
        await choose("Automatic")
        assert hass.states.get(DECISION).state == "would_charge_now"
        await choose("Pause")
        hass.states.async_set(PLUG, "unavailable")
        await hass.async_block_till_done()
        assert hass.states.get(MANUAL_OVERRIDE).state == "Pause"
        assert await hass.config_entries.async_reload(installed["result"].entry_id)
        await hass.async_block_till_done()
        assert hass.states.get(MANUAL_OVERRIDE).state == "Pause"
        assert hass.states.get(DECISION).state == "would_wait"

        # Observe the unplug even if HA already has the next plug state queued.
        hass.states.async_set(PLUG, "off")
        hass.states.async_set(PLUG, "on")
        await hass.async_block_till_done()
        assert hass.states.get(MANUAL_OVERRIDE).state == "Automatic"
        assert hass.states.get(DECISION).state == "would_charge_now"
        integration_call.assert_not_called()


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
async def test_shadow_full_by_starts_at_latest_safe_start_then_expires(hass, freezer):
    await hass.config.async_set_time_zone("Europe/Copenhagen")
    start = datetime(2026, 12, 3, 8, tzinfo=timezone.utc)
    freezer.move_to(start)
    hass.states.async_set(BATTERY, "80")
    hass.states.async_set(LOCATION, "home")
    hass.states.async_set(PLUG, "on")
    assert await async_setup_component(hass, "input_datetime", {"input_datetime": {
        "fabia_full_by": {"has_date": True, "has_time": True},
    }})
    form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    installed = await hass.config_entries.flow.async_configure(
        form["flow_id"], {"battery": BATTERY, "at_home": LOCATION, "plugged_in": PLUG}
    )
    await hass.async_block_till_done()

    user_call = hass.services.async_call
    with patch.object(ServiceRegistry, "async_call", autospec=True) as integration_call:
        options = await hass.config_entries.options.async_init(installed["result"].entry_id)
        result = await hass.config_entries.options.async_configure(options["flow_id"], {
            "departure_wall_kwh_per_percent": 0.5,
            "departure_conservative_kw": 5,
            "departure_finish_allowance_minutes": 30,
        })
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()

        deadline = start + timedelta(hours=3)
        await user_call("input_datetime", "set_datetime", {
            "entity_id": "input_datetime.fabia_full_by", "timestamp": deadline.timestamp(),
        }, blocking=True)
        await hass.async_block_till_done()
        decision = hass.states.get(DECISION)
        assert decision.state == "would_wait"
        assert decision.attributes["target_percent"] == 100
        assert decision.attributes["hypothetical"] is True
        assert decision.attributes["latest_safe_start"] == "2026-12-03T08:30:00+00:00"
        assert decision.attributes["predicted_finish"] == "2026-12-03T11:00:00+00:00"
        assert decision.attributes["estimated_grid_cost_dkk"] is None
        plan = await render_dashboard_card(hass, "Upcoming plan")
        assert "Latest safe start: 2026-12-03 09:30 CET" in plan
        assert "Estimated next start: 2026-12-03 09:30 CET" in plan
        assert "Estimated finish: 2026-12-03 12:00 CET" in plan
        assert "Planned grid energy: 10.00 kWh" in plan
        assert "Estimated grid cost: Unknown" in plan
        assert "Unknown price" in plan and "Incomplete price coverage" in plan
        assert "Unavailable price intervals" in plan

        for time, action, infeasible in (
            (start + timedelta(minutes=30), "would_charge_now", False),
            (start + timedelta(minutes=31), "would_charge_now", True),
            (deadline, "would_wait", None),
        ):
            freezer.move_to(time)
            async_fire_time_changed(hass, time)
            await hass.async_block_till_done()
            decision = hass.states.get(DECISION)
            assert decision.state == action
            assert decision.attributes.get("deadline_infeasible") is infeasible
            if infeasible:
                assert "Departure at risk" in await render_dashboard_card(hass, "Upcoming plan")
        assert "departure_deadline" not in hass.states.get(DECISION).attributes
        integration_call.assert_not_called()


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_shadow_pause_warns_when_full_by_becomes_infeasible(
    hass, freezer, hass_ws_client, hass_owner_user,
):
    start = datetime(2026, 12, 3, 8, tzinfo=timezone.utc)
    freezer.move_to(start)
    hass.states.async_set(BATTERY, "80")
    hass.states.async_set(LOCATION, "home")
    hass.states.async_set(PLUG, "on")
    assert await async_setup_component(hass, "input_datetime", {"input_datetime": {
        "fabia_full_by": {"has_date": True, "has_time": True, "initial": "2026-12-03T11:00:00+00:00"},
    }})
    form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    installed = await hass.config_entries.flow.async_configure(form["flow_id"], {
        "battery": BATTERY, "at_home": LOCATION, "plugged_in": PLUG,
    })
    await hass.async_block_till_done()
    options = await hass.config_entries.options.async_init(installed["result"].entry_id)
    await hass.config_entries.options.async_configure(options["flow_id"], {
        "departure_wall_kwh_per_percent": 0.5,
        "departure_conservative_kw": 5,
        "departure_finish_allowance_minutes": 30,
    })
    await hass.async_block_till_done()
    user_call = hass.services.async_call
    token = await hass.auth.async_create_refresh_token(hass_owner_user, client_id="http://localhost")
    client = await hass_ws_client(hass, hass.auth.async_create_access_token(token))

    async def choose(option):
        await user_call("select", "select_option", {"entity_id": MANUAL_OVERRIDE, "option": option},
                        blocking=True)
        await hass.async_block_till_done()

    async def notifications(message_id):
        await client.send_json({"id": message_id, "type": "persistent_notification/get"})
        response = await client.receive_json()
        assert response["success"]
        return response["result"]

    with patch.object(ServiceRegistry, "async_call", autospec=True) as integration_call:
        await choose("Pause")
        assert hass.states.get(DECISION).attributes["deadline_infeasible"] is False
        assert not await notifications(1)

        now = start + timedelta(minutes=31)
        freezer.move_to(now)
        async_fire_time_changed(hass, now)
        await hass.async_block_till_done()
        decision = hass.states.get(DECISION)
        assert decision.state == "would_wait"
        assert decision.attributes["deadline_infeasible"] is True
        assert decision.attributes["departure_windows"] == []
        assert hass.states.get(MANUAL_OVERRIDE).state == "Pause"
        warning, = await notifications(2)
        assert "Pause" in warning["message"] and "Required Full Departure" in warning["message"]

        await choose("Automatic")
        assert hass.states.get(DECISION).state == "would_charge_now"
        assert not await notifications(3)
        integration_call.assert_not_called()


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_shadow_full_by_uses_measured_solar_above_the_routine_target(hass, freezer):
    start = datetime(2026, 12, 3, 8, tzinfo=timezone.utc)
    freezer.move_to(start)
    for entity, state, attributes in (
        (BATTERY, "90", {}), (LOCATION, "home", {}), (PLUG, "on", {}),
        (GRID, "-300", {"unit_of_measurement": "W"}),
        (CHARGER, "1800", {"unit_of_measurement": "W"}),
    ):
        hass.states.async_set(entity, state, attributes)
    assert await async_setup_component(hass, "input_datetime", {"input_datetime": {
        "fabia_full_by": {"has_date": True, "has_time": True, "initial": "2026-12-03T11:00:00+00:00"},
    }})
    form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    installed = await hass.config_entries.flow.async_configure(form["flow_id"], {
        "battery": BATTERY, "at_home": LOCATION, "plugged_in": PLUG,
        "grid_power": GRID, "charger_power": CHARGER,
        "minimum_surplus_w": 1400, "wall_kwh_per_percent": 0.5,
    })
    await hass.async_block_till_done()
    options = await hass.config_entries.options.async_init(installed["result"].entry_id)
    await hass.config_entries.options.async_configure(options["flow_id"], {
        "departure_wall_kwh_per_percent": 0.5,
        "departure_conservative_kw": 5,
        "departure_finish_allowance_minutes": 30,
    })
    await hass.async_block_till_done()
    assert hass.states.get(DECISION).state == "would_continue_solar"
    assert hass.states.get(DECISION).attributes["target_percent"] == 100
    upcoming = await render_dashboard_card(hass, "Upcoming plan")
    assert "Observed battery: 90.00 %" in upcoming
    assert "Solar-covered charger power: 1800.00 W" in upcoming
    assert "Planned grid energy: 5.00 kWh" in upcoming

    hass.states.async_set(BATTERY, "95")
    await hass.async_block_till_done()
    assert hass.states.get(DECISION).attributes["energy_needed_kwh"] == 2.5
    upcoming = await render_dashboard_card(hass, "Upcoming plan")
    assert "Observed battery: 95.00 %" in upcoming
    assert "Planned grid energy: 2.50 kWh" in upcoming
    assert hass.states.get(DECISION).attributes["latest_safe_start"] == "2026-12-03T10:00:00+00:00"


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
    hass.states.async_set(GRID, "-0.3", {"unit_of_measurement": "kW"})
    hass.states.async_set(CHARGER, "2800", {"unit_of_measurement": "W"})
    user_call = hass.services.async_call

    with patch.object(ServiceRegistry, "async_call", autospec=True) as call:
        form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"],
            {
                "battery": BATTERY,
                "at_home": LOCATION,
                "plugged_in": PLUG,
                "grid_power": GRID,
                "charger_power": CHARGER,
                "minimum_surplus_w": 1400,
                "wall_kwh_per_percent": 0.5,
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
        card = await render_dashboard_card(hass, "Decision now")
        assert "**Would charge now** — Battery is below the Minimum Charge Reserve." in card
        assert "Charging policy:" not in card
        safety = await render_dashboard_card(hass, "Current and safety")
        for reading in (
            "At home: Yes", "Plugged in: Yes", "Battery: 44", "Charger power: 2800 W",
            "Signed grid power: -300 W", "Solar Surplus: 3100 W", "House L1: 12 A",
            "House L2: 31 A", "House L3: 25 A", "Requested current: 9 A",
            "Applied current: 16 A", "Binding constraint: house phase l2",
            "Heartbeat: Not applicable in shadow", "Watchdog: Not applicable in shadow",
            "Last confirmed action or stop reason: Not applicable in shadow",
        ):
            assert reading in safety

        hass.states.async_set(HOUSE_PHASES[1], "35", amps)
        await hass.async_block_till_done()
        decision = hass.states.get(DECISION)
        assert decision.state == "would_pause"
        assert decision.attributes["requested_current_a"] == 0
        assert decision.attributes["applied_current_a"] == 16
        assert decision.attributes["current_binding_constraint"] == "house_phase_l2"
        card = await render_dashboard_card(hass, "Decision now")
        assert "**Would pause** — House phase L2 limits safe charging current." in card
        assert "Charging policy: Battery is below the Minimum Charge Reserve." in card

        now = start + timedelta(seconds=61)
        freezer.move_to(now)
        async_fire_time_changed(hass, now)
        await hass.async_block_till_done()
        decision = hass.states.get(DECISION)
        assert decision.state == "would_pause"
        assert decision.attributes["applied_current_a"] is None
        assert decision.attributes["current_binding_constraint"] == "unverified_current"
        card = await render_dashboard_card(hass, "Decision now")
        assert "**Would pause** — Current telemetry is unverified." in card
        assert "Charging policy: Battery is below the Minimum Charge Reserve." in card
        safety = await render_dashboard_card(hass, "Current and safety")
        assert "Applied current: Unavailable" in safety
        assert f"Stale meter inputs: {GRID}" in safety and HOUSE_PHASES[1] in safety

        # Only restore charger power, so policy can see charging but amps remain stale.
        hass.states.async_set(CHARGER, "2800", {"unit_of_measurement": "W"})
        await user_call("select", "select_option", {"entity_id": MANUAL_OVERRIDE, "option": "Pause"},
                        blocking=True)
        await hass.async_block_till_done()
        card = await render_dashboard_card(hass, "Decision now")
        assert "**Would pause** — Manual Override: Pause." in card
        assert "Current telemetry is unverified." not in card
        assert "Charging policy:" not in card
        call.assert_not_called()
