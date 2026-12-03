import pytest

from custom_components.fabia_charge_controller.current import (
    CurrentCaps,
    CurrentObservations,
    decide_current,
)
from custom_components.fabia_charge_controller.planner import (
    Observations,
    ReservePolicy,
    SolarPolicy,
    plan_reserve,
)

RESERVE = plan_reserve(Observations(44, True, True), ReservePolicy())
CAPS = CurrentCaps(equipment_a=24, vehicle_a=20, max_phase_voltage_v=253)


def test_busy_charging_phase_reduces_the_request_without_changing_applied_current():
    decision = decide_current(
        RESERVE, CurrentObservations((12, 31, 25), (None, 12, 12), 16), CAPS, now=0
    )

    assert decision.action == "charge_now"
    assert decision.requested_current_a == 9
    assert decision.applied_current_a == 16
    assert decision.binding_constraint == "house_phase_l2"


@pytest.mark.parametrize(
    ("equipment", "vehicle", "expected", "constraint"),
    [(13, 16, 13, "equipment_cap"), (16, 13, 13, "vehicle_cap"), (5, 16, 0, "equipment_cap")],
)
def test_configured_caps_can_limit_or_prevent_reserve_charging(equipment, vehicle, expected, constraint):
    decision = decide_current(
        RESERVE,
        CurrentObservations((19, 12, 12), (16, None, None), 16),
        CurrentCaps(equipment, vehicle, 253),
        now=0,
    )

    assert decision.requested_current_a == expected
    assert decision.binding_constraint == constraint
    assert decision.action == ("charge_now" if expected else "pause")


def test_recovery_waits_below_26_then_adds_only_one_amp_per_two_minutes():
    busy = CurrentObservations((12, 31, 25), (None, 12, 12), 16)
    reduced = decide_current(RESERVE, busy, CAPS, now=0)

    at_threshold = CurrentObservations((26, 19, 20), (None, 9, 9), 9)
    held = decide_current(RESERVE, at_threshold, CAPS, now=120, previous=reduced)
    assert held.requested_current_a == 9
    assert held.binding_constraint == "recovery_headroom"

    clear = CurrentObservations((25, 19, 20), (None, 9, 9), 9)
    decision = held
    for now, expected in ((121, 9), (240, 9), (241, 10), (360, 10), (361, 11)):
        decision = decide_current(RESERVE, clear, CAPS, now=now, previous=decision)
        assert decision.requested_current_a == expected

    stale = CurrentObservations((None, 19, 20), (None, 9, 9), 9)
    paused = decide_current(RESERVE, stale, CAPS, now=481, previous=decision)
    assert paused.requested_current_a == 0
    assert paused.applied_current_a == 9
    assert paused.binding_constraint == "unverified_current"
    assert paused.action == "pause"

    reopened = decide_current(RESERVE, clear, CAPS, now=482, previous=paused)
    assert reopened.requested_current_a == 6
    assert reopened.binding_constraint == "start_at_minimum"


@pytest.mark.parametrize("applied", [5, 0])
def test_reserve_pauses_if_recovery_would_hold_below_six_amps(applied):
    previous = decide_current(
        RESERVE, CurrentObservations((12, 25, 12), (0, None, None), applied), CAPS, now=0
    )
    assert previous.requested_current_a == 6

    decision = decide_current(
        RESERVE, CurrentObservations((13, 26, 12), (1, None, None), applied), CAPS,
        now=1, previous=previous,
    )

    assert (decision.action, decision.requested_current_a) == ("pause", 0)
    assert decision.applied_current_a == applied
    assert decision.binding_constraint == "recovery_headroom"


def test_reserve_pauses_immediately_if_six_amps_would_overload_a_phase():
    decision = decide_current(
        RESERVE, CurrentObservations((30, 11, 12), (7, None, None), 8), CAPS, now=1
    )

    assert decision.action == "pause"
    assert decision.requested_current_a == 0
    assert decision.binding_constraint == "house_phase_l1"


@pytest.mark.parametrize(
    ("draw", "grid_w", "expected"),
    [((15, None, None), -1200, 18), ((5, 5, 5), -1200, 6), ((5, 5, 5), -900, 0)],
)
def test_solar_budget_includes_existing_draw_and_depends_on_actual_phases(draw, grid_w, expected):
    plan = plan_reserve(
        Observations(65, True, True, grid_power_w=grid_w, charger_power_w=3600),
        ReservePolicy(solar=SolarPolicy(1400, 0.4)),
    )
    decision = decide_current(
        plan, CurrentObservations((17, 7, 7), draw, 18), CAPS, now=0
    )

    assert decision.requested_current_a == expected
    assert decision.binding_constraint == "solar_surplus"
    assert decision.action == ("continue_solar" if expected else "pause")


def test_idle_start_uses_six_amps_even_when_the_charger_retains_a_higher_limit():
    decision = decide_current(
        RESERVE, CurrentObservations((10, 11, 12), (None, 0, None), 20), CAPS, now=0
    )

    assert decision.action == "charge_now"
    assert decision.requested_current_a == 6
    assert decision.applied_current_a == 20
