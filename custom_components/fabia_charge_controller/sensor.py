"""Publish hypothetical charging decisions and upcoming grid prices."""

from dataclasses import replace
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
    async_track_state_change_event,
    async_track_state_report_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from . import CURRENT_CAP_KEYS, CURRENT_ENTITY_KEYS
from .current import CurrentCaps, CurrentObservations, decide_current
from .grid_price_sensor import FabiaGridPriceSensor
from .planner import Observations, ReservePolicy, SolarPolicy, plan_reserve

METER_MAX_AGE = timedelta(seconds=60)
SCAN_INTERVAL = timedelta(minutes=15)


async def async_setup_entry(hass, entry, async_add_entities):
    """Add the shadow decision and grid price sensors."""
    async_add_entities([FabiaDecisionSensor(entry.data)])
    async_add_entities([FabiaGridPriceSensor()], update_before_add=True)


class FabiaDecisionSensor(SensorEntity):
    """Replan from HA state without issuing any service calls."""

    _attr_name = "Fabia Charge Decision"
    _attr_unique_id = "fabia_charge_decision"
    _attr_should_poll = False

    def __init__(self, entity_ids):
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
        self._power_inputs = (self._grid_power, self._charger_power) if solar else ()
        self._current_inputs = (
            tuple(entity_ids[key] for key in CURRENT_ENTITY_KEYS)
            if "charger_current" in entity_ids else ()
        )
        self._current_caps = (
            CurrentCaps(*(entity_ids[key] for key in CURRENT_CAP_KEYS))
            if self._current_inputs else None
        )
        self._previous = None
        self._previous_current = None
        self._input_states: dict[str, tuple[State, datetime]] = {}

    async def async_added_to_hass(self):
        inputs = [self._battery, self._location, self._plug]
        meter_inputs = [*self._power_inputs, *self._current_inputs]
        if meter_inputs:
            inputs.extend(meter_inputs)
            self.async_on_remove(
                async_track_state_report_event(self.hass, meter_inputs, self._input_changed)
            )
            self.async_on_remove(
                async_track_time_interval(self.hass, self._replan, timedelta(seconds=15))
            )
        self.async_on_remove(async_track_state_change_event(self.hass, inputs, self._input_changed))
        for entity_id in inputs:
            if (state := self.hass.states.get(entity_id)) is not None:
                self._input_states[entity_id] = (state, state.last_reported)
        self._refresh(dt_util.utcnow())

    @callback
    def _input_changed(self, event):
        entity_id = event.data["entity_id"]
        now = event.time_fired
        previous = self._input_states.get(entity_id)
        if previous is None or now - previous[1] > METER_MAX_AGE:
            if entity_id in self._power_inputs:
                self._previous = None
            if entity_id in self._current_inputs and self._previous_current is not None:
                self._previous_current = replace(self._previous_current, recovery_since=None)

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

    def _fresh_state(self, entity_id, now):
        sample = self._input_states.get(entity_id)
        if sample and timedelta(0) <= now - sample[1] <= METER_MAX_AGE:
            return sample[0]
        return None

    def _read_power(self, entity_id, now):
        if (state := self._fresh_state(entity_id, now)) is None:
            return None
        scale = {"W": 1, "kW": 1000}.get(state.attributes.get(ATTR_UNIT_OF_MEASUREMENT))
        if scale is None:
            return None
        try:
            return float(state.state) * scale
        except ValueError:
            return None

    @staticmethod
    def _amps(state):
        if state and state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "A":
            try:
                return float(state.state)
            except ValueError:
                pass
        return None

    def _read_current(self, now):
        l1, l2, l3, charger = (self._fresh_state(key, now) for key in self._current_inputs)
        draw = charger.attributes.get("phase_draw_a") if charger else None
        if not (
            isinstance(draw, (list, tuple)) and len(draw) == 3
            and all(value is None or type(value) in (int, float) for value in draw)
        ):
            draw = None
        return CurrentObservations(
            (self._amps(l1), self._amps(l2), self._amps(l3)), draw, self._amps(charger)
        )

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
        plan = plan_reserve(
            Observations(
                battery,
                location.get(self._read_state(self._location)),
                binary.get(self._read_state(self._plug)),
                self._read_power(self._grid_power, now) if solar_enabled else None,
                self._read_power(self._charger_power, now) if solar_enabled else None,
            ),
            self._policy,
            now=now.timestamp(),
            previous=self._previous,
        )
        self._previous = plan
        action = plan.action
        if self._current_caps is not None:
            current = decide_current(
                plan, self._read_current(now), self._current_caps,
                now=now.timestamp(), previous=self._previous_current,
            )
            self._previous_current = current
            action = current.action
            if plan.action == "charge_solar" and action == "pause":
                self._previous = None  # Requalify Solar Surplus before another start.

        self._attr_native_value = f"would_{action}"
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
        if self._previous_current is not None:
            self._attr_extra_state_attributes.update(
                requested_current_a=self._previous_current.requested_current_a,
                applied_current_a=self._previous_current.applied_current_a,
                current_binding_constraint=self._previous_current.binding_constraint,
            )
