import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

from homeassistant.core import State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import load_yaml
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed, mock_restore_cache

WATCHDOG = Path(__file__).resolve().parents[1] / "automations/ev_charge_planner_watchdog.yaml"
AUTOMATION = "automation.ev_charge_planner_stop_only_watchdog"
ARMED = "input_boolean.ev_charge_planner_watchdog_armed"
DECISION = "sensor.ev_charge_planner_charge_decision"
SESSION = "binary_sensor.simulated_watchdog_session"
LOCATION = "device_tracker.simulated_watchdog_location"
PLUG = "binary_sensor.simulated_watchdog_plug"
LIMIT = "sensor.simulated_watchdog_limit"
PHASES = [f"sensor.simulated_watchdog_l{i}" for i in (1, 2, 3)]
AMPS = {"unit_of_measurement": "A"}
START = datetime(2026, 12, 3, 10, tzinfo=UTC)


async def install_watchdog(hass, *, arm=True, stop_outcome="confirmed"):
    calls = []

    async def stop(_call):
        calls.append("stop")
        if stop_outcome == "error":
            raise HomeAssistantError("simulated stop failure")
        if stop_outcome == "confirmed":
            report_local(hass, running=False)

    hass.services.async_register("simulated_charger", "stop", stop)
    assert await async_setup_component(hass, "script", {
        "script": {"simulated_watchdog_stop": {"sequence": [{"action": "simulated_charger.stop"}]}},
    })
    watchdog = await hass.async_add_executor_job(load_yaml, str(WATCHDOG))
    watchdog["variables"]["inputs"].update(
        session=SESSION, location=LOCATION, plug=PLUG, limit=LIMIT, phases=PHASES,
        equipment_cap_a=24, vehicle_cap_a=20, stop_script="script.simulated_watchdog_stop",
    )
    assert await async_setup_component(hass, "automation", {"automation": [watchdog]})
    await hass.async_block_till_done()
    if arm:
        assert await async_setup_component(hass, "input_boolean", {
            "input_boolean": {"ev_charge_planner_watchdog_armed": {}},
        })
        assert hass.states.is_state(ARMED, "off")
        await hass.services.async_call("input_boolean", "turn_on", {"entity_id": ARMED}, blocking=True)
    return calls


def report_local(hass, *, running=True):
    hass.states.async_set(SESSION, "on" if running else "off")
    hass.states.async_set(LOCATION, "home")
    hass.states.async_set(PLUG, "on")
    hass.states.async_set(LIMIT, "16", {**AMPS, "phase_draw_a": [None, 12 if running else 0, None]})
    for phase, amps in zip(PHASES, (10, 23, 10), strict=True):
        hass.states.async_set(phase, str(amps), AMPS)


def report_decision(hass, kind, *, running=True):
    hass.states.async_set(DECISION, "charge_now", {
        "mode": "active", "heartbeat": START.isoformat(), "charge_kind": kind,
        "watchdog_required_running": running, "last_applied_limit_a": 16,
        "departure_deadline": (START + timedelta(hours=1)).isoformat(),
    })


async def tick(hass, freezer, seconds, *, report=None, deadline=False):
    now = START + timedelta(seconds=seconds)
    freezer.move_to(now)
    if report:
        report()
    async_fire_time_changed(hass, now, fire_all=deadline)
    # Let queued HA callbacks run without waiting for the automation's 30 s readback delay.
    for _ in range(20):
        await asyncio.sleep(0)


@pytest.fixture(autouse=True)
async def stop_watchdog_after_test(hass):
    yield
    if hass.states.get(AUTOMATION) is not None:
        await hass.services.async_call("automation", "turn_off", {"entity_id": AUTOMATION}, blocking=True)


@pytest.mark.parametrize("enabled", [False, True], ids=["shipped-disabled", "armed-locally"])
async def test_watchdog_only_stops_solar_after_heartbeat_loss_when_armed(hass, freezer, enabled):
    freezer.move_to(START)
    report_local(hass)
    report_decision(hass, "solar")
    calls = await install_watchdog(hass, arm=enabled)
    await tick(hass, freezer, 30, report=lambda: report_local(hass))
    assert calls == []
    await tick(hass, freezer, 45, report=lambda: report_local(hass))
    assert calls == (["stop"] if enabled else [])


@pytest.mark.parametrize("approval", [None, "off", "on"], ids=["no-helper", "disarmed", "armed"])
async def test_watchdog_only_restores_stop_authority_after_operator_approval(hass, freezer, approval):
    freezer.move_to(START)
    report_local(hass)
    restored = [State(AUTOMATION, "on")]
    if approval is not None:
        restored.append(State(ARMED, approval))
    mock_restore_cache(hass, restored)
    if approval is not None:
        assert await async_setup_component(hass, "input_boolean", {
            "input_boolean": {"ev_charge_planner_watchdog_armed": {}},
        })
    calls = await install_watchdog(hass, arm=False)  # No turn_on at startup.
    await tick(hass, freezer, 45)
    assert calls == (["stop"] if approval == "on" else [])

    if approval != "on":
        await hass.services.async_call("automation", "trigger", {
            "entity_id": AUTOMATION, "skip_condition": True,
        })
        for _ in range(20):
            await asyncio.sleep(0)
        assert calls == []


@pytest.mark.parametrize("unsafe", [None, "phase-age", "location-age", "plug-age", "away", "unplugged",
                                    "headroom", "inactive-overload", "limit-changed", "invalid-draw",
                                    "no-running-proof", "new-session", "grid", "controller-removed"])
async def test_watchdog_only_keeps_a_verified_running_required_departure(hass, freezer, unsafe):
    freezer.move_to(START)
    report_local(hass, running=unsafe != "new-session")
    report_decision(hass, "grid" if unsafe == "grid" else "required_departure",
                    running=unsafe != "no-running-proof")
    calls = await install_watchdog(hass, stop_outcome="no-readback")

    def refresh():
        hass.states.async_set(SESSION, "on")
        draw = True if unsafe == "invalid-draw" else 12
        hass.states.async_set(LIMIT, "17" if unsafe == "limit-changed" else "16",
                              {**AMPS, "phase_draw_a": [None, draw, None]})
        if unsafe != "location-age":
            hass.states.async_set(LOCATION, "not_home" if unsafe == "away" else "home")
        if unsafe != "plug-age":
            hass.states.async_set(PLUG, "off" if unsafe == "unplugged" else "on")
        if unsafe != "phase-age":
            # L2 reads 25 A while drawing 12 A; at the 16 A limit it could reach 29 A.
            for phase, amps in zip(PHASES, (29 if unsafe == "inactive-overload" else 10,
                                          25 if unsafe == "headroom" else 24, 10), strict=True):
                hass.states.async_set(phase, str(amps), AMPS)
        if unsafe == "controller-removed":
            hass.states.async_remove(DECISION)

    await tick(hass, freezer, 75, report=refresh)
    assert calls == ([] if unsafe is None else ["stop"])
    if unsafe is None:
        await tick(hass, freezer, 150)  # No local reports since the previously safe check.
        assert calls == ["stop"]


async def test_watchdog_leaves_verified_idle_charger_alone_without_heartbeat(hass, freezer):
    freezer.move_to(START)
    report_local(hass, running=False)
    calls = await install_watchdog(hass)
    await tick(hass, freezer, 45)
    assert calls == []


async def test_watchdog_confirms_staggered_idle_reports_across_a_retry(hass, freezer):
    freezer.move_to(START)
    report_local(hass)
    calls = await install_watchdog(hass, stop_outcome="no-readback")
    assert await async_setup_component(hass, "persistent_notification", {})
    await tick(hass, freezer, 45)
    assert calls == ["stop"]

    await tick(hass, freezer, 60, report=lambda: hass.states.async_set(SESSION, "off"))
    await tick(hass, freezer, 75, deadline=True)
    assert calls == ["stop", "stop"]
    await tick(hass, freezer, 90, report=lambda: hass.states.async_set(
        LIMIT, "16", {**AMPS, "phase_draw_a": [None, 0, None]},
    ))
    await tick(hass, freezer, 105, deadline=True)
    assert calls == ["stop", "stop"]


async def test_disarming_watchdog_cancels_further_stop_retries(hass, freezer):
    freezer.move_to(START)
    report_local(hass)
    calls = await install_watchdog(hass, stop_outcome="no-readback")
    assert await async_setup_component(hass, "persistent_notification", {})
    await tick(hass, freezer, 45)
    assert calls == ["stop"]

    await hass.services.async_call("input_boolean", "turn_off", {"entity_id": ARMED}, blocking=True)
    await tick(hass, freezer, 75, deadline=True)
    await tick(hass, freezer, 105, deadline=True)
    assert calls == ["stop"]


@pytest.mark.parametrize("stop_outcome", ["error", "no-readback", "confirmed"])
async def test_watchdog_reports_unconfirmed_stops_and_retries_until_idle(
    hass, freezer, hass_ws_client, hass_owner_user, stop_outcome,
):
    freezer.move_to(START)
    report_local(hass)
    calls = await install_watchdog(hass, stop_outcome=stop_outcome)
    assert await async_setup_component(hass, "persistent_notification", {})
    token = await hass.auth.async_create_refresh_token(hass_owner_user, client_id="http://localhost")
    client = await hass_ws_client(hass, hass.auth.async_create_access_token(token))

    await tick(hass, freezer, 45)
    assert calls == ["stop"]
    freezer.move_to(START + timedelta(seconds=50))
    hass.states.async_set(SESSION, "off")
    if stop_outcome == "confirmed":
        report_local(hass, running=False)
    else:
        hass.states.async_set(LIMIT, "unavailable", {**AMPS, "phase_draw_a": [None, 0, None]})
    await tick(hass, freezer, 75, deadline=True)

    await client.send_json({"id": 1, "type": "persistent_notification/get"})
    response = await client.receive_json()
    assert response["success"]
    if stop_outcome == "confirmed":
        assert calls == ["stop"]
        assert response["result"] == []
    else:
        warning, = response["result"]
        assert warning["notification_id"] == "ev_charge_planner_watchdog_stop_unconfirmed"
        assert "could not confirm charging stopped" in warning["message"]
        assert calls == ["stop", "stop"]
        await tick(hass, freezer, 105, report=lambda: report_local(hass, running=False), deadline=True)
        assert calls == ["stop", "stop"]
