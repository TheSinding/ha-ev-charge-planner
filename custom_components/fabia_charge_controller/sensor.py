"""Publish the hypothetical charge decision and upcoming grid prices."""

from datetime import timedelta

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import STATE_HOME, STATE_NOT_HOME, STATE_OFF, STATE_ON
from homeassistant.core import callback
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
)
from homeassistant.util import dt as dt_util

from .grid_price_sensor import FabiaGridPriceSensor
from .planner import Observations, RoutineGridPlan, RoutineGridPolicy, plan_routine_grid

SCAN_INTERVAL = timedelta(minutes=15)


async def async_setup_entry(hass, entry, async_add_entities):
    """Add the shadow decision and grid price sensors."""
    prices = FabiaGridPriceSensor()
    async_add_entities([FabiaDecisionSensor(entry.data, entry.options, prices)])
    async_add_entities([prices], update_before_add=True)


class FabiaDecisionSensor(SensorEntity):
    """Replan from HA state without issuing any service calls."""

    _attr_name = "Fabia Charge Decision"
    _attr_unique_id = "fabia_charge_decision"
    _attr_should_poll = False

    def __init__(self, entity_ids, options, prices):
        self._prices = prices
        self._routine_policy = RoutineGridPolicy(
            options.get("price_ceiling_dkk_per_kwh"), options.get("wall_kwh_per_percent")
        )
        self._cancel_window_update = None
        self._battery = entity_ids["battery"]
        self._location = entity_ids["at_home"]
        self._plug = entity_ids["plugged_in"]

    async def async_added_to_hass(self):
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, [self._battery, self._location, self._plug], self._state_changed
            )
        )
        self._prices.on_prices_updated = self._state_changed
        self.async_on_remove(self._remove_price_updates)
        self._refresh()

    @callback
    def _remove_price_updates(self):
        self._prices.on_prices_updated = None
        if self._cancel_window_update is not None:
            self._cancel_window_update()

    @callback
    def _state_changed(self, event=None):
        self._refresh()
        self.async_write_ha_state()

    def _read_state(self, entity_id):
        state = self.hass.states.get(entity_id)
        return state.state if state else None

    def _refresh(self):
        try:
            battery = float(self._read_state(self._battery))
        except (ValueError, TypeError):
            battery = None

        binary = {STATE_ON: True, STATE_OFF: False}
        location = (
            {STATE_HOME: True, STATE_NOT_HOME: False}
            if self._location.startswith("device_tracker.")
            else binary
        )
        now = dt_util.utcnow()
        plan = plan_routine_grid(
            Observations(
                battery,
                location.get(self._read_state(self._location)),
                binary.get(self._read_state(self._plug)),
            ),
            self._routine_policy,
            now,
            self._prices.slots,
            coverage_end=self._prices.coverage_end,
        )
        self._attr_native_value = f"would_{plan.action}"
        self._attr_extra_state_attributes = {
            "mode": "shadow",
            "hypothetical": plan.hypothetical,
            "reason": plan.reason,
            "target_percent": plan.target_percent,
        }
        if self._cancel_window_update is not None:
            self._cancel_window_update()
            self._cancel_window_update = None
        if isinstance(plan, RoutineGridPlan):
            first = plan.windows[0] if plan.windows else None
            self._attr_extra_state_attributes.update({
                "windows": [
                    {
                        "start": window.start.isoformat(),
                        "end": window.end.isoformat(),
                        "energy_kwh": window.energy_kwh,
                        "price_dkk_per_kwh": window.price_dkk_per_kwh,
                    }
                    for window in plan.windows
                ],
                "estimated_energy_needed_kwh": plan.estimated_energy_needed_kwh,
                "estimated_priced_windows_cost_dkk": plan.estimated_priced_windows_cost_dkk,
                "price_coverage_complete": plan.price_coverage_complete,
                "next_start": first.start.isoformat() if first else None,
                "predicted_finish": plan.predicted_finish.isoformat() if plan.predicted_finish else None,
            })
            if first is not None:
                self._cancel_window_update = async_track_point_in_utc_time(
                    self.hass, self._state_changed, first.start if first.start > now else first.end
                )
