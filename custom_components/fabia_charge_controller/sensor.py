"""Publish hypothetical charging decisions as a Home Assistant sensor."""

from datetime import timedelta

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_HOME,
    STATE_NOT_HOME,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import callback
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_state_report_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from .planner import Observations, ReservePolicy, SolarPolicy, plan_reserve

POWER_MAX_AGE = timedelta(seconds=60)


async def async_setup_entry(hass, entry, async_add_entities):
    """Add the shadow decision sensor."""
    async_add_entities([FabiaDecisionSensor(entry.data)])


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
        self._previous = None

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
        self._refresh()

    @callback
    def _input_changed(self, event):
        if event.data["entity_id"] in (self._grid_power, self._charger_power):
            old_report = event.data.get("old_last_reported")
            if old_report is None and (old_state := event.data.get("old_state")) is not None:
                old_report = old_state.last_reported
            if old_report is None or event.time_fired - old_report > POWER_MAX_AGE:
                self._previous = None
        self._replan(event)

    @callback
    def _replan(self, _):
        self._refresh()
        self.async_write_ha_state()

    def _read_state(self, entity_id):
        state = self.hass.states.get(entity_id)
        return state.state if state else None

    def _read_power(self, entity_id, now):
        state = self.hass.states.get(entity_id)
        if state is None or not timedelta(0) <= now - state.last_reported <= POWER_MAX_AGE:
            return None
        scale = {"W": 1, "kW": 1000}.get(state.attributes.get(ATTR_UNIT_OF_MEASUREMENT))
        if scale is None:
            return None
        try:
            return float(state.state) * scale
        except ValueError:
            return None

    def _refresh(self):
        now = dt_util.utcnow()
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
