"""Read-only Required Full Departure planning, independent of Home Assistant."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import isfinite
from typing import Iterable

from .grid_prices import GridPriceSlot
from .planner import ManualOverride, Observations, Plan, ReservePolicy, plan_reserve


@dataclass(frozen=True)
class DepartureRequest:
    target_percent: int
    deadline: datetime


@dataclass(frozen=True)
class DepartureTiming:
    wall_kwh_per_percent: float
    conservative_kw: float
    finish_allowance: timedelta


@dataclass(frozen=True, kw_only=True)
class DeparturePlan(Plan):
    windows: tuple[GridPriceSlot, ...]
    energy_needed_kwh: float | None
    latest_safe_start: datetime | None
    predicted_finish: datetime | None
    estimated_grid_cost_dkk: float | None
    price_coverage_complete: bool
    deadline_infeasible: bool | None


def _continuous_windows(start, end, known):
    """Keep the price (or lack of one) visible for mandatory charging time."""
    windows = []
    for slot in known:
        lower, upper = max(start, slot.start), min(end, slot.end)
        if lower < upper:
            if start < lower:
                windows.append(GridPriceSlot(start, lower, None))
            windows.append(GridPriceSlot(lower, upper, slot.price_dkk_per_kwh))
            start = upper
    if start < end:
        windows.append(GridPriceSlot(start, end, None))
    return windows


def plan_departure(
    observations: Observations,
    request: DepartureRequest,
    timing: DepartureTiming,
    now: datetime,
    slots: Iterable[GridPriceSlot],
    *,
    manual_override: ManualOverride = ManualOverride.AUTOMATIC,
) -> DeparturePlan | None:
    """Plan with known non-overlapping grid slots and no assumed solar progress."""
    now = now.astimezone(UTC)
    deadline = request.deadline.astimezone(UTC)
    if deadline <= now:
        return None
    cutoff = deadline - timing.finish_allowance
    battery = observations.battery_percent
    reserve = plan_reserve(observations, ReservePolicy())
    paused = manual_override == ManualOverride.PAUSE
    charge_now = manual_override == ManualOverride.CHARGE_NOW
    pause_action = "pause" if observations.charging_at_home else "wait"
    pause_reason = "Manual Override: Pause."
    if battery is None or not 0 <= battery <= 100:
        return DeparturePlan(
            pause_action if paused else "wait",
            f"{pause_reason} {reserve.reason}" if paused else reserve.reason,
            request.target_percent,
            windows=(), energy_needed_kwh=None, latest_safe_start=None,
            predicted_finish=None, estimated_grid_cost_dkk=None,
            price_coverage_complete=False, deadline_infeasible=None,
        )
    energy = max(0, request.target_percent - battery) * timing.wall_kwh_per_percent
    duration = timedelta(hours=energy / timing.conservative_kw)
    if energy and not duration:
        duration = timedelta(microseconds=1)
    latest = cutoff - duration
    infeasible = bool(energy and now > latest)
    blocked = observations.at_home is not True or observations.plugged_in is not True
    if paused or blocked or not energy:
        reason = reserve.reason if blocked else "Required Full Departure target is met."
        if paused:
            reason = pause_reason if energy else f"{pause_reason} {reason}"
        if infeasible:
            reason = f"Required Full Departure is infeasible. {reason}"
        action = pause_action if paused or (charge_now and not energy) else "wait"
        return DeparturePlan(
            action, reason, request.target_percent,
            windows=(), energy_needed_kwh=energy, latest_safe_start=latest if energy else None,
            predicted_finish=None if energy else now, estimated_grid_cost_dkk=None if energy else 0,
            price_coverage_complete=not energy, deadline_infeasible=infeasible,
        )
    horizon_end = max(cutoff, now + duration)
    known = []
    for slot in slots:
        start = max(now, slot.start.astimezone(UTC))
        end = min(horizon_end, slot.end.astimezone(UTC))
        price = slot.price_dkk_per_kwh
        if start < end and price is not None and isfinite(price):
            known.append(GridPriceSlot(start, end, price))
    known.sort(key=lambda slot: slot.start)
    covered = sum((slot.end - slot.start for slot in known), timedelta())

    reserve_duration = min(duration, timedelta(
        hours=max(0, reserve.target_percent - battery)
        * timing.wall_kwh_per_percent / timing.conservative_kw,
    ))
    immediate_duration = duration if charge_now else reserve_duration
    reserve_end = now + immediate_duration
    immediate = _continuous_windows(now, reserve_end, known)
    windows = list(immediate)
    remaining = duration - immediate_duration
    for slot in sorted(known, key=lambda slot: slot.price_dkk_per_kwh):
        start = max(reserve_end, slot.start)
        used = min(remaining, slot.end - start)
        if used > timedelta():
            windows.append(GridPriceSlot(start, start + used, slot.price_dkk_per_kwh))
            remaining -= used
    reason = "Required Full Departure uses the cheapest adequate known grid slots."
    if remaining:
        # Every known interval after the immediate charge is already selected.
        for gap in reversed(_continuous_windows(reserve_end, horizon_end, known)):
            if gap.price_dkk_per_kwh is None:
                used = min(remaining, gap.end - gap.start)
                windows.append(GridPriceSlot(gap.end - used, gap.end, None))
                remaining -= used
                if not remaining:
                    break
        reason = "Not enough known prices; schedule the remaining time before the deadline."
    if charge_now:
        reason = "Manual Override: Charge now for Required Full Departure."
    elif immediate:
        reason = f"Restore the Minimum Charge Reserve now. {reason}"
    if infeasible:
        reason = "Required Full Departure is infeasible; charge as soon as eligible."
    windows.sort(key=lambda slot: slot.start)
    return DeparturePlan(
        action="charge_now" if windows and windows[0].start == now else "wait",
        reason=reason,
        target_percent=request.target_percent,
        windows=tuple(windows),
        energy_needed_kwh=energy,
        latest_safe_start=latest,
        predicted_finish=windows[-1].end + timing.finish_allowance,
        estimated_grid_cost_dkk=None if any(
            slot.price_dkk_per_kwh is None for slot in windows
        ) else sum(
            (slot.end - slot.start) / timedelta(hours=1) * timing.conservative_kw * slot.price_dkk_per_kwh
            for slot in windows
        ),
        price_coverage_complete=covered >= horizon_end - now,
        deadline_infeasible=infeasible,
    )
