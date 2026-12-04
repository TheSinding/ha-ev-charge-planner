"""Translate charging policy into a hypothetical current request."""

from dataclasses import dataclass
from math import floor, isfinite

from .planner import Plan

MIN_CURRENT_A = 6
REDUCE_ABOVE_A = 28
RECOVER_BELOW_A = 26
RECOVERY_SECONDS = 120


@dataclass(frozen=True)
class CurrentObservations:
    # L1/L2/L3; whole-house current includes the charging draw.
    house_phase_a: tuple[float | None, float | None, float | None]
    # A None phase is inactive, distinct from zero draw on an active phase.
    charging_phase_a: tuple[float | None, float | None, float | None] | None
    applied_current_a: float | None


@dataclass(frozen=True)
class CurrentCaps:
    equipment_a: float
    vehicle_a: float
    max_phase_voltage_v: float


@dataclass(frozen=True)
class CurrentDecision:
    action: str
    requested_current_a: int
    applied_current_a: float | None
    binding_constraint: str
    recovery_since: float | None = None


def _nonnegative(value):
    return value is not None and isfinite(value) and value >= 0


def decide_current(
    plan: Plan,
    observations: CurrentObservations,
    caps: CurrentCaps,
    *,
    now: float,
    previous: CurrentDecision | None = None,
    require_recovery_readback: bool = False,
) -> CurrentDecision:
    """Apply electrical and solar limits to a policy plan; stale inputs are None."""
    applied = observations.applied_current_a
    if not _nonnegative(applied):
        applied = None
    if plan.action in ("wait", "pause"):
        return CurrentDecision(plan.action, 0, applied, "charging_policy")

    house, draw = observations.house_phase_a, observations.charging_phase_a
    if (
        applied is None
        or not all(_nonnegative(amps) for amps in house)
        or draw is None
        or not any(amps is not None for amps in draw)
        or not all(amps is None or _nonnegative(amps) for amps in draw)
        or not all(
            _nonnegative(value) and value > 0
            for value in (caps.equipment_a, caps.vehicle_a, caps.max_phase_voltage_v)
        )
    ):
        return CurrentDecision("pause", 0, applied, "unverified_current")

    limits = [
        (caps.equipment_a, "equipment_cap"),
        (caps.vehicle_a, "vehicle_cap"),
        (32, "controller_ceiling"),
    ]
    for phase, (total, charging) in enumerate(zip(house, draw, strict=True), start=1):
        if charging is not None:
            # Credit only measured draw, and never more than the applied limit.
            other_load = total - min(total, charging, applied)
            limits.append((REDUCE_ABOVE_A - other_load, f"house_phase_l{phase}"))
        elif total > REDUCE_ABOVE_A:
            return CurrentDecision("pause", 0, applied, f"house_phase_l{phase}")

    if plan.action in ("charge_solar", "continue_solar"):
        if not _nonnegative(plan.solar_surplus_w):
            return CurrentDecision("pause", 0, applied, "unverified_solar_surplus")
        active_phases = sum(amps is not None for amps in draw)
        solar_amps = plan.solar_surplus_w / caps.max_phase_voltage_v / active_phases
        limits.append((solar_amps, "solar_surplus"))

    allowed, constraint = min(limits, key=lambda limit: limit[0])
    requested = floor(allowed)
    if requested < MIN_CURRENT_A:
        return CurrentDecision("pause", 0, applied, constraint)
    if not any(draw) or (previous and previous.requested_current_a == 0):
        # A hypothetical (re)start begins at 6 A, regardless of the live limit.
        if max(house) >= RECOVER_BELOW_A:
            return CurrentDecision("pause", 0, applied, "recovery_headroom")
        return CurrentDecision(plan.action, MIN_CURRENT_A, applied, "start_at_minimum")

    baseline = floor(applied)
    since = None
    if previous and previous.requested_current_a >= MIN_CURRENT_A:
        baseline = previous.requested_current_a
        if require_recovery_readback and applied < baseline:
            if (
                previous.binding_constraint == "recovery_rate"
                and previous.recovery_since is not None and now >= previous.recovery_since
                and previous.applied_current_a is not None and applied >= previous.applied_current_a
                and max(house) < RECOVER_BELOW_A and requested >= baseline
            ):
                # Keep the same safe step even across partial readback, without compounding it.
                return CurrentDecision(plan.action, baseline, applied, "recovery_rate",
                                       previous.recovery_since)
            baseline = floor(applied)
        if previous.applied_current_a is not None and applied < previous.applied_current_a:
            baseline = min(baseline, floor(applied))
        else:
            since = previous.recovery_since
    if baseline < MIN_CURRENT_A:
        return CurrentDecision("pause", 0, applied, "unverified_current")
    if max(house) >= RECOVER_BELOW_A:
        baseline = min(baseline, floor(applied))
        if requested > baseline:
            if baseline < MIN_CURRENT_A:
                return CurrentDecision("pause", 0, applied, "recovery_headroom")
            return CurrentDecision(plan.action, baseline, applied, "recovery_headroom")
    if requested <= baseline:
        return CurrentDecision(plan.action, requested, applied, constraint)
    if since is None or now < since:
        since = now
    if now - since < RECOVERY_SECONDS:
        return CurrentDecision(plan.action, baseline, applied, "recovery_delay", since)
    return CurrentDecision(plan.action, baseline + 1, applied, "recovery_rate", now)
