"""Configure read-only sources for Fabia's shadow decisions."""

from math import isfinite

from homeassistant.config_entries import ConfigFlow, OptionsFlowWithReload
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
)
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
        errors = {}
        if user_input is not None:
            power_keys = ("grid_power", "charger_power")
            calibration_keys = ("minimum_surplus_w", "wall_kwh_per_percent")
            solar_keys = set(power_keys + calibration_keys)
            if not solar_keys.intersection(user_input):
                return self.async_create_entry(title="Fabia", data=user_input)
            if not solar_keys.issubset(user_input):
                errors["base"] = "incomplete_solar_configuration"
            elif user_input["grid_power"] == user_input["charger_power"]:
                errors["base"] = "same_power_sensor"
            elif not all(
                isfinite(user_input[key]) and user_input[key] > 0 for key in calibration_keys
            ):
                errors["base"] = "invalid_solar_calibration"
            else:
                return self.async_create_entry(title="Fabia", data=user_input)
        return self.async_show_form(
            step_id="user",
            errors=errors,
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
                    vol.Optional("grid_power"): EntitySelector(
                        EntitySelectorConfig(domain="sensor")
                    ),
                    vol.Optional("charger_power"): EntitySelector(
                        EntitySelectorConfig(domain="sensor")
                    ),
                    vol.Optional("minimum_surplus_w"): NumberSelector(
                        NumberSelectorConfig(unit_of_measurement="W", step="any")
                    ),
                    vol.Optional("wall_kwh_per_percent"): NumberSelector(
                        NumberSelectorConfig(unit_of_measurement="kWh/%", step="any")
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
        fields = {vol.Optional("price_ceiling_dkk_per_kwh"): vol.Coerce(float)}
        if "wall_kwh_per_percent" not in self.config_entry.data:
            fields[vol.Optional("wall_kwh_per_percent")] = vol.Coerce(float)
        schema = vol.Schema(fields)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                schema, self.config_entry.options if user_input is None else user_input
            ),
            errors=errors,
        )
