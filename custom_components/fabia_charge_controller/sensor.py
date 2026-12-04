"""Publish charging decisions and upcoming grid prices; default to shadow."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from math import isfinite

from homeassistant.components import persistent_notification
from homeassistant.components.sensor import SensorEntity
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_HOME,
    STATE_NOT_HOME,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import State, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
    async_track_state_report_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from . import CURRENT_CAP_KEYS, CURRENT_ENTITY_KEYS, MANUAL_OVERRIDE_CHANGED
from .current import MIN_CURRENT_A, CurrentCaps, CurrentObservations, decide_current
from .departure import DepartureRequest, DepartureTiming, plan_departure
from .grid_price_sensor import FabiaGridPriceSensor
from .grid_prices import GridPriceSlot
from .planner import (
    ManualOverride,
    Observations,
    ReservePolicy,
    RoutineGridPlan,
    RoutineGridPolicy,
    SolarPolicy,
    plan_reserve,
    plan_routine_grid,
)
from .writer import ActiveWriter

FULL_BY = "input_datetime.fabia_full_by"
GRID_PRICES = "sensor.fabia_grid_prices"
PAUSE_WARNING = "fabia_pause_deadline_infeasible"
METER_MAX_AGE = timedelta(seconds=60)
SCAN_INTERVAL = timedelta(minutes=15)

SAFETY_PAUSE_REASONS = {
    "unverified_current": "Current telemetry is unverified.",
    "unverified_solar_surplus": "Solar Surplus is unverified.",
    "solar_surplus": "Solar Surplus cannot support the 6 A minimum.",
    "recovery_headroom": "House phase current is too high to resume charging.",
    "equipment_cap": "The equipment cap is below the 6 A minimum.",
    "vehicle_cap": "The vehicle cap is below the 6 A minimum.",
}


async def async_setup_entry(hass, entry, async_add_entities):
    """Add the shadow decision and grid price sensors."""
    prices = FabiaGridPriceSensor()
    async_add_entities([FabiaDecisionSensor(entry, prices)])
    async_add_entities([prices], update_before_add=True)


class FabiaDecisionSensor(SensorEntity):
    """Replan from HA state; only an explicitly bound writer can actuate."""

    _attr_name = "Fabia Charge Decision"
    _attr_unique_id = "fabia_charge_decision"
    _attr_should_poll = False

    def __init__(self, entry, prices):
        self._entry = entry
        entity_ids, options = entry.data, entry.options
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
        self._power_inputs = tuple(key for key in (self._grid_power, self._charger_power) if key)
        self._current_inputs = (
            tuple(entity_ids[key] for key in CURRENT_ENTITY_KEYS)
            if "charger_current" in entity_ids else ()
        )
        self._current_caps = (
            CurrentCaps(*(entity_ids[key] for key in CURRENT_CAP_KEYS))
            if self._current_inputs else None
        )
        self._writer = (
            ActiveWriter.from_config(options.get("writer")) if self._current_caps else None
        )
        self._previous = None
        self._previous_current = None
        self._departure_timer = None
        self._warned_deadline = None
        self._departure_timing = (
            DepartureTiming(
                options["departure_wall_kwh_per_percent"],
                options["departure_conservative_kw"],
                timedelta(minutes=options["departure_finish_allowance_minutes"]),
            ) if "departure_wall_kwh_per_percent" in options else None
        )
        self._input_states: dict[str, tuple[State, datetime]] = {}

    async def async_added_to_hass(self):
        inputs = [self._battery, self._location, self._plug]
        if self._departure_timing is not None:
            inputs.extend((FULL_BY, GRID_PRICES))
            self.async_on_remove(self._cancel_departure_timer)
            self.async_on_remove(self._clear_pause_warning)
        meter_inputs = [*self._power_inputs, *self._current_inputs]
        if self._writer is not None:
            meter_inputs.extend((
                self._battery, self._location, self._plug,
                self._writer.target_sensor, self._writer.session_sensor,
            ))
            inputs = [key for key in inputs if key not in meter_inputs]
            self.async_on_remove(self._writer.cancel)
        if meter_inputs:
            inputs.extend(meter_inputs)
            self.async_on_remove(
                async_track_state_report_event(self.hass, meter_inputs, self._input_changed)
            )
            self.async_on_remove(
                async_track_time_interval(self.hass, self._replan, timedelta(seconds=15))
            )
        self.async_on_remove(async_track_state_change_event(self.hass, inputs, self._input_changed))
        self._inputs = tuple(inputs)
        for entity_id in self._inputs:
            if (state := self.hass.states.get(entity_id)) is not None:
                self._input_states[entity_id] = (state, state.last_reported)
        if self._writer is not None:
            # Cached "on" is evidence to stop, never fresh readback to authorize charging.
            self._writer.was_running = self._read_state(self._writer.session_sensor) == STATE_ON
        self._prices.on_prices_updated = self._decision_changed
        self.async_on_remove(self._remove_price_updates)
        self.async_on_remove(
            async_dispatcher_connect(self.hass, MANUAL_OVERRIDE_CHANGED, self._decision_changed)
        )
        self._refresh(dt_util.utcnow())

    @callback
    def _remove_price_updates(self):
        self._prices.on_prices_updated = None
        if self._cancel_window_update is not None:
            self._cancel_window_update()

    @callback
    def _decision_changed(self, _scheduled_at=None):
        self._replan(dt_util.utcnow())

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
            power = float(state.state) * scale
        except ValueError:
            return None
        return power if isfinite(power) else None

    @staticmethod
    def _amps(state):
        if state and state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) == "A":
            try:
                amps = float(state.state)
                if isfinite(amps) and amps >= 0:
                    return amps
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

    @callback
    def _cancel_departure_timer(self):
        if self._departure_timer is not None:
            self._departure_timer()
            self._departure_timer = None

    @callback
    def _departure_elapsed(self, _):
        self._departure_timer = None
        self._replan(dt_util.utcnow())

    def _plan_full_by(self, observations, now, manual_override):
        self._cancel_departure_timer()
        sample = self._input_states.get(FULL_BY)
        if not sample or sample[0].state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None, {}
        attrs = sample[0].attributes
        if not (attrs.get("has_date") and attrs.get("has_time")):
            return None, {}
        try:
            deadline = datetime.fromtimestamp(attrs["timestamp"], UTC)
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            return None, {}
        if deadline <= now:
            return None, {}

        prices = self._input_states.get(GRID_PRICES)
        slots = (
            [GridPriceSlot(datetime.fromisoformat(row["start"]), datetime.fromisoformat(row["end"]),
                           row["price_dkk_per_kwh"])
             for row in prices[0].attributes.get("slots", ())]
            if prices and prices[0].state not in (STATE_UNAVAILABLE, STATE_UNKNOWN) else []
        )
        plan = plan_departure(
            observations, DepartureRequest(100, deadline), self._departure_timing, now, slots,
            manual_override=manual_override,
        )
        wake = [deadline]
        if plan.latest_safe_start is not None and not plan.deadline_infeasible:
            # Precisely at the latest safe start the deadline is still feasible.
            wake.append(plan.latest_safe_start + timedelta(microseconds=1))
        first = plan.windows[0] if plan.windows else None
        if first:
            wake.append(first.start if first.start > now else first.end)
        self._departure_timer = async_track_point_in_utc_time(
            self.hass, self._departure_elapsed, min(time for time in wake if time > now),
        )
        return plan, {
            "departure_deadline": deadline.isoformat(),
            "latest_safe_start": plan.latest_safe_start.isoformat() if plan.latest_safe_start else None,
            "predicted_finish": plan.predicted_finish.isoformat() if plan.predicted_finish else None,
            "next_start": first.start.isoformat() if first else None,
            "energy_needed_kwh": plan.energy_needed_kwh,
            "planned_grid_kwh": sum(
                (slot.end - slot.start) / timedelta(hours=1) * self._departure_timing.conservative_kw
                for slot in plan.windows
            ) if plan.windows else None,
            "deadline_infeasible": plan.deadline_infeasible,
            "price_coverage_complete": plan.price_coverage_complete,
            "estimated_grid_cost_dkk": plan.estimated_grid_cost_dkk,
            "departure_windows": [
                {"start": slot.start.isoformat(), "end": slot.end.isoformat(),
                 "price_dkk_per_kwh": slot.price_dkk_per_kwh} for slot in plan.windows
            ],
        }

    @callback
    def _clear_pause_warning(self):
        if self._warned_deadline is not None:
            persistent_notification.async_dismiss(self.hass, PAUSE_WARNING)
            self._warned_deadline = None

    def _active_state(self, entity_id, now):
        return state.state if (state := self._fresh_state(entity_id, now)) else None

    def _refresh(self, now):
        solar_enabled = self._policy.solar is not None

        def read(entity_id):
            return (self._read_state(entity_id) if self._writer is None
                    else self._active_state(entity_id, now))

        try:
            battery = float(read(self._battery))
        except (ValueError, TypeError):
            battery = None

        if battery is not None and not 0 <= battery <= 100:
            battery = None

        binary = {STATE_ON: True, STATE_OFF: False}
        location = (
            {STATE_HOME: True, STATE_NOT_HOME: False}
            if self._location.startswith("device_tracker.")
            else binary
        )
        observations = Observations(
            battery,
            location.get(read(self._location)),
            binary.get(read(self._plug)),
            self._read_power(self._grid_power, now) if solar_enabled else None,
            self._read_power(self._charger_power, now),
        )
        manual_override = self._entry.runtime_data or ManualOverride.AUTOMATIC
        departure, departure_attributes = (
            self._plan_full_by(observations, now, manual_override)
            if self._departure_timing else (None, {})
        )
        if departure is None and manual_override == ManualOverride.AUTOMATIC:
            plan = plan_routine_grid(
                observations, self._routine_policy, now, self._prices.slots,
                coverage_end=self._prices.coverage_end, reserve_policy=self._policy,
                previous=self._previous,
            )
        else:
            plan = plan_reserve(
                observations, self._policy, now=now.timestamp(), previous=self._previous,
                solar_target_percent=departure.target_percent if departure else 80,
                manual_override=manual_override,
            )
        self._previous = plan
        selected = departure or plan
        if (
            manual_override == ManualOverride.AUTOMATIC and departure and departure.action == "wait"
            and plan.action in ("charge_solar", "continue_solar")
        ):
            selected = replace(
                departure, action=plan.action, reason=plan.reason,
                solar_surplus_w=plan.solar_surplus_w,
            )
        if manual_override == ManualOverride.PAUSE and departure and departure.deadline_infeasible:
            deadline = departure_attributes["departure_deadline"]
            if deadline != self._warned_deadline:
                persistent_notification.async_create(
                    self.hass,
                    "Pause is still active and the Required Full Departure is now estimated to be "
                    "infeasible. Choose Automatic to return charging decisions to the planner.",
                    title="Fabia: Required Full Departure at risk",
                    notification_id=PAUSE_WARNING,
                )
                self._warned_deadline = deadline
        else:
            self._clear_pause_warning()
        action = selected.action
        safety_pause_reason = None
        current_inputs = self._read_current(now) if self._current_caps is not None else None
        if current_inputs is not None:
            previous = self._previous_current
            applied = current_inputs.applied_current_a
            if (
                self._writer is not None and self._writer.pending == ("set_current", applied)
                and previous is not None and previous.requested_current_a >= MIN_CURRENT_A
                and applied is not None and previous.applied_current_a is not None
                and MIN_CURRENT_A <= previous.applied_current_a < applied
            ):
                # Confirmed recovery becomes the baseline; wait for another full interval.
                previous = replace(
                    previous, requested_current_a=int(applied), recovery_since=now.timestamp(),
                )
            current = decide_current(
                selected, current_inputs, self._current_caps, now=now.timestamp(), previous=previous,
                require_recovery_readback=self._writer is not None,
            )
            self._previous_current = current
            action = current.action
            if action == "pause" and selected.action != "pause":
                constraint = current.binding_constraint
                if constraint.startswith("house_phase_l"):
                    phase = constraint.removeprefix("house_phase_").upper()
                    safety_pause_reason = f"House phase {phase} limits safe charging current."
                else:
                    safety_pause_reason = SAFETY_PAUSE_REASONS.get(
                        constraint, f"Safety constraint: {constraint.replace('_', ' ')}."
                    )
            if selected.action == "charge_solar" and action == "pause":
                self._previous = None  # Requalify Solar Surplus before another start.

        self._attr_native_value = f"would_{action}"
        self._attr_extra_state_attributes = {
            "mode": "shadow",
            "can_send_commands": False,
            "minimum_charge_reserve_percent": self._policy.minimum_charge_reserve,
            "routine_charge_target_percent": 80,
            "manual_override": manual_override.value,
            "hypothetical": selected.hypothetical,
            "reason": selected.reason,
            "safety_pause_reason": safety_pause_reason,
            "target_percent": selected.target_percent,
            "battery_percent": observations.battery_percent,
            "at_home": observations.at_home,
            "plugged_in": observations.plugged_in,
            "grid_power_w": observations.grid_power_w,
            "charger_power_w": observations.charger_power_w,
            "house_phase_a": current_inputs.house_phase_a if current_inputs else None,
            "stale_meter_inputs": [
                entity_id for entity_id in (*self._power_inputs, *self._current_inputs)
                if entity_id in self._input_states and self._fresh_state(entity_id, now) is None
            ],
            **departure_attributes,
        }
        if solar_enabled:
            self._attr_extra_state_attributes.update(
                solar_surplus_w=plan.solar_surplus_w,
                remaining_wall_kwh=(departure.energy_needed_kwh if departure else plan.remaining_wall_kwh),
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
                "planned_grid_kwh": sum(window.energy_kwh for window in plan.windows) if plan.windows else None,
                "estimated_priced_windows_cost_dkk": plan.estimated_priced_windows_cost_dkk,
                "price_coverage_complete": plan.price_coverage_complete,
                "next_start": first.start.isoformat() if first else None,
                "predicted_finish": plan.predicted_finish.isoformat() if plan.predicted_finish else None,
            })
            if first is not None:
                self._cancel_window_update = async_track_point_in_utc_time(
                    self.hass, self._decision_changed, first.start if first.start > now else first.end
                )
        if self._previous_current is not None:
            self._attr_extra_state_attributes.update(
                requested_current_a=self._previous_current.requested_current_a,
                applied_current_a=self._previous_current.applied_current_a,
                current_binding_constraint=self._previous_current.binding_constraint,
            )
        if self._writer is not None and self._entry.runtime_data is not None:
            self._apply_decision(now, observations, selected, current, current_inputs, departure is not None)

    def _apply_decision(self, now, observations, plan, current, measured, required_departure):
        writer = self._writer
        running = {STATE_ON: True, STATE_OFF: False}.get(self._active_state(writer.session_sensor, now))
        try:
            target = float(self._active_state(writer.target_sensor, now))
        except (ValueError, TypeError):
            target = None
        if target is not None and not 0 <= target <= 100:
            target = None
        limit = current.applied_current_a
        phase_draw = tuple(value for value in (measured.charging_phase_a or ()) if value is not None)
        drawing_on_phases = any(isfinite(value) and value > 0 for value in phase_draw)
        drawing = drawing_on_phases or bool(observations.charger_power_w and observations.charger_power_w > 0)
        # Residual attributes on an invalid current report cannot prove zero draw.
        no_draw = (
            limit is not None and not drawing and bool(phase_draw)
            and all(value == 0 for value in phase_draw)
        )
        available = writer.available(self.hass)
        eligible = (
            available and observations.at_home is True and observations.plugged_in is True
            and current.requested_current_a > 0 and running is not None and target is not None
            and (running or not drawing)
        )
        writer.observe(target, limit, running, no_draw, self._input_states.get(writer.session_sensor))
        if eligible and writer.pending == ("start", True):
            eligible = target == plan.target_percent and limit == current.requested_current_a
        if eligible and running and writer.pending:
            # The pending current may take effect before the next applied-limit report.
            action, expected = writer.pending
            if action == "set_current" and expected > current.requested_current_a:
                eligible = False
            elif limit > current.requested_current_a:
                # Wait only for a matching reduction, and only until readback is due.
                eligible = writer.can_wait_for_reduction(now, current.requested_current_a)
        command = writer.command(
            now, eligible=eligible, running=running, target=target, limit=limit,
            desired_target=plan.target_percent,
            desired_limit=current.requested_current_a, drawing=drawing,
        )
        stopping = (
            writer.stop_required or writer.stop_requested_at is not None
            or (command is not None and command[0] == "stop")
        )
        charge_kind = None
        if eligible and not stopping and target == plan.target_percent:
            if plan.action in ("charge_solar", "continue_solar"):
                charge_kind = "solar"
            else:
                charge_kind = "required_departure" if required_departure else "grid"
        self._attr_native_value = "pause" if stopping else current.action
        self._attr_extra_state_attributes.update(
            mode="active", hypothetical=False, heartbeat=now.isoformat(),
            can_send_commands=available,
            charge_kind=charge_kind,
            watchdog_required_running=(
                charge_kind == "required_departure" and running is True and drawing_on_phases
                and command is None and writer.pending is None and writer.task is None
            ),
            last_applied_limit_a=writer.last_applied_limit_a,
            last_confirmed_action=writer.last_confirmed_action,
            command_error=writer.command_error or (None if available else "Writer services unavailable"),
        )
        if command is not None:
            writer.task = self.hass.async_create_task(
                self._execute(now, command, self._attr_extra_state_attributes), eager_start=False,
            )

    async def _execute(self, now, command, decision):
        writer = self._writer
        try:
            if command[0] != "stop" and (
                dt_util.utcnow() - now > timedelta(seconds=1)
                or decision["manual_override"] != self._entry.runtime_data
                or any(self.hass.states.get(key) is not self._input_states.get(key, (None,))[0]
                       for key in self._inputs)
            ):
                return  # A newer observation will reconcile instead.
            if command[0] == "stop" or (
                decision is self._attr_extra_state_attributes and writer.available(self.hass)
            ):
                await writer.execute(
                    self.hass, now, command, self._input_states.get(writer.session_sensor),
                )
        finally:
            writer.task = None
        self._replan(dt_util.utcnow())
