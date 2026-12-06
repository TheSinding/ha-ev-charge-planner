"""Expose the shadow Manual Override without controlling the charger."""

from homeassistant.components.select import SelectEntity
from homeassistant.const import STATE_OFF
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.restore_state import RestoreEntity

from . import MANUAL_OVERRIDE_CHANGED
from .planner import ManualOverride


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([ManualOverrideSelect(entry)])


class ManualOverrideSelect(SelectEntity, RestoreEntity):
    _attr_name = "EV Charge Planner Manual Override"
    _attr_unique_id = "ev_charge_planner_manual_override"
    _attr_options = [mode.value for mode in ManualOverride]
    _attr_should_poll = False

    def __init__(self, entry):
        self._entry = entry
        self._plug = entry.data["plugged_in"]

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        previous = await self.async_get_last_state()
        await self.async_select_option(
            previous.state if previous and previous.state in self.options else ManualOverride.AUTOMATIC
        )
        self.async_on_remove(
            async_track_state_change_event(self.hass, self._plug, self._plug_changed)
        )

    async def async_select_option(self, option):
        mode = ManualOverride(option)
        plug = self.hass.states.get(self._plug)
        if mode == ManualOverride.PAUSE and plug is not None and plug.state == STATE_OFF:
            mode = ManualOverride.AUTOMATIC
        self._set_mode(mode)

    @callback
    def _plug_changed(self, event):
        state = event.data["new_state"]
        if state and state.state == STATE_OFF and self.current_option == ManualOverride.PAUSE:
            self._set_mode(ManualOverride.AUTOMATIC)

    @callback
    def _set_mode(self, mode):
        self._attr_current_option = mode.value
        self._entry.runtime_data = mode
        self.async_write_ha_state()
        async_dispatcher_send(self.hass, MANUAL_OVERRIDE_CHANGED)
