"""Select Fabia's three existing Home Assistant entities."""

from math import isfinite

from homeassistant.config_entries import ConfigFlow, OptionsFlowWithReload
from homeassistant.core import callback
from homeassistant.helpers.selector import EntitySelector, EntitySelectorConfig
import voluptuous as vol

from . import DOMAIN


class FabiaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Configure a single controller for Fabia."""

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return FabiaOptionsFlow()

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


class FabiaOptionsFlow(OptionsFlowWithReload):
    """Edit optional routine-grid policy without changing charger settings."""

    async def async_step_init(self, user_input=None):
        errors = {}
        if user_input is not None:
            for key, value in user_input.items():
                if not isfinite(value) or (key == "wall_kwh_per_percent" and value <= 0):
                    errors[key] = "invalid_number"
            if not errors:
                return self.async_create_entry(data=user_input)
        schema = vol.Schema({
            vol.Optional("price_ceiling_dkk_per_kwh"): vol.Coerce(float),
            vol.Optional("wall_kwh_per_percent"): vol.Coerce(float),
        })
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                schema, self.config_entry.options if user_input is None else user_input
            ),
            errors=errors,
        )
