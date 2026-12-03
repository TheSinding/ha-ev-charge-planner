import pytest

from custom_components.fabia_charge_controller.planner import (
    ManualOverride,
    Observations,
    ReservePolicy,
    SolarPolicy,
    plan_reserve,
)


@pytest.mark.parametrize(("observations", "action"), [
    (Observations(44, True, True), "charge_now"),
    (Observations(65, True, True, 300, 0), "charge_now"),
    (Observations(80, True, True, 300, 1800), "pause"),
    (Observations(80, True, True), "wait"),
    (Observations(65, False, True), "wait"),
    (Observations(65, True, None), "wait"),
    (Observations(None, True, True), "wait"),
])
def test_charge_now_skips_waiting_but_observes_target_and_eligibility(observations, action):
    plan = plan_reserve(
        observations, ReservePolicy(solar=SolarPolicy(1400, 0.4)),
        manual_override=ManualOverride.CHARGE_NOW,
    )
    assert plan.action == action
    assert plan.target_percent == 80
    assert plan.hypothetical


@pytest.mark.parametrize(("battery", "charger", "action"), [
    (44, 0, "wait"), (44, 1800, "pause"), (None, 1800, "pause"),
    (65, None, "wait"), (65, float("inf"), "wait"),
])
def test_pause_blocks_reserve_restoration_and_pauses_observed_charging(battery, charger, action):
    plan = plan_reserve(
        Observations(battery, True, True, charger_power_w=charger), ReservePolicy(),
        manual_override=ManualOverride.PAUSE,
    )
    assert plan.action == action
    assert "Pause" in plan.reason
    assert plan.hypothetical
