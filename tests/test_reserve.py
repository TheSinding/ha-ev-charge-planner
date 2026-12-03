import pytest

from custom_components.fabia_charge_controller.planner import (
    Observations,
    ReservePolicy,
    plan_reserve,
)


def test_44_percent_at_home_and_plugged_in_would_charge_now():
    plan = plan_reserve(Observations(44, True, True), ReservePolicy())

    assert plan.action == "charge_now"
    assert plan.target_percent == 45
    assert plan.reason == "Battery is below the Minimum Charge Reserve."
    assert plan.hypothetical is True


@pytest.mark.parametrize(
    ("at_home", "plugged_in", "reason"),
    [
        (False, True, "Fabia is away from home."),
        (True, False, "Fabia is unplugged."),
        (None, True, "Fabia's location is unverified."),
        (True, None, "Fabia's plug connection is unverified."),
    ],
)
def test_reserve_waits_without_a_verified_home_connection(
    at_home, plugged_in, reason
):
    plan = plan_reserve(Observations(44, at_home, plugged_in), ReservePolicy())

    assert plan.action == "wait"
    assert plan.reason == reason
    assert plan.hypothetical is True


@pytest.mark.parametrize(
    ("battery_percent", "reason"),
    [
        (None, "Fabia's battery level is unverified."),
        (float("nan"), "Fabia's battery level is unverified."),
        (-1, "Fabia's battery level is unverified."),
        (101, "Fabia's battery level is unverified."),
        (45, "Minimum Charge Reserve is met."),
        (80, "Minimum Charge Reserve is met."),
    ],
)
def test_reserve_waits_on_unverified_or_sufficient_battery(battery_percent, reason):
    plan = plan_reserve(Observations(battery_percent, True, True), ReservePolicy())

    assert plan.action == "wait"
    assert plan.reason == reason


def test_reserve_obeys_supplied_policy():
    plan = plan_reserve(Observations(49, True, True), ReservePolicy(50))

    assert plan.action == "charge_now"
    assert plan.target_percent == 50
