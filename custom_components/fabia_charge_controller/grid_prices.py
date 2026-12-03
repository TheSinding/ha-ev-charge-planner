"""Timestamped variable grid costs, independent of Home Assistant."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import isfinite
from zoneinfo import ZoneInfo

COPENHAGEN = ZoneInfo("Europe/Copenhagen")
VARIABLE_RATE_KEYS = ("energinet_system", "energinet_transmission", "ewii_variable")


@dataclass(frozen=True)
class GridPriceSlot:
    start: datetime
    end: datetime
    price_dkk_per_kwh: float | None


def _timestamp(value, *, local=False):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        if local:
            return stamp if stamp.tzinfo is None else None
        return stamp.astimezone(UTC) if stamp.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return number if isfinite(number) else None


def _covering_record(records, start, end, from_key, to_key, *, local=False):
    matching = []
    for record in records:
        if not isinstance(record, dict):
            continue
        lower = _timestamp(record.get(from_key), local=local)
        upper = _timestamp(record.get(to_key), local=local)
        if lower is not None and upper is not None and lower <= end and upper > start:
            matching.append((lower, upper, record))
    if len(matching) == 1:
        lower, upper, record = matching[0]
        if lower <= start and end < upper:
            return record
    return {}


def grid_price_slots(spot_prices, flow_records, variable_rates):
    """Price published DK1 intervals, preserving UTC bounds and unknown costs."""
    slots = []
    for row in spot_prices:
        if not isinstance(row, dict):
            continue
        start = _timestamp(row.get("start"))
        end = _timestamp(row.get("end"))
        if start is None or end is None or start >= end:
            continue
        last = end - timedelta(microseconds=1)
        local_start = start.astimezone(COPENHAGEN).replace(tzinfo=None)
        local_last = last.astimezone(COPENHAGEN).replace(tzinfo=None)
        flow = _covering_record(
            flow_records, local_start, local_last, "ValidFrom", "ValidTo", local=True
        )
        tariff = None
        if (
            local_start.replace(minute=0, second=0, microsecond=0)
            == local_last.replace(minute=0, second=0, microsecond=0)
            and end - start <= timedelta(hours=1)
            and flow.get("ResolutionDuration") == "PT1H"
            and flow.get("VATClass") == "D02"
        ):
            tariff = _number(flow.get(f"Price{local_start.hour + 1}"))
        rates = _covering_record(variable_rates, start, last, "valid_from", "valid_to")
        spot = _number(row.get("price"))
        charges = [tariff, *(_number(rates.get(key)) for key in VARIABLE_RATE_KEYS)]
        total = None
        if spot is not None and all(charge is not None for charge in charges):
            total = _number((spot / 1000 + sum(charges)) * 1.25)
        slots.append(GridPriceSlot(start, end, total))
    slots.sort(key=lambda slot: slot.start)
    unambiguous = []
    previous_end = None
    for index, slot in enumerate(slots):
        overlaps_previous = previous_end is not None and slot.start < previous_end
        overlaps_next = index + 1 < len(slots) and slots[index + 1].start < slot.end
        if not (overlaps_previous or overlaps_next):
            unambiguous.append(slot)
        previous_end = slot.end if previous_end is None else max(previous_end, slot.end)
    return unambiguous
