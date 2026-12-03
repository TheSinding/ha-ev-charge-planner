"""Read-only charging policy; independent of Home Assistant."""

from dataclasses import dataclass, replace
from enum import StrEnum
from math import isfinite
from typing import ClassVar


class ManualOverride(StrEnum):
    AUTOMATIC = "Automatic"
    CHARGE_NOW = "Charge now"
    PAUSE = "Pause"


@dataclass(frozen=True)
class Observations:
    battery_percent: float | None
    at_home: bool | None
    plugged_in: bool | None
    grid_power_w: float | None = None  # Positive import, negative export.
    charger_power_w: float | None = None

    @property
    def charging_at_home(self) -> bool:
        power = self.charger_power_w
        return (
            self.at_home is True and self.plugged_in is True
            and power is not None and isfinite(power) and power > 0
        )


@dataclass(frozen=True)
class SolarPolicy:
    minimum_surplus_w: float
    wall_kwh_per_percent: float
    sustain_seconds: float = 120


@dataclass(frozen=True)
class ReservePolicy:
    minimum_charge_reserve: int = 45
    solar: SolarPolicy | None = None


@dataclass(frozen=True)
class Plan:
    action: str
    reason: str
    target_percent: int
    solar_surplus_w: float | None = None
    solar_usable_since: float | None = None
    remaining_wall_kwh: float | None = None
    hypothetical: ClassVar[bool] = True


def plan_reserve(
    observations: Observations,
    policy: ReservePolicy,
    *,
    now: float = 0,
    previous: Plan | None = None,
    solar_target_percent: int = 80,
    manual_override: ManualOverride = ManualOverride.AUTOMATIC,
) -> Plan:
    """Restore the reserve first, then consider solar with consecutive observations.

    Pass the previous plan and time in seconds for solar qualification, and report
    unavailable or stale power as None.
    """
    target = (
        policy.minimum_charge_reserve if manual_override == ManualOverride.AUTOMATIC
        else solar_target_percent
    )
    paused = (
        Plan("pause" if observations.charging_at_home else "wait", "Manual Override: Pause.", target)
        if manual_override == ManualOverride.PAUSE else None
    )
    if observations.at_home is not True:
        reason = (
            "Fabia is away from home."
            if observations.at_home is False
            else "Fabia's location is unverified."
        )
    elif observations.plugged_in is not True:
        reason = (
            "Fabia is unplugged."
            if observations.plugged_in is False
            else "Fabia's plug connection is unverified."
        )
    elif (battery := observations.battery_percent) is None or not 0 <= battery <= 100:
        reason = "Fabia's battery level is unverified."
    else:
        if paused is not None:
            plan = paused
        elif manual_override == ManualOverride.CHARGE_NOW:
            plan = (
                Plan("charge_now", "Manual Override: Charge now.", target)
                if battery < target else Plan(
                    "pause" if observations.charging_at_home else "wait",
                    "Routine Charge Target is met.", target,
                )
            )
        elif battery < target:
            plan = Plan("charge_now", "Battery is below the Minimum Charge Reserve.", target)
        else:
            plan = Plan("wait", "Minimum Charge Reserve is met.", target)
        if (solar := policy.solar) is None:
            return plan

        grid, charger = observations.grid_power_w, observations.charger_power_w
        if charger is not None and (not isfinite(charger) or charger < 0):
            charger = None
        surplus = (
            max(0, charger - grid)
            if charger is not None and grid is not None and isfinite(grid)
            else None
        )
        if manual_override == ManualOverride.AUTOMATIC and battery >= target:
            plan = _plan_solar(battery, charger, grid, surplus, solar, now, previous, solar_target_percent)
        return replace(
            plan,
            solar_surplus_w=surplus,
            remaining_wall_kwh=(
                max(0, plan.target_percent - battery) * solar.wall_kwh_per_percent
            ),
        )
    return paused or Plan("wait", reason, target)


def _plan_solar(battery, charger, grid, surplus, policy, now, previous, target):
    pause_if_charging = "pause" if charger is not None and charger > 0 else "wait"
    if battery >= target:
        return Plan(pause_if_charging, "Routine Charge Target is met.", target)
    if charger is None:
        return Plan("wait", "Charger power is unverified.", target)
    if surplus is None:
        return Plan(pause_if_charging, "Grid power is unverified.", target)
    if charger > 0:
        if grid > 0:
            return Plan(
                "pause", "Continuing at the observed draw would import grid power.", target
            )
        return Plan(
            "continue_solar", "The observed charge is covered by Solar Surplus.", target
        )
    if surplus < policy.minimum_surplus_w:
        return Plan("wait", "Not enough usable Solar Surplus.", target)

    since = previous.solar_usable_since if previous else None
    if since is None or now < since:
        since = now
    if now - since < policy.sustain_seconds:
        return Plan(
            "wait", "Waiting for sustained Solar Surplus.", target, solar_usable_since=since
        )
    return Plan(
        "charge_solar", "Sustained Solar Surplus is available.", target, solar_usable_since=since
    )
