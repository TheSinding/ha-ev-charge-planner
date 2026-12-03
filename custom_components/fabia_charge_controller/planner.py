"""Read-only reserve restoration policy; independent of Home Assistant."""

from dataclasses import dataclass
from typing import ClassVar


@dataclass(frozen=True)
class Observations:
    battery_percent: float | None
    at_home: bool | None
    plugged_in: bool | None


@dataclass(frozen=True)
class ReservePolicy:
    minimum_charge_reserve: int = 45


@dataclass(frozen=True)
class Plan:
    action: str
    reason: str
    target_percent: int
    hypothetical: ClassVar[bool] = True


def plan_reserve(observations: Observations, policy: ReservePolicy) -> Plan:
    """Propose what to do about the Minimum Charge Reserve, never execute it."""
    target = policy.minimum_charge_reserve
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
    elif battery >= target:
        reason = "Minimum Charge Reserve is met."
    else:
        return Plan("charge_now", "Battery is below the Minimum Charge Reserve.", target)
    return Plan("wait", reason, target)
