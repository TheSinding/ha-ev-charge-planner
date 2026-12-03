"""Configure read-only sources for Fabia's shadow decisions."""

from math import isfinite

from homeassistant.config_entries import ConfigFlow, OptionsFlowWithReload
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
)
import voluptuous as vol

from . import CURRENT_CAP_KEYS, CURRENT_ENTITY_KEYS, DOMAIN


class FabiaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Configure a single controller for Fabia."""

    @staticmethod
    def async_get_options_flow(config_entry):
        return FabiaDepartureOptions()

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="already_configured")
        errors = {}
        if user_input is not None:
            power_keys = ("grid_power", "charger_power")
            calibration_keys = ("minimum_surplus_w", "wall_kwh_per_percent")
            solar_keys = set(power_keys + calibration_keys)
            if (solar_keys - {"charger_power"}).intersection(user_input):
                if not solar_keys.issubset(user_input):
                    errors["base"] = "incomplete_solar_configuration"
                elif user_input["grid_power"] == user_input["charger_power"]:
                    errors["base"] = "same_power_sensor"
                elif not all(
                    isfinite(user_input[key]) and user_input[key] > 0 for key in calibration_keys
                ):
                    errors["base"] = "invalid_solar_calibration"
            current_keys = set(CURRENT_ENTITY_KEYS + CURRENT_CAP_KEYS)
            if not errors and current_keys.intersection(user_input):
                if not current_keys.issubset(user_input):
                    errors["base"] = "incomplete_current_configuration"
                elif len({user_input[key] for key in CURRENT_ENTITY_KEYS}) != len(CURRENT_ENTITY_KEYS):
                    errors["base"] = "duplicate_current_sensor"
                elif not all(
                    isfinite(user_input[key]) and user_input[key] > 0 for key in CURRENT_CAP_KEYS
                ):
                    errors["base"] = "invalid_current_caps"
            if not errors:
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
                    **{
                        vol.Optional(key): EntitySelector(EntitySelectorConfig(domain="sensor"))
                        for key in CURRENT_ENTITY_KEYS
                    },
                    **{
                        vol.Optional(key): NumberSelector(
                            NumberSelectorConfig(unit_of_measurement=unit, step="any")
                        )
                        for key, unit in zip(CURRENT_CAP_KEYS, ("A", "A", "V"), strict=True)
                    },
                }
            ),
        )


class FabiaDepartureOptions(OptionsFlowWithReload):
    """Set explicit timing assumptions without enabling any charger commands."""

    async def async_step_init(self, user_input=None):
        errors = {}
        fields = {
            "departure_wall_kwh_per_percent": ("kWh/%", 0.001, 10),
            "departure_conservative_kw": ("kW", 0.01, 100),
            "departure_finish_allowance_minutes": ("min", 0, 1440),
        }
        if user_input is not None:
            if all(low <= user_input[key] <= high for key, (_, low, high) in fields.items()):
                return self.async_create_entry(data={**self.config_entry.options, **user_input})
            errors["base"] = "invalid_departure_timing"
        return self.async_show_form(
            step_id="init",
            errors=errors,
            data_schema=self.add_suggested_values_to_schema(vol.Schema({
                vol.Required(key): NumberSelector(NumberSelectorConfig(
                    unit_of_measurement=unit, min=low, max=high, step="any",
                )) for key, (unit, low, high) in fields.items()
            }), self.config_entry.options),
        )
