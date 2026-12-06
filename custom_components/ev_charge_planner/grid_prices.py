"""Normalize published final grid prices without depending on Home Assistant."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from math import isfinite


@dataclass(frozen=True)
class GridPriceSlot:
    start: datetime
    end: datetime
    price_dkk_per_kwh: float | None


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(UTC) if stamp.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _price(value):
    if type(value) not in (int, float):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if isfinite(number) else None


def grid_price_slots(records):
    """Preserve published UTC intervals; treat invalid prices and overlaps as unknown."""
    slots = []
    for row in records:
        if not isinstance(row, Mapping):
            continue
        start = _timestamp(row.get("start"))
        end = _timestamp(row.get("end"))
        if start is not None and end is not None and start < end:
            slots.append(GridPriceSlot(start, end, _price(row.get("price"))))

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


def preview_price_window(slots, now, ceiling):
    """Find the earliest cheapest eligible interval and its contiguous equal-price tail."""
    eligible = [
        slot for slot in slots if slot.end > now and slot.price_dkk_per_kwh is not None
        and (ceiling is None or slot.price_dkk_per_kwh <= ceiling)
    ]
    if not eligible:
        return None
    first = min(eligible, key=lambda slot: (slot.price_dkk_per_kwh, slot.start))
    end = first.end
    for slot in eligible:
        if slot.start == end and slot.price_dkk_per_kwh == first.price_dkk_per_kwh:
            end = slot.end
    return replace(first, end=end)
