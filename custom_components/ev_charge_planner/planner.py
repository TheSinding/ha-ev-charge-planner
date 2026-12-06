"""Read-only charging policy; independent of Home Assistant."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from math import isfinite
from typing import ClassVar

from .grid_prices import GridPriceSlot

CONSERVATIVE_CHARGING_KW = 4.1
ROUTINE_CHARGE_TARGET = 80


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
    solar_target_percent: int = ROUTINE_CHARGE_TARGET,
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
            "The car is away from home."
            if observations.at_home is False
            else "The car's location is unverified."
        )
    elif observations.plugged_in is not True:
        reason = (
            "The car is unplugged."
            if observations.plugged_in is False
            else "The car's plug connection is unverified."
        )
    elif (battery := observations.battery_percent) is None or not 0 <= battery <= 100:
        reason = "The car's battery level is unverified."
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


@dataclass(frozen=True)
class RoutineGridPolicy:
    price_ceiling_dkk_per_kwh: float | None = None
    wall_kwh_per_percent: float | None = None


@dataclass(frozen=True)
class GridWindow:
    start: datetime
    end: datetime
    energy_kwh: float
    price_dkk_per_kwh: float


@dataclass(frozen=True, kw_only=True)
class RoutineGridPlan(Plan):
    windows: tuple[GridWindow, ...]
    estimated_energy_needed_kwh: float | None
    price_coverage_complete: bool
    predicted_finish: datetime | None

    @property
    def estimated_priced_windows_cost_dkk(self) -> float | None:
        if self.windows:
            return sum(
                window.energy_kwh * window.price_dkk_per_kwh for window in self.windows
            )
        return None


def plan_routine_grid(
    observations: Observations,
    policy: RoutineGridPolicy,
    now: datetime,
    slots: list[GridPriceSlot],
    *,
    coverage_end: datetime | None,
    reserve_policy: ReservePolicy = ReservePolicy(),
    previous: Plan | None = None,
) -> Plan:
    """Prefer reserve and solar decisions; otherwise consider UTC-normalized grid slots."""
    reserve = plan_reserve(observations, reserve_policy, now=now.timestamp(), previous=previous)
    battery = observations.battery_percent
    if (
        reserve.action not in ("wait", "pause")
        or observations.at_home is not True
        or observations.plugged_in is not True
        or battery is None
        or not reserve_policy.minimum_charge_reserve <= battery <= 100
    ):
        return reserve

    target = ROUTINE_CHARGE_TARGET
    wall_energy = (
        reserve_policy.solar.wall_kwh_per_percent
        if reserve_policy.solar is not None
        else policy.wall_kwh_per_percent
    )
    needed = (
        max(0, target - battery) * wall_energy
        if wall_energy is not None and isfinite(wall_energy) and wall_energy > 0
        else None
    )
    if needed is not None and not isfinite(needed):
        needed = None
    known = sorted(
        (slot for slot in slots if slot.price_dkk_per_kwh is not None and slot.end > now),
        key=lambda slot: slot.start,
    )
    covered_until = now
    for slot in known:
        if slot.start > covered_until:
            break
        covered_until = slot.end
    complete = coverage_end is not None and now < coverage_end <= covered_until

    ceiling = policy.price_ceiling_dkk_per_kwh
    windows = []
    remaining = needed
    action = "wait"
    if battery >= target:
        reason = "Routine Charge Target is met."
    elif ceiling is None or not isfinite(ceiling):
        reason = "No routine grid price ceiling is set."
    elif needed is None:
        reason = "Wall energy per percentage point is not configured."
    else:
        for slot in sorted(known, key=lambda slot: slot.price_dkk_per_kwh):
            if slot.price_dkk_per_kwh > ceiling:
                break
            start = max(now, slot.start)
            capacity = (slot.end - start).total_seconds() / 3600 * CONSERVATIVE_CHARGING_KW
            energy = min(remaining, capacity)
            end = min(slot.end, start + timedelta(hours=energy / CONSERVATIVE_CHARGING_KW))
            if end <= start:
                break
            windows.append(GridWindow(start, end, energy, slot.price_dkk_per_kwh))
            remaining -= energy
            if remaining <= 1e-9:
                break
        windows.sort(key=lambda window: window.start)
        if not windows:
            reason = "No known routine grid slot meets the price ceiling."
        elif windows[0].start == now:
            action = "charge_now"
            reason = "A selected routine grid window is open."
        else:
            reason = "Waiting for a selected routine grid window."

    # An open grid window permits measured import, not unverified grid power.
    if reserve.action == "pause" and (action != "charge_now" or reserve.solar_surplus_w is None):
        action, reason = reserve.action, reserve.reason
    elif not windows and reserve_policy.solar is not None:
        reason = reserve.reason

    return RoutineGridPlan(
        action,
        reason,
        target,
        solar_surplus_w=reserve.solar_surplus_w,
        solar_usable_since=reserve.solar_usable_since,
        remaining_wall_kwh=reserve.remaining_wall_kwh,
        windows=tuple(windows),
        estimated_energy_needed_kwh=needed,
        price_coverage_complete=complete,
        predicted_finish=windows[-1].end if windows and remaining <= 1e-9 else None,
    )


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
