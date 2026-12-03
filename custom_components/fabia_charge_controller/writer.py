"""Disabled-by-default HA actuator adapter. Trust telemetry, not service returns."""

import asyncio
from collections.abc import Mapping
from datetime import timedelta
import logging

from homeassistant.core import valid_entity_id

_LOGGER = logging.getLogger(__name__)
ACTIONS = ("set_target", "set_current", "start", "stop")
COMMAND_TIMEOUT = 10
REDUCTION_READBACK_TIMEOUT = timedelta(seconds=30)


class ActiveWriter:
    """Reconcile one command at a time against fresh target, limit and session readback."""

    @classmethod
    def from_config(cls, config):
        if not isinstance(config, Mapping):
            return None
        services = [config.get(action) for action in ACTIONS]
        if not all(isinstance(name, str) and valid_entity_id(f"script.{name}") for name in services):
            return None
        if len(set(services)) != len(services):
            return None
        for key, prefix in (("target_sensor", "sensor."), ("session_sensor", "binary_sensor.")):
            entity_id = config.get(key)
            if not isinstance(entity_id, str) or not entity_id.startswith(prefix) or not valid_entity_id(entity_id):
                return None
        return cls(config)

    def __init__(self, config):
        self.target_sensor = config["target_sensor"]
        self.session_sensor = config["session_sensor"]
        self.services = {action: config[action] for action in ACTIONS}
        self.task = None
        self.pending = None
        self.pending_since = None
        self.stop_required = False
        self.stop_requested_at = None
        self.stop_sample = None
        self.was_running = False
        self.last_applied_limit_a = None
        self.last_confirmed_action = None
        self.command_error = None

    def available(self, hass):
        return all(hass.services.has_service("script", name) for name in self.services.values())

    def observe(self, target, limit, running, drawing, session_sample):
        if running is not None:
            self.was_running = running
        if limit is not None:
            self.last_applied_limit_a = limit
        if self.pending is not None:
            action, expected = self.pending
            if {"set_target": target, "set_current": limit, "start": running}[action] == expected:
                self.pending = None
                self.last_confirmed_action = action
                if self.stop_requested_at is None:
                    self.command_error = None
        if (self.stop_requested_at is not None and running is False and not drawing
                and session_sample is not self.stop_sample):
            self.stop_requested_at = None
            self.stop_sample = None
            if self.pending == ("start", True):
                self.pending = None
            self.last_confirmed_action = "stop"
            self.command_error = None

    def can_wait_for_reduction(self, now, desired_limit):
        if self.pending != ("set_current", desired_limit):
            return False
        if now - self.pending_since >= REDUCTION_READBACK_TIMEOUT:
            if self.command_error is None:
                self.command_error = "set_current: reduction readback timed out"
            return False
        return True

    def command(self, now, *, eligible, plugged_in, running, target, limit, desired_target,
                desired_limit, drawing):
        if self.pending == ("start", True):
            if not eligible and self.stop_requested_at is None:
                # Preserve the stop intent even if eligibility returns during the start call.
                self.stop_required = True
        elif plugged_in is False:
            self.pending = None
        if self.task is not None:
            return None
        if self.stop_required or not eligible or self.stop_requested_at is not None:
            if self.stop_required or self.was_running or drawing or self.pending == ("start", True):
                if (self.stop_requested_at is None
                        or now - self.stop_requested_at >= timedelta(seconds=30)):
                    return "stop", None
            return None
        if self.pending is not None:
            return None
        # Reduce immediately, even while the target needs changing mid-session.
        if running and limit > desired_limit:
            return "set_current", desired_limit
        if target != desired_target:
            return "set_target", desired_target
        if limit != desired_limit:
            return "set_current", desired_limit
        if not running:
            return "start", True
        return None

    async def execute(self, hass, now, command, session_sample):
        action, value = command
        if action == "stop":
            self.stop_required = False
            self.stop_requested_at = now
            self.stop_sample = session_sample
        else:
            self.pending = command
            self.pending_since = now
        field = {"set_target": "target_percent", "set_current": "current_a"}.get(action)
        data = {field: value} if field else {}
        try:
            async with asyncio.timeout(COMMAND_TIMEOUT):
                await hass.services.async_call(
                    "script", self.services[action], data, blocking=True,
                )
        except Exception as err:  # Fail closed for errors raised across the service boundary.
            self.command_error = f"{action}: {err or type(err).__name__}"
            _LOGGER.error("Fabia command not confirmed: %s", self.command_error)

    def cancel(self):
        if self.task is not None:
            self.task.cancel()
