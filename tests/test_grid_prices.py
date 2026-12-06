"""Verify normalized source prices reach both plans and the coverage diagnostics."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.core import ServiceRegistry
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.ev_charge_planner import DOMAIN

GRID = "sensor.ev_charge_planner_grid_prices"
SOURCE = "sensor.configured_prices"


def slot(start, end, price):
    return {"start": start, "end": end, "price": price}


async def install(hass, published, *, options=None):
    today = dt_util.now().date()
    hass.states.async_set(SOURCE, "1", {
        "today": published.get(today.isoformat(), []),
        "tomorrow": published.get((today + timedelta(days=1)).isoformat(), []),
    })
    entry = MockConfigEntry(domain=DOMAIN, version=2, data={
        "battery": "sensor.battery", "at_home": "binary_sensor.home",
        "plugged_in": "binary_sensor.plug", "price_sensor": SOURCE,
    }, options=options)
    entry.add_to_hass(hass)
    with patch.object(ServiceRegistry, "async_call", autospec=True) as call:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        call.assert_not_called()
    return hass.states.get(GRID)


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(("day", "published", "expected"), [
    (
        "2026-03-29",
        [("03:00:00+02:00", "03:15:00+02:00", 0.6), ("01:45:00+01:00", "03:00:00+02:00", 0.5)],
        [("00:45", "01:00", 0.5), ("01:00", "01:15", 0.6)],
    ),
    (
        "2026-10-25",
        [("02:00:00+01:00", "02:15:00+01:00", 0.6), ("02:00:00+02:00", "02:15:00+02:00", -0.5)],
        [("00:00", "00:15", -0.5), ("01:00", "01:15", 0.6)],
    ),
], ids=["spring-forward", "autumn-repeated-hour"])
async def test_copenhagen_clock_changes_preserve_distinct_quarter_hours(hass, freezer, day, published, expected):
    await hass.config.async_set_time_zone("Europe/Copenhagen")
    freezer.move_to(f"{day}T00:00:00Z")
    state = await install(hass, {day: [slot(f"{day}T{start}", f"{day}T{end}", price) for start, end, price in published]})
    assert state.attributes["slots"] == [
        {"start": f"{day}T{start}:00+00:00", "end": f"{day}T{end}:00+00:00", "price_dkk_per_kwh": price}
        for start, end, price in expected
    ]
    assert state.attributes["coverage_window"]["end"] == (
        "2026-03-30T22:00:00+00:00" if day == "2026-03-29" else "2026-10-26T23:00:00+00:00"
    )


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_invalid_missing_and_overlapping_records_leave_gaps(hass, freezer):
    await hass.config.async_set_time_zone("Europe/Copenhagen")
    freezer.move_to("2026-12-03T08:05:00Z")
    state = await install(hass, {"2026-12-03": [
        slot("2026-12-03T08:00:00Z", "2026-12-03T08:15:00Z", 0),
        slot("2026-12-03T08:30:00Z", "2026-12-03T08:45:00Z", float("nan")),
        slot("2026-12-03T08:45:00Z", "2026-12-03T09:00:00Z", True),
        slot("2026-12-03T09:00:00", "2026-12-03T09:15:00", 0.4),
        slot("2026-12-03T09:15:00Z", "2026-12-03T09:00:00Z", 0.4),
        slot("2026-12-03T10:00:00Z", "2026-12-03T10:15:00Z", -5),
        slot("2026-12-03T10:10:00Z", "2026-12-03T10:25:00Z", -6),
        slot("2026-12-03T10:20:00Z", "2026-12-03T10:35:00Z", -7),
        "invalid record",
    ]})
    assert state.state == "1"
    assert [row["price_dkk_per_kwh"] for row in state.attributes["slots"]] == [0, None, None]
    assert state.attributes["gaps"] == [
        {"start": "2026-12-03T08:15:00+00:00", "end": "2026-12-04T23:00:00+00:00"},
    ]
    assert state.attributes["preview_window"]["price_dkk_per_kwh"] == 0


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_tomorrow_is_usable_when_today_is_missing(hass, freezer):
    await hass.config.async_set_time_zone("Europe/Copenhagen")
    freezer.move_to("2026-12-03T22:30:00Z")
    state = await install(hass, {
        "2026-12-03": None,
        "2026-12-04": [slot("2026-12-03T23:00:00Z", "2026-12-03T23:15:00Z", 0.5)],
    })
    assert state.attributes["slots"][0]["price_dkk_per_kwh"] == 0.5
    assert state.attributes["gaps"][0] == {
        "start": "2026-12-03T22:30:00+00:00", "end": "2026-12-03T23:00:00+00:00",
    }


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_shadow_routine_options_publish_a_priced_window_without_actuation(hass, freezer):
    freezer.move_to("2026-12-03T08:00:00Z")
    hass.states.async_set("sensor.battery", "65")
    hass.states.async_set("binary_sensor.home", "on")
    hass.states.async_set("binary_sensor.plug", "on")
    await install(hass, {"2026-12-03": [slot(
        "2026-12-03T08:10:00Z", "2026-12-03T08:25:00Z", -0.625
    )]})
    decision_entity = "sensor.ev_charge_planner_charge_decision"
    decision = hass.states.get(decision_entity)
    assert decision.state == "would_wait"
    assert decision.attributes["windows"] == []

    with patch.object(ServiceRegistry, "async_call", autospec=True) as call:
        entry, = hass.config_entries.async_entries(DOMAIN)
        form = await hass.config_entries.options.async_init(entry.entry_id)
        assert form["type"] is FlowResultType.FORM
        result = await hass.config_entries.options.async_configure(
            form["flow_id"], {"price_sensor": SOURCE, "price_ceiling_dkk_per_kwh": -0.5, "wall_kwh_per_percent": 0.41}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()

        decision = hass.states.get(decision_entity)
        assert decision.state == "would_wait"
        assert decision.attributes["hypothetical"] is True
        assert decision.attributes["target_percent"] == 80
        assert decision.attributes["windows"] == [{
            "start": "2026-12-03T08:10:00+00:00",
            "end": "2026-12-03T08:25:00+00:00",
            "energy_kwh": pytest.approx(1.025),
            "price_dkk_per_kwh": -0.625,
        }]
        assert decision.attributes["estimated_energy_needed_kwh"] == pytest.approx(6.15)
        assert decision.attributes["estimated_priced_windows_cost_dkk"] == pytest.approx(-0.640625)
        assert decision.attributes["price_coverage_complete"] is False
        assert decision.attributes["predicted_finish"] is None

        freezer.move_to("2026-12-03T08:09:59Z")
        hass.states.async_set("sensor.battery", "65")
        hass.states.async_set("binary_sensor.home", "on")
        hass.states.async_set("binary_sensor.plug", "on")
        await hass.async_block_till_done()
        assert hass.states.get(decision_entity).state == "would_wait"
        freezer.move_to("2026-12-03T08:10:00Z")
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
        assert hass.states.get(decision_entity).state == "would_charge_now"

        form = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            form["flow_id"], {"price_sensor": SOURCE, "wall_kwh_per_percent": 0.41}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        decision = hass.states.get(decision_entity)
        assert decision.state == "would_wait"
        assert decision.attributes["windows"] == []
        call.assert_not_called()


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("grid_reading", ["importing", "unavailable", "stale"])
async def test_shadow_routine_pause_keeps_future_grid_schedule_visible(hass, freezer, grid_reading):
    freezer.move_to("2026-12-03T08:00:00Z")
    hass.states.async_set("sensor.battery", "77.5")
    hass.states.async_set("binary_sensor.home", "on")
    hass.states.async_set("binary_sensor.plug", "on")
    hass.states.async_set("sensor.grid_power", "4100", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.charger_power", "4100", {"unit_of_measurement": "W"})
    await install(hass, {"2026-12-03": [slot(
        "2026-12-03T08:10:00Z", "2026-12-03T08:25:00Z", -0.625
    )]}, options={
        "grid_power": "sensor.grid_power",
        "charger_power": "sensor.charger_power",
        "minimum_surplus_w": 1400,
        "solar_wall_kwh_per_percent": 0.41,
        "price_ceiling_dkk_per_kwh": 0,
    })

    assert hass.states.get("sensor.ev_charge_planner_charge_decision").state == "would_pause"
    with patch.object(ServiceRegistry, "async_call", autospec=True) as call:
        if grid_reading == "unavailable":
            hass.states.async_set("sensor.grid_power", "unavailable")
        elif grid_reading == "stale":
            freezer.move_to("2026-12-03T08:01:01Z")
            hass.states.async_set("sensor.battery", "77.5")
            hass.states.async_set("binary_sensor.home", "on")
            hass.states.async_set("binary_sensor.plug", "on")
            hass.states.async_set("sensor.charger_power", "4100", {"unit_of_measurement": "W"})
            async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
        call.assert_not_called()

    decision = hass.states.get("sensor.ev_charge_planner_charge_decision")
    assert decision.state == "would_pause"
    assert decision.attributes["mode"] == "shadow"
    assert decision.attributes["hypothetical"] is True
    if grid_reading != "importing":
        assert decision.attributes["reason"] == "Grid power is unverified."
        assert decision.attributes["solar_surplus_w"] is None
    assert decision.attributes["windows"] == [{
        "start": "2026-12-03T08:10:00+00:00",
        "end": "2026-12-03T08:25:00+00:00",
        "energy_kwh": pytest.approx(1.025),
        "price_dkk_per_kwh": -0.625,
    }]
    assert decision.attributes["next_start"] == "2026-12-03T08:10:00+00:00"
    assert decision.attributes["predicted_finish"] == "2026-12-03T08:25:00+00:00"
    assert decision.attributes["estimated_energy_needed_kwh"] == pytest.approx(1.025)
    assert decision.attributes["estimated_priced_windows_cost_dkk"] == pytest.approx(-0.640625)
    assert decision.attributes["price_coverage_complete"] is False


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_shadow_full_by_uses_published_grid_slots_without_charger_calls(hass, freezer):
    freezer.move_to("2026-12-03T08:00:00Z")
    hass.states.async_set("sensor.battery", "90")
    hass.states.async_set("binary_sensor.home", "on")
    hass.states.async_set("binary_sensor.plug", "on")
    assert await async_setup_component(hass, "input_datetime", {"input_datetime": {
        "ev_charge_planner_full_by": {"has_date": True, "has_time": True, "initial": "2026-12-03T10:30:00+00:00"},
    }})
    published = {"2026-12-03": [
        slot("2026-12-03T08:00:00Z", "2026-12-03T09:00:00Z", 2.5),
        slot("2026-12-03T09:00:00Z", "2026-12-03T10:00:00Z", -0.625),
    ]}
    await install(hass, published, options={
        "departure_wall_kwh_per_percent": 0.5,
        "departure_conservative_kw": 5,
        "departure_finish_allowance_minutes": 30,
    })
    decision = hass.states.get("sensor.ev_charge_planner_charge_decision")
    assert decision.state == "would_wait"
    assert decision.attributes["departure_windows"] == [{
        "start": "2026-12-03T09:00:00+00:00", "end": "2026-12-03T10:00:00+00:00",
        "price_dkk_per_kwh": -0.625,
    }]
    assert decision.attributes["estimated_grid_cost_dkk"] == -3.125
    assert decision.attributes["price_coverage_complete"] is True

    # Renaming the display sensor must not disconnect Full by from the source.
    er.async_get(hass).async_update_entity(GRID, new_entity_id="sensor.upcoming_grid_prices")
    await hass.async_block_till_done()
    published["2026-12-03"][0]["price"] = -1.25
    with patch.object(ServiceRegistry, "async_call", autospec=True) as call:
        hass.states.async_set(SOURCE, "1", {"today": published["2026-12-03"]})
        await hass.async_block_till_done()
        call.assert_not_called()
    decision = hass.states.get("sensor.ev_charge_planner_charge_decision")
    assert decision.state == "would_charge_now"
    assert decision.attributes["departure_windows"][0]["start"] == "2026-12-03T08:00:00+00:00"
    assert decision.attributes["estimated_grid_cost_dkk"] == -6.25
