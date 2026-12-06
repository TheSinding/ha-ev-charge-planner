"""Configure read-only sources for EV charging decisions."""

from math import isfinite

from homeassistant.config_entries import ConfigFlow, OptionsFlowWithReload
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
)
import voluptuous as vol

from . import CURRENT_CAP_KEYS, CURRENT_ENTITY_KEYS, DOMAIN
from .writer import ActiveWriter

POWER_KEYS = ("grid_power", "charger_power")
SOLAR_CALIBRATION_KEYS = ("minimum_surplus_w", "solar_wall_kwh_per_percent")
DEPARTURE_FIELDS = {
    "departure_wall_kwh_per_percent": ("kWh/%", 0.001, 10),
    "departure_conservative_kw": ("kW", 0.01, 100),
    "departure_finish_allowance_minutes": ("min", 0, 1440),
}


def _entity(domain="sensor"):
    return EntitySelector(EntitySelectorConfig(domain=domain))


def _positive(values, keys):
    return all(isfinite(values[key]) and values[key] > 0 for key in keys)


class EVChargePlannerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Configure a single EV Charge Planner."""

    VERSION = 2

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return EVChargePlannerOptionsFlow()

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="already_configured")
        if user_input is not None:
            return self.async_create_entry(title="EV Charge Planner", data=user_input)
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required("battery"): _entity(),
                vol.Required("at_home"): _entity(["binary_sensor", "device_tracker"]),
                vol.Required("plugged_in"): _entity("binary_sensor"),
                vol.Required("price_sensor"): _entity(),
            }),
        )


class EVChargePlannerOptionsFlow(OptionsFlowWithReload):
    """Edit price, power and current inputs without granting write authority."""

    async def async_step_init(self, user_input=None):
        fields = {
            vol.Required("price_sensor"): _entity(),
            vol.Optional("price_ceiling_dkk_per_kwh"): vol.Coerce(float),
            vol.Optional("wall_kwh_per_percent"): vol.Coerce(float),
            **{vol.Optional(key): _entity() for key in (*POWER_KEYS, *CURRENT_ENTITY_KEYS)},
            **{
                vol.Optional(key): NumberSelector(NumberSelectorConfig(unit_of_measurement=unit, step="any"))
                for key, unit in zip((*SOLAR_CALIBRATION_KEYS, *CURRENT_CAP_KEYS), ("W", "kWh/%", "A", "A", "V"), strict=True)
            },
            **{
                vol.Optional(key): NumberSelector(NumberSelectorConfig(
                    unit_of_measurement=unit, min=low, max=high, step="any",
                )) for key, (unit, low, high) in DEPARTURE_FIELDS.items()
            },
        }
        errors = {}
        if user_input is not None:
            source = er.async_get(self.hass).async_get(user_input["price_sensor"])
            if source and source.config_entry_id == self.config_entry.entry_id:
                errors["price_sensor"] = "invalid_price_source"
            if DEPARTURE_FIELDS.keys() & user_input.keys() and not all(
                key in user_input and low <= user_input[key] <= high
                for key, (_, low, high) in DEPARTURE_FIELDS.items()
            ):
                errors["base"] = "invalid_departure_timing"
            solar_keys = set(POWER_KEYS + SOLAR_CALIBRATION_KEYS)
            if (solar_keys - {"charger_power"}).intersection(user_input):
                if not solar_keys.issubset(user_input):
                    errors["base"] = "incomplete_solar_configuration"
                elif user_input["grid_power"] == user_input["charger_power"]:
                    errors["base"] = "same_power_sensor"
                elif not _positive(user_input, SOLAR_CALIBRATION_KEYS):
                    errors["base"] = "invalid_solar_calibration"
            current_keys = set(CURRENT_ENTITY_KEYS + CURRENT_CAP_KEYS)
            if not errors and current_keys.intersection(user_input):
                if not current_keys.issubset(user_input):
                    errors["base"] = "incomplete_current_configuration"
                elif len({user_input[key] for key in CURRENT_ENTITY_KEYS}) != len(CURRENT_ENTITY_KEYS):
                    errors["base"] = "duplicate_current_sensor"
                elif not _positive(user_input, CURRENT_CAP_KEYS):
                    errors["base"] = "invalid_current_caps"
            if (
                not errors
                and current_keys.issubset(user_input) != current_keys.issubset(self.config_entry.options)
                and ActiveWriter.from_config(self.config_entry.options.get("writer")) is not None
            ):
                # Preserve the binding without letting this form suspend or activate it.
                errors["base"] = "writer_requires_current_configuration"
            for key in ("price_ceiling_dkk_per_kwh", "wall_kwh_per_percent"):
                if key in user_input:
                    value = user_input[key]
                    if not isfinite(value) or (key == "wall_kwh_per_percent" and value <= 0):
                        errors[key] = "invalid_number"
            if not errors:
                # Preserve private bindings and other settings this form does not own.
                editable = {field.schema for field in fields}
                retained = {k: v for k, v in self.config_entry.options.items() if k not in editable}
                return self.async_create_entry(data={**retained, **user_input})

        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(fields),
                {**self.config_entry.data, **self.config_entry.options} if user_input is None else user_input,
            ),
            errors=errors,
        )
