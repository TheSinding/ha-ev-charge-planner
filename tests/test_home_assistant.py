import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import ServiceRegistry
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.template import Template
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import load_yaml
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.ev_charge_planner import DOMAIN

DECISION = "sensor.ev_charge_planner_charge_decision"
BATTERY = "sensor.simulated_ev_battery"
LOCATION = "device_tracker.simulated_ev"
PLUG = "binary_sensor.simulated_ev_plug"
GRID = "sensor.simulated_grid_power"
CHARGER = "sensor.simulated_ev_charger_power"
MANUAL_OVERRIDE = "select.ev_charge_planner_manual_override"
HOUSE_PHASES = [f"sensor.simulated_house_l{phase}" for phase in (1, 2, 3)]
CURRENT = "sensor.simulated_ev_current"
DASHBOARD = Path(__file__).resolve().parents[1] / "custom_components/ev_charge_planner/dashboard.yaml"
VEHICLE_TARGET = "sensor.simulated_ev_target"
SESSION = "binary_sensor.simulated_ev_session"
WRITER = {
    "target_sensor": VEHICLE_TARGET, "session_sensor": SESSION,
    **{action: f"simulated_ev_{action}" for action in ("set_target", "set_current", "start", "stop")},
}
PRICE_SOURCE = "sensor.simulated_prices"
AMPS = {"unit_of_measurement": "A"}


def report_home_connection(hass, battery):
    hass.states.async_set(BATTERY, battery)
    hass.states.async_set(LOCATION, "home")
    hass.states.async_set(PLUG, "on")


def report_writer_sample(hass, *, charging):
    for entity, state, attrs in (
        (BATTERY, "44", {}), (LOCATION, "home", {}), (PLUG, "on", {}),
        (VEHICLE_TARGET, "80", {}), (SESSION, "on" if charging else "off", {}),
        (CURRENT, "16", {**AMPS, "phase_draw_a": [None, 12 if charging else 0, None]}),
        *((sensor, str(amps), AMPS) for sensor, amps in zip(
            HOUSE_PHASES, (12, 31 if charging else 10, 12), strict=True
        )),
    ):
        hass.states.async_set(entity, state, attrs)


async def install_writer_smoke(hass, *, active=True, charging=False, fail_stop=False):
    report_writer_sample(hass, charging=charging)
    return await setup_writer_smoke(hass, active=active, fail_stop=fail_stop)


async def setup_writer_smoke(hass, *, active=True, fail_stop=False, solar=False, options=None):
    calls = []
    for action in ("set_target", "set_current", "start", "stop"):
        async def service(call, action=action):
            calls.append((action, dict(call.data)))
            if action == "stop" and fail_stop:
                raise HomeAssistantError("simulated stop failure")

        hass.services.async_register("script", WRITER[action], service)
    entry = MockConfigEntry(domain=DOMAIN, data={
        "battery": BATTERY, "at_home": LOCATION, "plugged_in": PLUG, "price_sensor": PRICE_SOURCE,
        **{f"house_current_l{i}": sensor for i, sensor in enumerate(HOUSE_PHASES, 1)},
        "charger_current": CURRENT, "equipment_cap_a": 24, "vehicle_cap_a": 20,
        "max_phase_voltage_v": 253,
        **({"grid_power": GRID, "charger_power": CHARGER, "minimum_surplus_w": 1400,
            "wall_kwh_per_percent": 0.6} if solar else {}),
    }, options={**(options or {}), **({"writer": WRITER} if active else {})})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return calls


def report_recovery_sample(hass, applied, *, l2=None):
    for entity, state, attrs in (
        (BATTERY, "44", {}), (LOCATION, "home", {}), (PLUG, "on", {}),
        (VEHICLE_TARGET, "45", {}), (SESSION, "on", {}),
        (CURRENT, str(applied), {**AMPS, "phase_draw_a": [None, applied, None]}),
        *((entity, str(amps), AMPS) for entity, amps in zip(
            HOUSE_PHASES, (12, 18 + applied if l2 is None else l2, 12), strict=True,
        )),
    ):
        hass.states.async_set(entity, state, attrs)


async def start_recovery_smoke(hass, freezer):
    start = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
    freezer.move_to(start)
    calls = await install_writer_smoke(hass)
    hass.states.async_set(VEHICLE_TARGET, "45")
    await hass.async_block_till_done()
    hass.states.async_set(CURRENT, "6", {**AMPS, "phase_draw_a": [None, 0, None]})
    await hass.async_block_till_done()
    hass.states.async_set(SESSION, "on")
    await hass.async_block_till_done()
    assert calls == [("set_target", {"target_percent": 45}), ("set_current", {"current_a": 6}),
                     ("start", {})]
    calls.clear()
    for elapsed in (0, 40, 80, 110):
        freezer.move_to(start + timedelta(seconds=elapsed))
        report_recovery_sample(hass, 6)
        await hass.async_block_till_done()
    assert calls == []
    return start, calls


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("replan_on_report", [False, True], ids=["timer", "telemetry-burst"])
async def test_writer_holds_confirmed_recovery_and_delays_next_step(hass, freezer, replan_on_report):
    start, calls = await start_recovery_smoke(hass, freezer)
    now = start + timedelta(seconds=120)
    freezer.move_to(now)
    if replan_on_report:
        report_recovery_sample(hass, 6)
    else:
        async_fire_time_changed(hass, now)
    await hass.async_block_till_done()
    assert calls == [("set_current", {"current_a": 7})], hass.states.get(DECISION)

    for elapsed in (125, 165, 205, 244):
        freezer.move_to(start + timedelta(seconds=elapsed))
        report_recovery_sample(hass, 7)
        await hass.async_block_till_done()
        assert calls == [("set_current", {"current_a": 7})], hass.states.get(DECISION)
        assert hass.states.get(DECISION).attributes["requested_current_a"] == 7
        assert hass.states.get(DECISION).attributes["last_applied_limit_a"] == 7

    freezer.move_to(start + timedelta(seconds=245))
    report_recovery_sample(hass, 7)
    await hass.async_block_till_done()
    assert calls == [("set_current", {"current_a": 7}), ("set_current", {"current_a": 8})]


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_writer_does_not_repeat_or_compound_unconfirmed_recovery(hass, freezer):
    start, calls = await start_recovery_smoke(hass, freezer)
    for elapsed in (120, 160, 200, 240, 280):
        freezer.move_to(start + timedelta(seconds=elapsed))
        report_recovery_sample(hass, 6)
        await hass.async_block_till_done()
        assert calls == [("set_current", {"current_a": 7})]

    freezer.move_to(start + timedelta(seconds=285))
    report_recovery_sample(hass, 7, l2=26)
    await hass.async_block_till_done()
    assert calls == [("set_current", {"current_a": 7})]
    attrs = hass.states.get(DECISION).attributes
    assert attrs["requested_current_a"] == 7
    assert attrs["current_binding_constraint"] == "recovery_headroom"


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_writer_stops_when_pending_increase_would_overload_l2(hass, freezer):
    start, calls = await start_recovery_smoke(hass, freezer)
    freezer.move_to(start + timedelta(seconds=120))
    report_recovery_sample(hass, 6)
    await hass.async_block_till_done()
    assert calls == [("set_current", {"current_a": 7})]

    freezer.move_to(start + timedelta(seconds=125))
    hass.states.async_set(HOUSE_PHASES[1], "28", AMPS)
    await hass.async_block_till_done()
    decision = hass.states.get(DECISION)
    assert decision.attributes["applied_current_a"] == 6
    assert decision.attributes["requested_current_a"] == 6
    assert calls == [("set_current", {"current_a": 7}), ("stop", {})]
    assert decision.state == "pause"

    hass.states.async_set(PLUG, "off")
    hass.states.async_set(CURRENT, "6", {**AMPS, "phase_draw_a": [None, 0, None]})
    hass.states.async_set(SESSION, "off")
    hass.states.async_set(HOUSE_PHASES[1], "18", AMPS)
    hass.states.async_set(PLUG, "on")
    await hass.async_block_till_done()
    assert hass.states.get(DECISION).attributes["last_confirmed_action"] == "stop"
    assert calls == [("set_current", {"current_a": 7}), ("stop", {})]

    # The delayed 7 A can still land while stopped. Restore 6 A before restarting.
    hass.states.async_set(CURRENT, "7", {**AMPS, "phase_draw_a": [None, 0, None]})
    await hass.async_block_till_done()
    assert calls[-1] == ("set_current", {"current_a": 6})
    assert len(calls) == 3
    hass.states.async_set(CURRENT, "6", {**AMPS, "phase_draw_a": [None, 0, None]})
    await hass.async_block_till_done()
    assert calls[-1] == ("start", {})
    assert len(calls) == 4


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("applied", [6, 6.5], ids=["unchanged", "partial-readback"])
async def test_writer_checks_pending_increase_against_solar_cap(hass, freezer, applied):
    start = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)

    def report_solar_sample(elapsed):
        freezer.move_to(start + timedelta(seconds=elapsed))
        report_recovery_sample(hass, 6)
        hass.states.async_set(BATTERY, "60")
        hass.states.async_set(VEHICLE_TARGET, "80")
        hass.states.async_set(CHARGER, "1518", {"unit_of_measurement": "W"})
        hass.states.async_set(GRID, "-500", {"unit_of_measurement": "W"})

    report_solar_sample(0)
    calls = await setup_writer_smoke(hass, solar=True)
    for elapsed in (40, 80, 120):
        report_solar_sample(elapsed)
        await hass.async_block_till_done()
    assert calls == [("set_current", {"current_a": 7})]

    freezer.move_to(start + timedelta(seconds=125))
    hass.states.async_set(CURRENT, str(applied), {**AMPS, "phase_draw_a": [None, 6, None]})
    await hass.async_block_till_done()
    assert calls == [("set_current", {"current_a": 7})]
    assert hass.states.get(DECISION).attributes["last_confirmed_action"] is None

    # No import yet, but the live surplus now supports only 6 A on the active phase.
    hass.states.async_set(GRID, "0", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    decision = hass.states.get(DECISION)
    assert decision.attributes["applied_current_a"] == applied
    assert decision.attributes["requested_current_a"] == 6
    assert decision.attributes["current_binding_constraint"] == "solar_surplus"
    assert calls == [("set_current", {"current_a": 7}), ("stop", {})]
    assert decision.state == "pause"


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_writer_keeps_stop_intent_when_pending_increase_confirms_during_service(hass, freezer):
    start, calls = await start_recovery_smoke(hass, freezer)
    dispatched, release = asyncio.Event(), asyncio.Event()

    async def hold_current_service(call):
        calls.append(("set_current", dict(call.data)))
        dispatched.set()
        await release.wait()

    hass.services.async_register("script", WRITER["set_current"], hold_current_service)
    freezer.move_to(start + timedelta(seconds=120))
    report_recovery_sample(hass, 6)
    try:
        async with asyncio.timeout(1):
            await dispatched.wait()
        freezer.move_to(start + timedelta(seconds=125))
        hass.states.async_set(HOUSE_PHASES[1], "28", AMPS)
        await asyncio.sleep(0)
        assert hass.states.get(DECISION).attributes["requested_current_a"] == 6

        freezer.move_to(start + timedelta(seconds=126))
        report_recovery_sample(hass, 7)
        await asyncio.sleep(0)
        assert hass.states.get(DECISION).attributes["applied_current_a"] == 7
    finally:
        release.set()
    await hass.async_block_till_done()
    assert calls == [("set_current", {"current_a": 7}), ("stop", {})]
    assert hass.states.get(DECISION).state == "pause"


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(("applied", "safety_command"), [
    (7, ("set_current", {"current_a": 6})),
    (6, ("stop", {})),
], ids=["confirmed-reduce", "unconfirmed-stop"])
async def test_writer_protects_overloaded_phase_during_recovery(hass, freezer, applied, safety_command):
    start, calls = await start_recovery_smoke(hass, freezer)
    freezer.move_to(start + timedelta(seconds=120))
    report_recovery_sample(hass, 6)
    await hass.async_block_till_done()
    assert calls == [("set_current", {"current_a": 7})]

    freezer.move_to(start + timedelta(seconds=125))
    report_recovery_sample(hass, applied, l2=29)
    await hass.async_block_till_done()
    assert calls == [("set_current", {"current_a": 7}), safety_command]
    attrs = hass.states.get(DECISION).attributes
    assert attrs["current_binding_constraint"] == "house_phase_l2"


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("display_enabled", [True, False], ids=["prices-enabled", "prices-disabled"])
async def test_writer_starts_only_after_target_and_initial_limit_are_confirmed(hass, display_enabled):
    if not display_enabled:
        entry = er.async_get(hass).async_get_or_create(
            "sensor", DOMAIN, "ev_charge_planner_grid_prices", disabled_by=er.RegistryEntryDisabler.USER,
        )
    calls = await install_writer_smoke(hass)
    if not display_enabled:
        assert hass.states.get(entry.entity_id) is None
    assert calls == [("set_target", {"target_percent": 45})], hass.states.get(DECISION)

    hass.states.async_set(VEHICLE_TARGET, "45")
    await hass.async_block_till_done()
    assert calls[-1] == ("set_current", {"current_a": 6})
    assert len(calls) == 2

    hass.states.async_set(CURRENT, "6", {**AMPS, "phase_draw_a": [None, 0, None]})
    await hass.async_block_till_done()
    assert calls == [("set_target", {"target_percent": 45}),
                     ("set_current", {"current_a": 6}), ("start", {})]
    hass.states.async_set(SESSION, "off")
    await hass.async_block_till_done()
    assert len(calls) == 3  # An idle report is not a reason to repeat an unconfirmed start.
    hass.states.async_set(SESSION, "on")
    await hass.async_block_till_done()
    decision = hass.states.get(DECISION)
    assert decision.attributes["mode"] == "active"
    assert decision.attributes["hypothetical"] is False
    assert decision.attributes["last_applied_limit_a"] == 6
    assert decision.attributes["last_confirmed_action"] == "start"
    assert datetime.fromisoformat(decision.attributes["heartbeat"]).tzinfo is not None
    assert len(calls) == 3


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_writer_cannot_start_without_the_stop_service(hass):
    calls = await install_writer_smoke(hass)
    hass.states.async_set(VEHICLE_TARGET, "45")
    await hass.async_block_till_done()
    assert calls[-1] == ("set_current", {"current_a": 6})
    hass.services.async_remove("script", WRITER["stop"])
    hass.states.async_set(CURRENT, "6", {**AMPS, "phase_draw_a": [None, 0, None]})
    await hass.async_block_till_done()
    assert [action for action, _ in calls] == ["set_target", "set_current"]


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_writer_does_not_confirm_stop_from_idle_with_stale_draw(hass, freezer):
    start = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
    freezer.move_to(start)
    calls = await install_writer_smoke(hass)
    hass.states.async_set(VEHICLE_TARGET, "45")
    await hass.async_block_till_done()
    hass.states.async_set(CURRENT, "6", {**AMPS, "phase_draw_a": [None, 0, None]})
    await hass.async_block_till_done()
    assert calls[-1] == ("start", {})

    now = start + timedelta(seconds=61)
    freezer.move_to(now)
    async_fire_time_changed(hass, now)
    await hass.async_block_till_done()
    assert calls[-1] == ("stop", {})
    hass.states.async_set(SESSION, "off")
    await hass.async_block_till_done()
    assert hass.states.get(DECISION).state == "pause"
    assert hass.states.get(DECISION).attributes["last_confirmed_action"] == "set_current"

    hass.states.async_set(CURRENT, "6", {**AMPS, "phase_draw_a": [None, 0, None]})
    await hass.async_block_till_done()
    assert hass.states.get(DECISION).attributes["last_confirmed_action"] == "stop"
    assert [action for action, _ in calls] == ["set_target", "set_current", "start", "stop"]


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(("state", "attrs"), [
    (STATE_UNAVAILABLE, {**AMPS, "phase_draw_a": [None, 0, None]}),
    ("unknown", {**AMPS, "phase_draw_a": [None, 0, None]}),
    ("nan", {**AMPS, "phase_draw_a": [None, 0, None]}),
    ("6", {"unit_of_measurement": "W", "phase_draw_a": [None, 0, None]}),
    ("6", {**AMPS, "phase_draw_a": [None, False, 0]}),
    ("6", {**AMPS, "phase_draw_a": [None, None, None]}),
], ids=["unavailable", "unknown", "nonfinite-limit", "wrong-unit", "boolean-draw", "no-phases"])
async def test_writer_retries_stop_when_fresh_current_cannot_verify_zero_draw(hass, freezer, state, attrs):
    start = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
    freezer.move_to(start)
    calls = await install_writer_smoke(hass)
    hass.states.async_set(VEHICLE_TARGET, "45")
    await hass.async_block_till_done()
    hass.states.async_set(CURRENT, "6", {**AMPS, "phase_draw_a": [None, 0, None]})
    await hass.async_block_till_done()
    assert calls[-1] == ("start", {})
    calls.clear()

    hass.states.async_set(CURRENT, state, attrs)
    await hass.async_block_till_done()
    assert calls == [("stop", {})]
    hass.states.async_set(SESSION, "off")
    await hass.async_block_till_done()
    assert hass.states.get(DECISION).state == "pause"
    assert hass.states.get(DECISION).attributes["last_confirmed_action"] == "set_current"

    for elapsed, stop_count in ((15, 1), (30, 2)):
        now = start + timedelta(seconds=elapsed)
        freezer.move_to(now)
        async_fire_time_changed(hass, now)
        await hass.async_block_till_done()
        assert calls == [("stop", {})] * stop_count
        attrs_at_retry = hass.states.get(DECISION).attributes
        assert attrs_at_retry["last_confirmed_action"] == "set_current"
        assert attrs_at_retry["command_error"] == ("stop: readback timed out" if elapsed == 30 else None)
    assert "stop: readback timed out" in await render_dashboard_card(hass, "Current and safety")

    # Restoring only current is not enough: the latest stop still needs idle readback.
    hass.states.async_set(CURRENT, "6", {**AMPS, "phase_draw_a": [None, 0, None]})
    await hass.async_block_till_done()
    assert calls == [("stop", {}), ("stop", {})]
    hass.states.async_set(SESSION, "off")
    await hass.async_block_till_done()
    assert hass.states.get(DECISION).attributes["last_confirmed_action"] == "stop"
    assert hass.states.get(DECISION).attributes["command_error"] is None
    assert calls == [("stop", {}), ("stop", {}), ("start", {})]


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(("entity", "value", "attrs"), [
    (PLUG, "unknown", {}), (HOUSE_PHASES[1], "23", AMPS),
    (BATTERY, STATE_UNAVAILABLE, {}), (VEHICLE_TARGET, "nan", {}),
    (HOUSE_PHASES[1], STATE_UNAVAILABLE, AMPS),
], ids=["connection-unknown", "initial-limit-unsafe", "battery-unavailable",
        "invalid-target", "house-phase-unavailable"])
async def test_writer_cancels_an_unconfirmed_start_when_eligibility_is_lost(hass, entity, value, attrs):
    calls = await install_writer_smoke(hass)
    hass.states.async_set(VEHICLE_TARGET, "45")
    await hass.async_block_till_done()
    hass.states.async_set(CURRENT, "6", {**AMPS, "phase_draw_a": [None, 0, None]})
    await hass.async_block_till_done()
    assert calls[-1] == ("start", {})
    assert hass.states.get(DECISION).attributes["last_confirmed_action"] == "set_current"

    hass.states.async_set(entity, value, attrs)
    await hass.async_block_till_done()
    assert calls[-1] == ("stop", {})
    assert hass.states.get(DECISION).attributes["last_confirmed_action"] == "set_current"
    hass.states.async_set(SESSION, "off")  # A new readback, not the pre-start idle sample.
    await hass.async_block_till_done()
    assert hass.states.get(DECISION).attributes["last_confirmed_action"] == "stop"
    hass.states.async_set(LOCATION, "unknown")
    hass.states.async_set(PLUG, "on")
    await hass.async_block_till_done()
    assert [action for action, _ in calls] == ["set_target", "set_current", "start", "stop"]


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_writer_stops_unconfirmed_start_on_unplug_and_waits_for_stop_readback(hass, freezer):
    start = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
    freezer.move_to(start)
    calls = await install_writer_smoke(hass)
    hass.states.async_set(VEHICLE_TARGET, "45")
    await hass.async_block_till_done()
    hass.states.async_set(CURRENT, "6", {**AMPS, "phase_draw_a": [None, 0, None]})
    await hass.async_block_till_done()
    assert calls[-1] == ("start", {})
    calls.clear()

    hass.states.async_set(PLUG, "off")
    await hass.async_block_till_done()
    assert calls == [("stop", {})]
    hass.states.async_set(PLUG, "on")
    await hass.async_block_till_done()
    assert calls == [("stop", {})]  # The pre-start idle sample cannot confirm the stop.
    assert hass.states.get(DECISION).attributes["last_confirmed_action"] == "set_current"

    for elapsed, stop_count in ((15, 1), (30, 2)):
        now = start + timedelta(seconds=elapsed)
        freezer.move_to(now)
        async_fire_time_changed(hass, now)
        await hass.async_block_till_done()
        assert calls == [("stop", {})] * stop_count

    hass.states.async_set(CURRENT, "6", {**AMPS, "phase_draw_a": [None, 6, None]})
    hass.states.async_set(SESSION, "off")
    await hass.async_block_till_done()
    assert hass.states.get(DECISION).attributes["last_confirmed_action"] == "set_current"
    assert calls == [("stop", {}), ("stop", {})]  # An idle report contradicting draw is not enough.

    hass.states.async_set(SESSION, STATE_UNAVAILABLE)
    hass.states.async_set(CURRENT, "6", {**AMPS, "phase_draw_a": [None, 0, None]})
    await hass.async_block_till_done()
    assert hass.states.get(DECISION).attributes["last_confirmed_action"] == "set_current"
    assert calls == [("stop", {}), ("stop", {})]

    hass.states.async_set(SESSION, "off")
    await hass.async_block_till_done()
    assert hass.states.get(DECISION).attributes["last_confirmed_action"] == "stop"
    assert calls == [("stop", {}), ("stop", {}), ("start", {})]


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_writer_stops_if_unplug_and_replug_happen_during_start_service(hass):
    calls = await install_writer_smoke(hass)
    started, release_start = asyncio.Event(), asyncio.Event()

    async def hold_start_service(call):
        calls.append(("start", dict(call.data)))
        started.set()
        await release_start.wait()

    hass.services.async_register("script", WRITER["start"], hold_start_service)
    hass.states.async_set(VEHICLE_TARGET, "45")
    await hass.async_block_till_done()
    hass.states.async_set(CURRENT, "6", {**AMPS, "phase_draw_a": [None, 0, None]})
    try:
        async with asyncio.timeout(1):
            await started.wait()
        for plug_state in ("off", "on"):
            hass.states.async_set(PLUG, plug_state)
            await asyncio.sleep(0)  # Deliver the HA state event without draining the held service.
            assert hass.states.get(DECISION).attributes["plugged_in"] is (plug_state == "on")
    finally:
        release_start.set()
    await hass.async_block_till_done()
    assert [action for action, _ in calls] == ["set_target", "set_current", "start", "stop"]


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_writer_stops_if_an_unconfirmed_limit_no_longer_protects_headroom(hass):
    calls = await install_writer_smoke(hass, charging=True, fail_stop=True)
    assert calls == [("set_current", {"current_a": 9})]

    hass.states.async_set(HOUSE_PHASES[1], "33", AMPS)
    await hass.async_block_till_done()
    assert calls == [("set_current", {"current_a": 9}), ("stop", {})]
    attrs = hass.states.get(DECISION).attributes
    assert attrs["last_applied_limit_a"] == 16
    assert attrs["last_confirmed_action"] is None
    assert attrs["command_error"] == "stop: simulated stop failure"
    assert attrs["charge_kind"] is None


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(("observed_limit", "elapsed"), [(16, 45), (12, 30)])
async def test_writer_stops_on_reduction_readback_timeout_with_fresh_overload(
    hass, freezer, observed_limit, elapsed,
):
    start = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
    freezer.move_to(start)
    calls = await install_writer_smoke(hass, charging=True)
    assert calls == [("set_current", {"current_a": 9})]

    now = start + timedelta(seconds=15)
    freezer.move_to(now)
    hass.states.async_set(HOUSE_PHASES[1], "31", AMPS)
    hass.states.async_set(CURRENT, str(observed_limit), {**AMPS, "phase_draw_a": [None, 12, None]})
    await hass.async_block_till_done()
    assert calls == [("set_current", {"current_a": 9})]

    now = start + timedelta(seconds=elapsed)
    freezer.move_to(now)
    async_fire_time_changed(hass, now)
    await hass.async_block_till_done()
    assert calls == [("set_current", {"current_a": 9}), ("stop", {})]
    decision = hass.states.get(DECISION)
    assert decision.state == "pause"
    assert decision.attributes["last_applied_limit_a"] == observed_limit
    assert decision.attributes["last_confirmed_action"] is None
    assert decision.attributes["command_error"] == "set_current: reduction readback timed out"
    assert decision.attributes["charge_kind"] is None


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_writer_keeps_charging_after_reduction_is_confirmed_before_deadline(hass, freezer):
    start = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
    freezer.move_to(start)
    calls = await install_writer_smoke(hass, charging=True)
    assert calls == [("set_current", {"current_a": 9})]

    freezer.move_to(start + timedelta(seconds=15))
    hass.states.async_set(HOUSE_PHASES[1], "28", AMPS)
    hass.states.async_set(CURRENT, "9", {**AMPS, "phase_draw_a": [None, 9, None]})
    hass.states.async_set(VEHICLE_TARGET, "45")
    await hass.async_block_till_done()

    now = start + timedelta(seconds=45)
    freezer.move_to(now)
    async_fire_time_changed(hass, now)
    await hass.async_block_till_done()
    assert calls == [("set_current", {"current_a": 9})]
    decision = hass.states.get(DECISION)
    assert decision.state == "charge_now"
    assert decision.attributes["last_confirmed_action"] == "set_current"
    assert decision.attributes["command_error"] is None


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_writer_stops_when_running_telemetry_expires_and_keeps_last_applied_limit(hass, freezer):
    start = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
    freezer.move_to(start)
    calls = await install_writer_smoke(hass, charging=True)
    hass.states.async_set(HOUSE_PHASES[1], "28", AMPS)
    hass.states.async_set(CURRENT, "9", {**AMPS, "phase_draw_a": [None, 9, None]})
    hass.states.async_set(VEHICLE_TARGET, "45")
    await hass.async_block_till_done()
    assert calls == [("set_current", {"current_a": 9})]
    assert hass.states.get(DECISION).attributes["last_confirmed_action"] == "set_current"

    now = start + timedelta(seconds=61)
    freezer.move_to(now)
    async_fire_time_changed(hass, now)
    await hass.async_block_till_done()
    assert calls[-1] == ("stop", {})
    attrs = hass.states.get(DECISION).attributes
    assert attrs["applied_current_a"] is None
    assert attrs["last_applied_limit_a"] == 9
    assert datetime.fromisoformat(attrs["heartbeat"]) == now


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("charging", [True, False], ids=["last-known-running", "last-known-idle"])
async def test_writer_startup_with_stale_telemetry_only_stops_a_last_known_session(
    hass, freezer, charging,
):
    start = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
    freezer.move_to(start)
    report_writer_sample(hass, charging=charging)
    now = start + timedelta(seconds=61)
    freezer.move_to(now)

    calls = await setup_writer_smoke(hass)
    assert calls == ([("stop", {})] if charging else [])
    decision = hass.states.get(DECISION)
    assert decision.attributes["mode"] == "active"
    assert decision.attributes["applied_current_a"] is None
    assert decision.attributes["last_confirmed_action"] is None

    if charging:
        assert decision.state == "pause"
        hass.states.async_set(CURRENT, "6", {**AMPS, "phase_draw_a": [None, 0, None]})
        hass.states.async_set(SESSION, "off")
        await hass.async_block_till_done()
        assert hass.states.get(DECISION).attributes["last_confirmed_action"] == "stop"
        assert calls == [("stop", {})]  # Other stale inputs still prevent a start.


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_writer_honors_manual_pause_even_below_the_reserve(hass):
    calls = await install_writer_smoke(hass)
    hass.states.async_set(VEHICLE_TARGET, "45")
    await hass.async_block_till_done()
    hass.states.async_set(CURRENT, "6", {**AMPS, "phase_draw_a": [None, 0, None]})
    await hass.async_block_till_done()
    hass.states.async_set(SESSION, "on")
    await hass.async_block_till_done()
    await hass.services.async_call("select", "select_option", {
        "entity_id": MANUAL_OVERRIDE, "option": "Pause",
    }, blocking=True)
    await hass.async_block_till_done()
    assert [action for action, _ in calls] == ["set_target", "set_current", "start", "stop"]
    hass.states.async_set(SESSION, "off")
    await hass.async_block_till_done()
    assert hass.states.get(DECISION).attributes["last_confirmed_action"] == "stop"
    assert calls[-1] == ("stop", {})


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("active", [False, True])
async def test_unplugged_grid_preview_cannot_request_current_or_actuate(hass, freezer, active):
    start = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
    freezer.move_to(start)
    report_writer_sample(hass, charging=False)
    hass.states.async_set(BATTERY, "78")
    hass.states.async_set(PLUG, "off")
    hass.states.async_set(PRICE_SOURCE, "1", {"today": [
        {"start": (start + timedelta(minutes=15 * i)).isoformat(),
         "end": (start + timedelta(minutes=15 * (i + 1))).isoformat(), "price": price}
        for i, price in enumerate((-1, 2, 0.1))
    ]})
    calls = await setup_writer_smoke(hass, active=active, options={
        "price_ceiling_dkk_per_kwh": 0.5, "wall_kwh_per_percent": 1,
    })
    decision = hass.states.get(DECISION)
    preview = decision.attributes["unplugged_preview"]
    assert preview["target_percent"] == 80
    assert [window["start"] for window in preview["windows"]] == [
        "2026-12-03T10:00:00+00:00", "2026-12-03T10:30:00+00:00",
    ]
    assert decision.state == ("wait" if active else "would_wait")
    assert decision.attributes["reason"] == "The car is unplugged."
    assert decision.attributes["requested_current_a"] == 0
    assert decision.attributes["can_send_commands"] is active
    assert decision.attributes.get("next_start") is None
    assert not calls

    hass.states.async_set(PLUG, "on")
    await hass.async_block_till_done()
    decision = hass.states.get(DECISION)
    assert "unplugged_preview" not in decision.attributes
    assert decision.state == ("charge_now" if active else "would_charge_now")
    assert [action for action, _ in calls] == (["set_current"] if active else [])


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_default_shadow_never_calls_available_simulated_actuators(hass):
    calls = await install_writer_smoke(hass, active=False, charging=True)
    decision = hass.states.get(DECISION)
    assert decision.state == "would_charge_now"
    assert decision.attributes["requested_current_a"] == 9
    assert decision.attributes["mode"] == "shadow"
    assert decision.attributes["can_send_commands"] is False
    assert "heartbeat" not in decision.attributes
    hass.states.async_set(HOUSE_PHASES[1], "36", AMPS)
    await hass.async_block_till_done()
    decision = hass.states.get(DECISION)
    assert decision.state == "would_pause"
    assert decision.attributes["can_send_commands"] is False
    assert "Charger commands: disabled" in await render_dashboard_card(hass, "Decision now")
    assert calls == []


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("session, draw, l2, may_continue", [
    ("on", 12, 23, True), ("off", 0, 10, False), ("on", 0, 10, False), ("on", 12, 31, False),
], ids=["running", "not-started", "engaged-without-draw", "unconfirmed-reduction"])
async def test_active_decision_only_offers_watchdog_continuation_for_running_full_by(
    hass, freezer, session, draw, l2, may_continue,
):
    start = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
    freezer.move_to(start)
    report_writer_sample(hass, charging=session == "on")
    hass.states.async_set(VEHICLE_TARGET, "100")
    hass.states.async_set(CURRENT, "16", {**AMPS, "phase_draw_a": [None, draw, None]})
    hass.states.async_set(HOUSE_PHASES[1], str(l2), AMPS)
    hass.states.async_set("input_datetime.ev_charge_planner_full_by", "2026-12-03 11:00:00", {
        "has_date": True, "has_time": True, "timestamp": (start + timedelta(hours=1)).timestamp(),
    })
    calls = await setup_writer_smoke(hass, options={
        "departure_wall_kwh_per_percent": 0.5,
        "departure_conservative_kw": 5,
        "departure_finish_allowance_minutes": 30,
    })
    attrs = hass.states.get(DECISION).attributes
    assert attrs["charge_kind"] == "required_departure"
    assert attrs["watchdog_required_running"] is may_continue
    if may_continue:
        assert attrs["last_applied_limit_a"] == 16
        assert calls == []


async def test_dashboard_shows_armed_watchdog_without_a_controller(hass):
    hass.states.async_set("automation.ev_charge_planner_stop_only_watchdog", "on")
    assert "Watchdog: disabled" in await render_dashboard_card(hass, "Current and safety")
    hass.states.async_set("input_boolean.ev_charge_planner_watchdog_armed", "on")
    card = await render_dashboard_card(hass, "Current and safety")
    assert "EV telemetry unavailable" in card
    assert "Watchdog: armed" in card
    assert "Heartbeat: Unavailable" in card


async def render_dashboard_card(hass, title):
    dashboard = await hass.async_add_executor_job(load_yaml, str(DASHBOARD))
    card, = (card for view in dashboard["views"] for section in view["sections"]
             for card in section["cards"] if card.get("title") == title)
    return Template(card["content"], hass).async_render(parse_result=False)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_active_command_availability_matches_sensor_dashboard_and_service_calls(hass):
    calls = await install_writer_smoke(hass)
    assert calls == [("set_target", {"target_percent": 45})]

    async def assert_availability(enabled):
        attrs = hass.states.get(DECISION).attributes
        card = await render_dashboard_card(hass, "Decision now")
        assert attrs["mode"] == "active"
        assert attrs["hypothetical"] is False
        assert "**ACTIVE**" in card
        expected = "enabled" if enabled else "disabled"
        assert (attrs["can_send_commands"], f"Charger commands: {expected}" in card) == (enabled, True)

    await assert_availability(True)
    hass.services.async_remove("script", WRITER["stop"])
    hass.states.async_set(VEHICLE_TARGET, "45")
    await hass.async_block_till_done()
    await assert_availability(False)
    assert hass.states.get(DECISION).attributes["command_error"] == "Writer services unavailable"
    assert calls == [("set_target", {"target_percent": 45})]

    async def stop(call):
        calls.append(("stop", dict(call.data)))

    hass.services.async_register("script", WRITER["stop"], stop)
    hass.states.async_set(VEHICLE_TARGET, "45")
    await hass.async_block_till_done()
    await assert_availability(True)
    assert hass.states.get(DECISION).attributes["command_error"] is None
    assert calls == [("set_target", {"target_percent": 45}), ("set_current", {"current_a": 6})]


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("active", [False, True], ids=["shadow", "bound-writer"])
async def test_editing_or_clearing_routine_price_preserves_command_mode(hass, active):
    calls = await install_writer_smoke(hass, active=active)
    entry, = hass.config_entries.async_entries(DOMAIN)
    for edits in ({"price_ceiling_dkk_per_kwh": 1.25}, {}):
        form = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(form["flow_id"], {
            **{key: entry.options[key] for key in (
                "house_current_l1", "house_current_l2", "house_current_l3", "charger_current",
                "equipment_cap_a", "vehicle_cap_a", "max_phase_voltage_v",
            )},
            "price_sensor": PRICE_SOURCE, **edits,
        })
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        assert entry.options.get("price_ceiling_dkk_per_kwh") == edits.get("price_ceiling_dkk_per_kwh")
        assert hass.states.get(DECISION).attributes["can_send_commands"] is active

    calls.clear()
    hass.states.async_set(VEHICLE_TARGET, "45")
    await hass.async_block_till_done()
    assert calls == ([("set_current", {"current_a": 6})] if active else [])


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("active", [False, True], ids=["shadow", "bound-writer"])
async def test_current_inputs_can_only_be_cleared_in_shadow(hass, active):
    await install_writer_smoke(hass, active=active)
    entry, = hass.config_entries.async_entries(DOMAIN)

    form = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(form["flow_id"], {"price_sensor": PRICE_SOURCE})
    if active:
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"base": "writer_requires_current_configuration"}
        assert entry.options["charger_current"] == CURRENT
    else:
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        assert "charger_current" not in entry.options
    assert hass.states.get(DECISION).attributes["mode"] == ("active" if active else "shadow")


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_configure_cannot_reactivate_a_dormant_writer(hass):
    calls = await install_writer_smoke(hass)
    entry, = hass.config_entries.async_entries(DOMAIN)
    current_inputs = {key: value for key, value in entry.options.items() if key != "writer"}
    # Model an entry saved by the old Configure flow with all current inputs removed.
    hass.config_entries.async_update_entry(entry, options={"writer": WRITER})
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    calls.clear()
    assert hass.states.get(DECISION).attributes["mode"] == "shadow"

    form = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(form["flow_id"], {
        "price_sensor": PRICE_SOURCE, **current_inputs,
    })
    assert result["errors"] == {"base": "writer_requires_current_configuration"}
    await hass.async_block_till_done()
    assert hass.states.get(DECISION).attributes["mode"] == "shadow"
    assert calls == []


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("options", [{}, {"writer": {**WRITER, "stop": WRITER["start"]}}],
                         ids=["binding-removed", "invalid-binding"])
async def test_reloading_without_a_valid_writer_returns_to_read_only_shadow(hass, options):
    calls = await install_writer_smoke(hass)
    assert calls == [("set_target", {"target_percent": 45})]
    assert hass.states.get(DECISION).attributes["mode"] == "active"

    entry, = hass.config_entries.async_entries(DOMAIN)
    hass.config_entries.async_update_entry(entry, options={**{k: v for k, v in entry.options.items() if k != "writer"}, **options})
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    hass.states.async_set(VEHICLE_TARGET, "45")
    hass.states.async_set(CURRENT, "6", {**AMPS, "phase_draw_a": [None, 0, None]})
    await hass.async_block_till_done()

    decision = hass.states.get(DECISION)
    assert decision.state == "would_charge_now"
    assert decision.attributes["mode"] == "shadow"
    assert decision.attributes["hypothetical"] is True
    assert decision.attributes["can_send_commands"] is False
    assert "heartbeat" not in decision.attributes
    card = await render_dashboard_card(hass, "Decision now")
    assert "SHADOW — hypothetical recommendations" in card
    assert "Charger commands: disabled" in card
    assert calls == [("set_target", {"target_percent": 45})]


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("stale", [BATTERY, LOCATION, PLUG])
async def test_reserve_only_shadow_waits_until_all_eligibility_reports_are_fresh(hass, freezer, stale):
    start = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
    freezer.move_to(start)
    readings = {BATTERY: "44", LOCATION: "home", PLUG: "on"}
    for entity, state in readings.items():
        hass.states.async_set(entity, state)
    form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    await hass.config_entries.flow.async_configure(form["flow_id"], {
        "battery": BATTERY, "at_home": LOCATION, "plugged_in": PLUG, "price_sensor": PRICE_SOURCE,
    })
    await hass.async_block_till_done()
    assert hass.states.get(DECISION).state == "would_charge_now"

    freezer.move_to(start + timedelta(seconds=45))
    for entity, state in readings.items():
        if entity != stale:
            hass.states.async_set(entity, state)
    await hass.async_block_till_done()
    now = start + timedelta(seconds=61)
    freezer.move_to(now)
    async_fire_time_changed(hass, now)
    await hass.async_block_till_done()
    assert hass.states.get(DECISION).state == "would_wait"
    assert stale in await render_dashboard_card(hass, "Current and safety")

    hass.states.async_set(stale, readings[stale])  # Same value, new report.
    await hass.async_block_till_done()
    assert hass.states.get(DECISION).state == "would_charge_now"


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_dashboard_explains_a_shadow_wait_without_actuating(hass):
    hass.states.async_set(BATTERY, "65")
    hass.states.async_set(LOCATION, "home")
    hass.states.async_set(PLUG, "on")
    with patch.object(ServiceRegistry, "async_call", autospec=True) as call:
        form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        installed = await hass.config_entries.flow.async_configure(form["flow_id"], {
            "battery": BATTERY, "at_home": LOCATION, "plugged_in": PLUG, "price_sensor": PRICE_SOURCE,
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
        "battery": BATTERY, "at_home": LOCATION, "plugged_in": PLUG, "price_sensor": PRICE_SOURCE,
    })
    assert installed["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    options = await hass.config_entries.options.async_init(installed["result"].entry_id)
    assert (await hass.config_entries.options.async_configure(options["flow_id"], {
        "price_sensor": PRICE_SOURCE,
        "charger_power": CHARGER,
    }))["type"] is FlowResultType.CREATE_ENTRY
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
            form["flow_id"], {"battery": BATTERY, "at_home": LOCATION, "plugged_in": PLUG, "price_sensor": PRICE_SOURCE}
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
            (BATTERY, "unavailable", "44", "The car's battery level is unverified."),
            (LOCATION, "not_home", "home", "The car is away from home."),
            (LOCATION, "unknown", "home", "The car's location is unverified."),
            (PLUG, "off", "on", "The car is unplugged."),
            (PLUG, "unavailable", "on", "The car's plug connection is unverified."),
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
                "plugged_in": PLUG, "price_sensor": PRICE_SOURCE,
            },
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        options = await hass.config_entries.options.async_init(result["result"].entry_id)
        assert (await hass.config_entries.options.async_configure(options["flow_id"], {
            "price_sensor": PRICE_SOURCE,
            "grid_power": GRID,
            "charger_power": CHARGER,
            "minimum_surplus_w": 1400,
            "solar_wall_kwh_per_percent": 0.4,
        }))["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        assert hass.states.get(DECISION).state == "would_wait"

        # The next report arrives after freshness expires but before another check.
        for seconds in (61, 120, 165, 181):
            now = start + timedelta(seconds=seconds)
            freezer.move_to(now)
            report_home_connection(hass, "65")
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
            report_home_connection(hass, "70")
            hass.states.async_set(GRID, "-1.8", {"unit_of_measurement": "kW"})
            hass.states.async_set(CHARGER, "0", {"unit_of_measurement": "W"})
            await hass.async_block_till_done()
            assert hass.states.get(DECISION).state == expected

        now = start + timedelta(seconds=364)
        freezer.move_to(now)
        report_home_connection(hass, "70")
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
        "ev_charge_planner_full_by": {"has_date": True, "has_time": True},
    }})
    form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    installed = await hass.config_entries.flow.async_configure(
        form["flow_id"], {"battery": BATTERY, "at_home": LOCATION, "plugged_in": PLUG, "price_sensor": PRICE_SOURCE}
    )
    await hass.async_block_till_done()

    user_call = hass.services.async_call
    with patch.object(ServiceRegistry, "async_call", autospec=True) as integration_call:
        options = await hass.config_entries.options.async_init(installed["result"].entry_id)
        result = await hass.config_entries.options.async_configure(options["flow_id"], {
            "price_sensor": PRICE_SOURCE,
            "departure_wall_kwh_per_percent": 0.5,
            "departure_conservative_kw": 5,
            "departure_finish_allowance_minutes": 30,
        })
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()

        deadline = start + timedelta(hours=3)
        await user_call("input_datetime", "set_datetime", {
            "entity_id": "input_datetime.ev_charge_planner_full_by", "timestamp": deadline.timestamp(),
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
            freezer.move_to(time - timedelta(seconds=1))
            report_home_connection(hass, "80")
            await hass.async_block_till_done()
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
        "ev_charge_planner_full_by": {"has_date": True, "has_time": True, "initial": "2026-12-03T11:00:00+00:00"},
    }})
    form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    installed = await hass.config_entries.flow.async_configure(form["flow_id"], {
        "battery": BATTERY, "at_home": LOCATION, "plugged_in": PLUG, "price_sensor": PRICE_SOURCE,
    })
    await hass.async_block_till_done()
    options = await hass.config_entries.options.async_init(installed["result"].entry_id)
    await hass.config_entries.options.async_configure(options["flow_id"], {
        "price_sensor": PRICE_SOURCE,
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
        report_home_connection(hass, "80")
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
        "ev_charge_planner_full_by": {"has_date": True, "has_time": True, "initial": "2026-12-03T11:00:00+00:00"},
    }})
    form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    installed = await hass.config_entries.flow.async_configure(form["flow_id"], {
        "battery": BATTERY, "at_home": LOCATION, "plugged_in": PLUG, "price_sensor": PRICE_SOURCE,
    })
    await hass.async_block_till_done()
    options = await hass.config_entries.options.async_init(installed["result"].entry_id)
    await hass.config_entries.options.async_configure(options["flow_id"], {
        "price_sensor": PRICE_SOURCE,
        "grid_power": GRID, "charger_power": CHARGER,
        "minimum_surplus_w": 1400, "solar_wall_kwh_per_percent": 0.5,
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
                "plugged_in": PLUG, "price_sensor": PRICE_SOURCE,
            },
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        options = await hass.config_entries.options.async_init(result["result"].entry_id)
        assert (await hass.config_entries.options.async_configure(options["flow_id"], {
            "price_sensor": PRICE_SOURCE,
            "grid_power": GRID,
            "charger_power": CHARGER,
            "minimum_surplus_w": 1400,
            "solar_wall_kwh_per_percent": 0.5,
            "house_current_l1": HOUSE_PHASES[0],
            "house_current_l2": HOUSE_PHASES[1],
            "house_current_l3": HOUSE_PHASES[2],
            "charger_current": CURRENT,
            "equipment_cap_a": 24,
            "vehicle_cap_a": 20,
            "max_phase_voltage_v": 253,
        }))["type"] is FlowResultType.CREATE_ENTRY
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
        report_home_connection(hass, "44")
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
        assert f"Stale inputs: {GRID}" in safety and HOUSE_PHASES[1] in safety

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
