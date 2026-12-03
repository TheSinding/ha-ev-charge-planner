"""Select Fabia's three existing Home Assistant entities."""

from homeassistant.config_entries import ConfigFlow
from homeassistant.helpers.selector import EntitySelector, EntitySelectorConfig
import voluptuous as vol

from . import DOMAIN


class FabiaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Configure a single controller for Fabia."""

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="already_configured")
        if user_input is not None:
            return self.async_create_entry(title="Fabia", data=user_input)
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required("battery"): EntitySelector(
                        EntitySelectorConfig(domain="sensor")
                    ),
                    vol.Required("at_home"): EntitySelector(
                        EntitySelectorConfig(domain=["binary_sensor", "device_tracker"])
                    ),
                    vol.Required("plugged_in"): EntitySelector(
                        EntitySelectorConfig(domain="binary_sensor")
                    ),
                }
            ),
        )
