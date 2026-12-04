"""Read published Nord Pool prices and tariff schedules without actuating charging."""

from datetime import UTC, datetime, time, timedelta

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .grid_prices import COPENHAGEN, grid_price_slots


def _bounds(start, end):
    return {"start": start.isoformat(), "end": end.isoformat()}


class FabiaGridPriceSensor(SensorEntity):
    """Publish upcoming DK1 variable grid prices for shadow planning."""

    _attr_name = "Fabia Grid Prices"
    _attr_unique_id = "fabia_grid_prices"

    def __init__(self):
        self.slots = []
        self.coverage_end = None
        self.on_prices_updated = None

    def _records(self, entity_id):
        state = self.hass.states.get(entity_id)
        if state is not None and state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            records = state.attributes.get("records")
            if isinstance(records, (list, tuple)):
                return records
        return ()

    async def _published_prices(self, day):
        if not self.hass.services.has_service("nordpool", "get_prices_for_date"):
            return ()
        entries = self.hass.config_entries.async_entries("nordpool")
        if len(entries) != 1:
            return ()
        try:
            result = await self.hass.services.async_call(
                "nordpool",
                "get_prices_for_date",
                {
                    "config_entry": entries[0].entry_id,
                    "date": day.isoformat(),
                    "areas": "DK1",
                    "currency": "DKK",
                },
                blocking=True,
                return_response=True,
            )
        except (HomeAssistantError, TimeoutError):
            return ()
        rows = result.get("DK1") if isinstance(result, dict) else None
        return rows if isinstance(rows, (list, tuple)) else ()

    async def async_update(self):
        now = dt_util.utcnow()
        today = now.astimezone(COPENHAGEN).date()
        tomorrow = today + timedelta(days=1)
        boundary = datetime.combine(
            tomorrow + timedelta(days=1), time.min, COPENHAGEN
        ).astimezone(UTC)
        published = [
            *await self._published_prices(today),
            *await self._published_prices(tomorrow),
        ]
        slots = [
            slot
            for slot in grid_price_slots(
                published,
                self._records("sensor.flow_elnet_tariff_cache"),
                self._records("sensor.fabia_grid_variable_rates"),
            )
            if now < slot.end <= boundary
        ]
        self.slots = slots
        self.coverage_end = boundary
        gaps = []
        covered_until = now
        known_slots = 0
        for slot in slots:
            if slot.price_dkk_per_kwh is None:
                continue
            known_slots += 1
            if covered_until < slot.start:
                gaps.append(_bounds(covered_until, slot.start))
            covered_until = slot.end
        if covered_until < boundary:
            gaps.append(_bounds(covered_until, boundary))
        self._attr_native_value = known_slots
        self._attr_extra_state_attributes = {
            "mode": "shadow",
            "coverage_window": _bounds(now, boundary),
            "gaps": gaps,
            "slots": [
                {
                    **_bounds(slot.start, slot.end),
                    "price_dkk_per_kwh": slot.price_dkk_per_kwh,
                }
                for slot in slots
            ],
        }
        if self.on_prices_updated is not None:
            self.on_prices_updated()
