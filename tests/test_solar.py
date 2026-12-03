import pytest

from custom_components.fabia_charge_controller.planner import (
    Observations,
    ReservePolicy,
    SolarPolicy,
    plan_reserve,
)

POLICY = ReservePolicy(solar=SolarPolicy(minimum_surplus_w=1400, wall_kwh_per_percent=0.4))


def test_usable_export_must_persist_before_suggesting_a_routine_start():
    observations = Observations(65, True, True, grid_power_w=-1800, charger_power_w=0)

    first = plan_reserve(observations, POLICY, now=0)
    early = plan_reserve(observations, POLICY, now=119, previous=first)
    sustained = plan_reserve(observations, POLICY, now=120, previous=early)

    assert first.action == early.action == "wait"
    assert "sustained" in early.reason
    assert sustained.action == "charge_solar"
    assert sustained.target_percent == 80
    assert sustained.solar_surplus_w == 1800
    assert sustained.hypothetical is True


def test_existing_draw_counts_as_surplus_but_import_pauses_and_restarts_the_wait():
    running = Observations(65, True, True, grid_power_w=-100, charger_power_w=2100)
    importing = Observations(65, True, True, grid_power_w=300, charger_power_w=2100)
    idle = Observations(65, True, True, grid_power_w=-1800, charger_power_w=0)

    continued = plan_reserve(running, POLICY, now=0)
    paused = plan_reserve(importing, POLICY, now=300, previous=continued)
    recovered = plan_reserve(idle, POLICY, now=310, previous=paused)
    restarted = plan_reserve(idle, POLICY, now=430, previous=recovered)

    assert continued.action == "continue_solar"
    assert continued.solar_surplus_w == 2200
    assert paused.action == "pause"
    assert paused.solar_surplus_w == 1800
    assert "import" in paused.reason
    assert recovered.action == "wait"
    assert restarted.action == "charge_solar"


def test_observed_battery_progress_reduces_remaining_wall_energy_until_target():
    first = plan_reserve(Observations(65, True, True, -200, 2000), POLICY)
    later = plan_reserve(Observations(70, True, True, -200, 2000), POLICY, previous=first)
    met = plan_reserve(Observations(80, True, True, -200, 2000), POLICY, previous=later)

    assert first.remaining_wall_kwh == 6
    assert later.remaining_wall_kwh == 4
    assert met.remaining_wall_kwh == 0
    assert met.action == "pause"
    assert "Routine Charge Target is met" in met.reason


def test_solar_configuration_does_not_make_reserve_restoration_wait_for_sun():
    plan = plan_reserve(Observations(44, True, True, 900, 0), POLICY)

    assert plan.action == "charge_now"
    assert plan.target_percent == 45
    assert plan.remaining_wall_kwh == 0.4


@pytest.mark.parametrize(
    ("grid", "charger", "action", "reason"),
    [
        (None, 0, "wait", "Grid power is unverified."),
        (float("nan"), 2100, "pause", "Grid power is unverified."),
        (-1800, None, "wait", "Charger power is unverified."),
        (-1800, -100, "wait", "Charger power is unverified."),
        (-1300, 0, "wait", "Not enough usable Solar Surplus."),
    ],
)
def test_missing_or_insufficient_surplus_interrupts_start_qualification(
    grid, charger, action, reason
):
    idle = Observations(65, True, True, -1800, 0)
    first = plan_reserve(idle, POLICY, now=0)
    interrupted = plan_reserve(
        Observations(65, True, True, grid, charger), POLICY, now=119, previous=first
    )
    recovering = plan_reserve(idle, POLICY, now=120, previous=interrupted)

    assert interrupted.action == action
    assert interrupted.reason == reason
    if "unverified" in reason:
        assert interrupted.solar_surplus_w is None
    assert recovering.action == "wait"
