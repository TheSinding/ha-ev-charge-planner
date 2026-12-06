"""Publish the configured sensor's upcoming final grid prices."""

from datetime import UTC, datetime, time, timedelta

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.event import async_track_point_in_utc_time, async_track_state_change_event
from homeassistant.util import dt as dt_util

from . import DOMAIN, price_source
from .grid_prices import grid_price_slots, preview_price_window

PRICES_UPDATED = f"{DOMAIN}_prices_updated"


def _bounds(start, end):
    return {"start": start.isoformat(), "end": end.isoformat()}


def _priced_bounds(slot):
    return {**_bounds(slot.start, slot.end), "price_dkk_per_kwh": slot.price_dkk_per_kwh}


class GridPriceFeed:
    """Own the normalized snapshot for the entry, even with no display entity."""

    def __init__(self, hass, entry):
        self.hass = hass
        self._source = price_source(entry)
        self._ceiling = entry.options.get("price_ceiling_dkk_per_kwh")
        self._cancel_refresh = None
        if self._source:
            entry.async_on_unload(async_track_state_change_event(hass, self._source, self._source_changed))
        entry.async_on_unload(self._cancel_timer)
        self._refresh()

    def _read_source(self):
        if self._source is None:
            return None
        # Setup can select an unpublished ID that later belongs to a planner output.
        source = er.async_get(self.hass).async_get(self._source)
        if source is not None and source.platform == DOMAIN:
            return None
        return self.hass.states.get(self._source)

    @property
    def source_is_current(self):
        return self._read_source() is self._source_state

    @callback
    def _source_changed(self, _):
        if not self.source_is_current:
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
    def _refresh(self):
        now = dt_util.utcnow()
        local_now = dt_util.as_local(now)
        tomorrow = local_now.date() + timedelta(days=1)
        midnight = datetime.combine(tomorrow, time.min, local_now.tzinfo).astimezone(UTC)
        boundary = datetime.combine(tomorrow + timedelta(days=1), time.min, local_now.tzinfo).astimezone(UTC)
        self._source_state = self._read_source()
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
        self.known_slots = known_slots
        self.attributes = {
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
        async_dispatcher_send(self.hass, PRICES_UPDATED)


class GridPriceSensor(SensorEntity):
    """Display upcoming prices without owning their ingestion or refresh."""

    _attr_name = "EV Charge Planner Grid Prices"
    _attr_unique_id = "ev_charge_planner_grid_prices"
    _attr_should_poll = False
    _unrecorded_attributes = frozenset({"slots", "gaps", "coverage_window"})

    def __init__(self, feed):
        self._feed = feed

    @property
    def native_value(self):
        return self._feed.known_slots

    @property
    def extra_state_attributes(self):
        return self._feed.attributes

    async def async_added_to_hass(self):
        self.async_on_remove(async_dispatcher_connect(self.hass, PRICES_UPDATED, self.async_write_ha_state))
