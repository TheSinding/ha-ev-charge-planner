"""Publish the configured sensor's upcoming final grid prices."""

from datetime import UTC, datetime, time, timedelta

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import callback
from homeassistant.helpers.event import async_track_point_in_utc_time, async_track_state_change_event
from homeassistant.util import dt as dt_util

from .grid_prices import grid_price_slots, preview_price_window


def _bounds(start, end):
    return {"start": start.isoformat(), "end": end.isoformat()}


def _priced_bounds(slot):
    return {**_bounds(slot.start, slot.end), "price_dkk_per_kwh": slot.price_dkk_per_kwh}


class GridPriceSensor(SensorEntity):
    """Share one normalized snapshot with the planners and sidebar."""

    _attr_name = "EV Charge Planner Grid Prices"
    _attr_unique_id = "ev_charge_planner_grid_prices"
    _attr_should_poll = False
    _unrecorded_attributes = frozenset({"slots", "gaps", "coverage_window"})

    def __init__(self, source, ceiling):
        self._source = source
        self._ceiling = ceiling
        self._source_state = None
        self._cancel_refresh = None
        self.slots = []
        self.coverage_end = None
        self.on_prices_updated = None

    @property
    def source_is_current(self):
        return self._source is None or self.hass.states.get(self._source) is self._source_state

    async def async_added_to_hass(self):
        if self._source == self.entity_id:
            self._source = None
        if self._source:
            self.async_on_remove(async_track_state_change_event(self.hass, self._source, self._refresh))
        self.async_on_remove(self._cancel_timer)
        self._refresh()

    @callback
    def _cancel_timer(self):
        if self._cancel_refresh is not None:
            self._cancel_refresh()
            self._cancel_refresh = None

    @callback
    def _elapsed(self, _):
        self._cancel_refresh = None
        self._refresh()

    @callback
    def _refresh(self, _=None):
        now = dt_util.utcnow()
        local_now = dt_util.as_local(now)
        tomorrow = local_now.date() + timedelta(days=1)
        midnight = datetime.combine(tomorrow, time.min, local_now.tzinfo).astimezone(UTC)
        boundary = datetime.combine(tomorrow + timedelta(days=1), time.min, local_now.tzinfo).astimezone(UTC)
        self._source_state = self.hass.states.get(self._source) if self._source else None
        records = []
        if self._source_state and self._source_state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            for day in ("today", "tomorrow"):
                rows = self._source_state.attributes.get(day)
                if isinstance(rows, (list, tuple)):
                    records.extend(rows)
        self.slots = [slot for slot in grid_price_slots(records) if slot.end > now]
        if self.slots:
            boundary = max(boundary, self.slots[-1].end)
        self.coverage_end = boundary
        gaps = []
        covered_until = now
        known_slots = 0
        for slot in self.slots:
            if slot.price_dkk_per_kwh is None:
                continue
            known_slots += 1
            if covered_until < slot.start:
                gaps.append(_bounds(covered_until, slot.start))
            covered_until = slot.end
        if covered_until < boundary:
            gaps.append(_bounds(covered_until, boundary))
        preview = preview_price_window(self.slots, now, self._ceiling)
        self._attr_native_value = known_slots
        self._attr_extra_state_attributes = {
            "mode": "shadow",
            "coverage_window": _bounds(now, boundary),
            "gaps": gaps,
            "slots": [_priced_bounds(slot) for slot in self.slots],
            "routine_price_ceiling_dkk_per_kwh": self._ceiling,
            "preview_window": _priced_bounds(preview) if preview else None,
        }
        self._cancel_timer()
        wake = min(midnight, self.slots[0].end) if self.slots else midnight
        self._cancel_refresh = async_track_point_in_utc_time(self.hass, self._elapsed, wake)
        self.async_write_ha_state()
        if self.on_prices_updated is not None:
            self.on_prices_updated()
