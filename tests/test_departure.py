from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.fabia_charge_controller.departure import (
    DepartureRequest,
    DepartureTiming,
    plan_departure,
)
from custom_components.fabia_charge_controller.grid_prices import GridPriceSlot
from custom_components.fabia_charge_controller.planner import ManualOverride, Observations

NOW = datetime(2026, 12, 3, 8, tzinfo=UTC)
TIMING = DepartureTiming(0.5, 5, timedelta(minutes=30))


def at(hours):
    return NOW + timedelta(hours=hours)


def test_departure_buys_the_cheapest_adequate_split_windows_even_at_high_prices():
    plan = plan_departure(
        Observations(80, True, True), DepartureRequest(100, at(4)), TIMING, NOW,
        [GridPriceSlot(at(start), at(end), price) for start, end, price in (
            (0, 1, 8), (1, 2, 20), (2, 3.5, 12),
        )],
    )

    assert plan.action == "charge_now"
    assert plan.target_percent == 100
    assert [(window.start, window.end) for window in plan.windows] == [
        (at(0), at(1)), (at(2), at(3)),
    ]
    assert plan.latest_safe_start == at(1.5)
    assert plan.predicted_finish == at(3.5)
    assert plan.energy_needed_kwh == 10
    assert plan.estimated_grid_cost_dkk == 100
    assert plan.hypothetical is True


def test_missing_prices_cannot_delay_charging_past_the_latest_safe_start():
    request = DepartureRequest(100, at(3))
    before = plan_departure(Observations(80, True, True), request, TIMING, NOW, [])
    assert before.action == "wait"
    assert before.windows[0].start == at(0.5)

    at_start = plan_departure(Observations(80, True, True), request, TIMING, at(0.5), [])
    assert at_start.action == "charge_now"
    assert at_start.predicted_finish == at(3)
    assert at_start.latest_safe_start == at(0.5)
    assert at_start.estimated_grid_cost_dkk is None
    assert not at_start.price_coverage_complete


def test_partial_prices_keep_cheap_windows_and_fill_only_uncovered_time():
    slots = [GridPriceSlot(at(0), at(0.5), 1), GridPriceSlot(at(3), at(3.5), 2)]
    plan = plan_departure(
        Observations(80, True, True), DepartureRequest(100, at(4)), TIMING, NOW, slots,
    )

    assert plan.action == "charge_now"
    assert plan.windows == (slots[0], GridPriceSlot(at(2), at(3), None), slots[1])
    assert plan.predicted_finish == at(4)
    assert not plan.deadline_infeasible
    assert plan.estimated_grid_cost_dkk is None
    assert not plan.price_coverage_complete


@pytest.mark.parametrize(("home", "plugged", "action"), [
    (True, True, "charge_now"), (False, True, "wait"), (True, None, "wait"),
])
def test_infeasible_departure_recommends_charging_as_soon_as_eligible(home, plugged, action):
    plan = plan_departure(
        Observations(80, home, plugged), DepartureRequest(100, at(1)), TIMING, NOW, [],
    )
    assert plan.action == action
    assert plan.deadline_infeasible
    assert plan.latest_safe_start == at(-1.5)
    assert plan.predicted_finish == (at(2.5) if action == "charge_now" else None)
    assert "infeasible" in plan.reason


def test_charge_now_uses_the_full_departure_target_without_waiting_for_cheaper_slots():
    slots = [GridPriceSlot(at(0), at(2), 8), GridPriceSlot(at(2), at(4), 1)]
    request = DepartureRequest(100, at(5))
    plan = plan_departure(
        Observations(80, True, True), request, TIMING, NOW, slots,
        manual_override=ManualOverride.CHARGE_NOW,
    )
    assert plan.action == "charge_now"
    assert plan.target_percent == 100
    assert plan.windows == (slots[0],)
    assert plan.predicted_finish == at(2.5)
    assert plan.estimated_grid_cost_dkk == 80

    full = plan_departure(
        Observations(100, True, True, charger_power_w=1800), request, TIMING, NOW, slots,
        manual_override=ManualOverride.CHARGE_NOW,
    )
    assert full.action == "pause"
    assert not full.windows


@pytest.mark.parametrize(("hours", "charger", "action", "infeasible"), [
    (3, 0, "wait", False), (2, 0, "wait", True), (2, 1800, "pause", True),
])
def test_pause_never_schedules_a_departure_start_even_if_it_makes_the_deadline_infeasible(
    hours, charger, action, infeasible,
):
    plan = plan_departure(
        Observations(80, True, True, charger_power_w=charger), DepartureRequest(100, at(hours)),
        TIMING, NOW, [], manual_override=ManualOverride.PAUSE,
    )
    assert plan.action == action
    assert plan.deadline_infeasible is infeasible
    assert plan.latest_safe_start == at(hours - 2.5)
    assert not plan.windows
    assert plan.predicted_finish is None
    assert "Pause" in plan.reason


def test_late_finish_still_estimates_cost_when_the_actual_windows_are_priced():
    plan = plan_departure(
        Observations(80, True, True), DepartureRequest(100, at(1)), TIMING, NOW,
        [GridPriceSlot(at(0), at(2), 3)],
    )
    assert plan.action == "charge_now"
    assert plan.predicted_finish == at(2.5)
    assert plan.estimated_grid_cost_dkk == 30


def test_source_independent_target_replans_from_observed_progress_and_expires():
    request = DepartureRequest(90, at(3))
    initial = plan_departure(Observations(80, True, True), request, TIMING, NOW, [])
    progress = plan_departure(Observations(85, True, True), request, TIMING, NOW, [])
    reached = plan_departure(Observations(90, True, True), request, TIMING, NOW, [])
    assert initial.energy_needed_kwh == 5
    assert progress.energy_needed_kwh == 2.5
    assert progress.latest_safe_start == at(2)
    assert reached.action == "wait"
    assert not reached.windows
    assert plan_departure(Observations(85, True, True), request, TIMING, at(3), []) is None


def test_departure_restores_the_reserve_before_waiting_for_cheap_power():
    plan = plan_departure(
        Observations(40, True, True), DepartureRequest(100, at(9)), TIMING, NOW,
        [GridPriceSlot(at(0), at(2), 8), GridPriceSlot(at(2), at(8.5), 1)],
    )
    assert plan.action == "charge_now"
    assert [(window.start, window.end) for window in plan.windows] == [
        (at(0), at(0.5)), (at(2), at(7.5)),
    ]
    assert plan.estimated_grid_cost_dkk == 47.5


@pytest.mark.parametrize(("month", "day", "start_hour", "end_hour", "end_fold"), [
    (3, 29, 1, 3, 0),  # A skipped hour still takes one real hour.
    (10, 25, 2, 2, 1),  # Both copies of 02:00 are distinct instants.
])
def test_departure_schedules_by_elapsed_time_across_copenhagen_clock_changes(
    month, day, start_hour, end_hour, end_fold,
):
    zone = ZoneInfo("Europe/Copenhagen")
    start = datetime(2026, month, day, start_hour, tzinfo=zone)
    end = datetime(2026, month, day, end_hour, tzinfo=zone, fold=end_fold)
    deadline = end.astimezone(UTC) + timedelta(minutes=30)
    plan = plan_departure(
        Observations(90, True, True), DepartureRequest(100, deadline), TIMING, start,
        [GridPriceSlot(start, end, -1)],
    )
    assert plan.action == "charge_now"
    assert plan.latest_safe_start == start.astimezone(UTC)
    assert plan.predicted_finish == deadline
    assert plan.estimated_grid_cost_dkk == -5
    assert plan.price_coverage_complete
