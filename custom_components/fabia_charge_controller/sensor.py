"""Publish hypothetical charging decisions and upcoming grid prices."""

from datetime import datetime, timedelta

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_HOME,
    STATE_NOT_HOME,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import State, callback
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
    async_track_state_report_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from .grid_price_sensor import FabiaGridPriceSensor
from .planner import (
    Observations,
    ReservePolicy,
    RoutineGridPlan,
    RoutineGridPolicy,
    SolarPolicy,
    plan_routine_grid,
)

POWER_MAX_AGE = timedelta(seconds=60)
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
        self._grid_power = entity_ids.get("grid_power")
        self._charger_power = entity_ids.get("charger_power")
        solar = (
            SolarPolicy(entity_ids["minimum_surplus_w"], entity_ids["wall_kwh_per_percent"])
            if self._grid_power and self._charger_power
            else None
        )
        self._policy = ReservePolicy(solar=solar)
        self._previous = None
        self._input_states: dict[str, tuple[State, datetime]] = {}

    async def async_added_to_hass(self):
        inputs = [self._battery, self._location, self._plug]
        if self._policy.solar is not None:
            power_inputs = [self._grid_power, self._charger_power]
            inputs.extend(power_inputs)
            self.async_on_remove(
                async_track_state_report_event(self.hass, power_inputs, self._input_changed)
            )
            self.async_on_remove(
                async_track_time_interval(self.hass, self._replan, timedelta(seconds=15))
            )
        self.async_on_remove(async_track_state_change_event(self.hass, inputs, self._input_changed))
        for entity_id in inputs:
            if (state := self.hass.states.get(entity_id)) is not None:
                self._input_states[entity_id] = (state, state.last_reported)
        self._prices.on_prices_updated = self._price_changed
        self.async_on_remove(self._remove_price_updates)
        self._refresh(dt_util.utcnow())

    @callback
    def _remove_price_updates(self):
        self._prices.on_prices_updated = None
        if self._cancel_window_update is not None:
            self._cancel_window_update()

    @callback
    def _price_changed(self, _scheduled_at=None):
        self._replan(dt_util.utcnow())

    @callback
    def _input_changed(self, event):
        entity_id = event.data["entity_id"]
        now = event.time_fired
        if entity_id in (self._grid_power, self._charger_power):
            previous = self._input_states.get(entity_id)
            if previous is None or now - previous[1] > POWER_MAX_AGE:
                self._previous = None

        # HA schedules these callbacks and can advance the state machine before
        # they run. Keep each event's state and report time in delivery order.
        if (state := event.data["new_state"]) is None:
            self._input_states.pop(entity_id, None)
        else:
            self._input_states[entity_id] = (state, now)
        self._replan(now)

    @callback
    def _replan(self, now):
        self._refresh(now)
        self.async_write_ha_state()

    def _read_state(self, entity_id):
        sample = self._input_states.get(entity_id)
        return sample[0].state if sample else None

    def _read_power(self, entity_id, now):
        sample = self._input_states.get(entity_id)
        if sample is None:
            return None
        state, reported_at = sample
        if not timedelta(0) <= now - reported_at <= POWER_MAX_AGE:
            return None
        scale = {"W": 1, "kW": 1000}.get(state.attributes.get(ATTR_UNIT_OF_MEASUREMENT))
        if scale is None:
            return None
        try:
            return float(state.state) * scale
        except ValueError:
            return None

    def _refresh(self, now):
        solar_enabled = self._policy.solar is not None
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
        plan = plan_routine_grid(
            Observations(
                battery,
                location.get(self._read_state(self._location)),
                binary.get(self._read_state(self._plug)),
                self._read_power(self._grid_power, now) if solar_enabled else None,
                self._read_power(self._charger_power, now) if solar_enabled else None,
            ),
            self._routine_policy,
            now,
            self._prices.slots,
            coverage_end=self._prices.coverage_end,
            reserve_policy=self._policy,
            previous=self._previous,
        )
        self._previous = plan
        self._attr_native_value = f"would_{plan.action}"
        self._attr_extra_state_attributes = {
            "mode": "shadow",
            "hypothetical": plan.hypothetical,
            "reason": plan.reason,
            "target_percent": plan.target_percent,
        }
        if solar_enabled:
            self._attr_extra_state_attributes.update(
                solar_surplus_w=plan.solar_surplus_w,
                remaining_wall_kwh=plan.remaining_wall_kwh,
            )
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
                    self.hass, self._price_changed, first.start if first.start > now else first.end
                )
