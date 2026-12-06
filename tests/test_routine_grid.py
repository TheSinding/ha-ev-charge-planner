from datetime import UTC, datetime, timedelta

import pytest

from custom_components.ev_charge_planner.grid_prices import GridPriceSlot
from custom_components.ev_charge_planner.planner import (
    Observations,
    ReservePolicy,
    RoutineGridPolicy,
    SolarPolicy,
    plan_routine_grid,
)

NOW = datetime(2026, 12, 3, 8, tzinfo=UTC)


def at(hours):
    return NOW + timedelta(hours=hours)


def slot(start, end, price):
    return GridPriceSlot(at(start), at(end), price)


def decide(slots, ceiling=0.5, *, now=NOW, battery=65, horizon=3, wall_energy=0.41):
    return plan_routine_grid(
        Observations(battery, True, True),
        RoutineGridPolicy(price_ceiling_dkk_per_kwh=ceiling, wall_kwh_per_percent=wall_energy),
        now,
        slots,
        coverage_end=at(horizon),
    )


def test_routine_consumes_final_prices_at_their_absolute_instants():
    from custom_components.ev_charge_planner.grid_prices import grid_price_slots

    now = datetime.fromisoformat("2026-12-03T08:00:00Z")
    slots = grid_price_slots([
        {"start": "2026-12-03T03:15:00-05:00", "end": "2026-12-03T08:30:00Z", "price": -0.5},
        {"start": "2026-12-03T08:00:00Z", "end": "2026-12-03T08:15:00Z", "price": 1},
    ])
    plan = plan_routine_grid(
        Observations(79, True, True), RoutineGridPolicy(-0.5, 1.025), now, slots,
        coverage_end=datetime.fromisoformat("2026-12-03T08:30:00Z"),
    )
    assert plan.price_coverage_complete
    window, = plan.windows
    assert window.start.isoformat() == "2026-12-03T08:15:00+00:00"
    assert plan.estimated_priced_windows_cost_dkk == pytest.approx(-0.5125)


def test_routine_plan_uses_cheapest_split_slots_under_inclusive_ceiling():
    plan = decide([slot(0, 1, 0.5), slot(1, 2, 0.7), slot(2, 3, -0.5)])

    assert plan.action == "charge_now"
    assert plan.target_percent == 80
    assert plan.hypothetical is True
    assert [(window.start, window.end) for window in plan.windows] == [
        (at(0), at(0.5)), (at(2), at(3)),
    ]
    assert plan.estimated_energy_needed_kwh == pytest.approx(6.15)
    assert plan.estimated_priced_windows_cost_dkk == pytest.approx(-1.025)
    assert plan.price_coverage_complete is True
    assert plan.predicted_finish == at(3)


@pytest.mark.parametrize("ceiling", [None, 0.1])
def test_routine_plan_waits_with_unset_or_unmet_ceiling(ceiling):
    plan = decide([slot(0, 1, None), slot(1, 3, 0.4)], ceiling=ceiling)

    assert plan.action == "wait"
    assert plan.windows == ()
    assert plan.estimated_priced_windows_cost_dkk is None
    assert plan.price_coverage_complete is False


@pytest.mark.parametrize("future_price", [None, 0.8], ids=["unknown", "known-ineligible"])
def test_routine_pause_while_importing_reports_price_coverage_without_windows(future_price):
    plan = plan_routine_grid(
        Observations(65, True, True, grid_power_w=4100, charger_power_w=4100),
        RoutineGridPolicy(price_ceiling_dkk_per_kwh=0.5),
        NOW,
        [slot(0, 1, 0.8), slot(1, 3, future_price)],
        coverage_end=at(3),
        reserve_policy=ReservePolicy(solar=SolarPolicy(1400, 0.41)),
    )

    assert plan.action == "pause"
    assert plan.price_coverage_complete is (future_price is not None)
    assert plan.windows == ()
    assert plan.estimated_priced_windows_cost_dkk is None
    assert plan.predicted_finish is None
    assert plan.estimated_energy_needed_kwh == pytest.approx(6.15)


def test_routine_plan_uses_only_remaining_known_capacity_and_marks_partial_pricing():
    plan = decide([slot(0, 1, -0.5), slot(1, 2, None)], now=at(0.75))

    assert plan.action == "charge_now"
    assert [(window.start, window.end) for window in plan.windows] == [(at(0.75), at(1))]
    assert plan.estimated_priced_windows_cost_dkk == pytest.approx(-0.5125)
    assert plan.price_coverage_complete is False
    assert plan.predicted_finish is None


@pytest.mark.parametrize(
    ("battery", "wall_energy", "action", "target"),
    [(44, 0.41, "charge_now", 45), (80, 0.41, "wait", 80), (65, None, "wait", 80)],
)
def test_routine_prices_do_not_override_reserve_target_or_missing_calibration(
    battery, wall_energy, action, target
):
    plan = decide([slot(0, 3, -0.5)], battery=battery, wall_energy=wall_energy)

    assert plan.action == action
    assert plan.target_percent == target


def test_qualified_solar_takes_precedence_over_a_cheap_grid_window():
    policy = RoutineGridPolicy(price_ceiling_dkk_per_kwh=0)
    slots = [slot(0, 3, -0.5)]
    reserve = ReservePolicy(solar=SolarPolicy(1400, 0.41))
    observations = Observations(65, True, True, grid_power_w=-1800, charger_power_w=0)
    first = plan_routine_grid(
        observations, policy, NOW, slots, coverage_end=at(3), reserve_policy=reserve
    )
    assert first.action == "charge_now"

    qualified = plan_routine_grid(
        observations, policy, NOW + timedelta(minutes=2), slots,
        coverage_end=at(3), reserve_policy=reserve, previous=first,
    )
    assert qualified.action == "charge_solar"


def test_routine_grid_window_stays_open_when_charging_begins_importing():
    policy = RoutineGridPolicy(price_ceiling_dkk_per_kwh=0)
    slots = [slot(0, 1, -0.5), slot(1, 2, 0.1), slot(2, 3, -0.5)]
    reserve = ReservePolicy(solar=SolarPolicy(1400, 0.41))
    start = plan_routine_grid(
        Observations(65, True, True, grid_power_w=0, charger_power_w=0),
        policy, NOW, slots, coverage_end=at(3), reserve_policy=reserve,
    )
    assert start.action == "charge_now"

    importing = Observations(65, True, True, grid_power_w=4100, charger_power_w=4100)
    now = NOW + timedelta(minutes=1)
    running = plan_routine_grid(
        importing, policy, now, slots, coverage_end=at(3), reserve_policy=reserve, previous=start,
    )
    assert running.action == "charge_now"
    assert running.target_percent == 80
    assert [(window.start, window.end) for window in running.windows] == [
        (now, at(1)), (at(2), at(2.5) + timedelta(minutes=1)),
    ]

    unverified = plan_routine_grid(
        Observations(65, True, True, charger_power_w=4100), policy, now, slots,
        coverage_end=at(3), reserve_policy=reserve, previous=running,
    )
    assert unverified.action == "pause"
    assert unverified.reason == "Grid power is unverified."
    assert unverified.windows == running.windows

    expired = plan_routine_grid(
        importing, policy, at(1), slots, coverage_end=at(3), reserve_policy=reserve, previous=running,
    )
    assert expired.action == "pause"
