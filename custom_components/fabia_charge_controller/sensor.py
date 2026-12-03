"""Publish the hypothetical reserve decision and upcoming grid prices."""

from datetime import timedelta

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import STATE_HOME, STATE_NOT_HOME, STATE_OFF, STATE_ON
from homeassistant.core import callback
from homeassistant.helpers.event import async_track_state_change_event

from .grid_price_sensor import FabiaGridPriceSensor
from .planner import Observations, ReservePolicy, plan_reserve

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

    async def async_added_to_hass(self):
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, [self._battery, self._location, self._plug], self._state_changed
            )
        )
        self._refresh()

    @callback
    def _state_changed(self, event):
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
        plan = plan_reserve(
            Observations(
                battery,
                location.get(self._read_state(self._location)),
                binary.get(self._read_state(self._plug)),
            ),
            ReservePolicy(),
        )
        self._attr_native_value = f"would_{plan.action}"
        self._attr_extra_state_attributes = {
            "mode": "shadow",
            "hypothetical": plan.hypothetical,
            "reason": plan.reason,
            "target_percent": plan.target_percent,
        }
