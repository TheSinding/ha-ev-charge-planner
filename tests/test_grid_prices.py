from unittest.mock import patch

import pytest
from homeassistant.components.nordpool.services import SERVICE_GET_PRICES_SCHEMA
from homeassistant.core import ServiceRegistry, SupportsResponse
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.fabia_charge_controller import DOMAIN

GRID = "sensor.fabia_grid_prices"
FLOW = "sensor.flow_elnet_tariff_cache"
RATES = "sensor.fabia_grid_variable_rates"
ACTION = "get_prices_for_date"


def spot(start, end, price):
    return {"start": start, "end": end, "price": price}


def flow_record(**prices):
    return {
        "ValidFrom": "2026-01-01T00:00:00",
        "ValidTo": "2027-01-01T00:00:00",
        "ResolutionDuration": "PT1H",
        "VATClass": "D02",
        **prices,
    }


def variable_rates(**overrides):
    return {
        "valid_from": "2026-01-01T00:00:00+01:00",
        "valid_to": "2027-01-01T00:00:00+01:00",
        "energinet_system": 0.1,
        "energinet_transmission": 0.05,
        "ewii_variable": 0.15,
        **overrides,
    }


async def install(hass, published, *, data=None, options=None):
    nord_pool = MockConfigEntry(domain="nordpool")
    nord_pool.add_to_hass(hass)
    charge_controller = MockConfigEntry(
        domain=DOMAIN,
        data={
            "battery": "sensor.battery",
            "at_home": "binary_sensor.home",
            "plugged_in": "binary_sensor.plug",
            **(data or {}),
        },
        options=options,
    )
    charge_controller.add_to_hass(hass)

    async def get_prices(call):
        assert call.data["config_entry"] == nord_pool.entry_id
        assert call.data["areas"] == ["DK1"]
        assert call.data["currency"] == "DKK"
        rows = published.get(call.data["date"].isoformat(), [])
        if isinstance(rows, Exception):
            raise rows
        return {"DK1": rows}

    hass.services.async_register(
        "nordpool",
        ACTION,
        get_prices,
        schema=SERVICE_GET_PRICES_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    actual_call = ServiceRegistry.async_call

    async def read_only(registry, domain, service, *args, **kwargs):
        assert (domain, service) == ("nordpool", ACTION)
        return await actual_call(registry, domain, service, *args, **kwargs)

    with patch.object(ServiceRegistry, "async_call", read_only):
        assert await hass.config_entries.async_setup(charge_controller.entry_id)
        await hass.async_block_till_done()
    return hass.states.get(GRID)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_shadow_prices_preserve_quarter_hours_and_apply_vat_once(hass, freezer):
    freezer.move_to("2026-12-03T08:00:00Z")
    hass.states.async_set(
        FLOW, "cached", {"records": [flow_record(Price10=0.2, Price11=0.4)]}
    )
    hass.states.async_set(
        RATES,
        "verified",
        {
            "records": [
                variable_rates(fixed_subscription=99, invoice_tax=99),
            ]
        },
    )

    state = await install(
        hass,
        {
            "2026-12-03": [
                spot("2026-12-03T08:45:00Z", "2026-12-03T09:00:00Z", 500),
                spot("2026-12-03T09:00:00Z", "2026-12-03T09:15:00Z", -1000),
            ]
        },
    )

    assert state.attributes["slots"] == [
        {
            "start": "2026-12-03T08:45:00+00:00",
            "end": "2026-12-03T09:00:00+00:00",
            "price_dkk_per_kwh": pytest.approx(1.25),
        },
        {
            "start": "2026-12-03T09:00:00+00:00",
            "end": "2026-12-03T09:15:00+00:00",
            "price_dkk_per_kwh": pytest.approx(-0.375),
        },
    ]


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(
    "later_rates",
    [None, variable_rates(ewii_variable=None, valid_from="2026-12-03T09:45:00+01:00")],
    ids=["expired", "missing-ewii"],
)
async def test_shadow_prices_show_gaps_for_missing_spot_and_rates(
    hass, freezer, later_rates
):
    freezer.move_to("2026-12-03T08:05:00Z")
    hass.states.async_set(FLOW, "cached", {"records": [flow_record(Price10=0.2)]})
    records = [variable_rates(valid_to="2026-12-03T09:45:00+01:00")]
    if later_rates is not None:
        records.append(later_rates)
    hass.states.async_set(RATES, "verified", {"records": records})

    state = await install(
        hass,
        {
            "2026-12-03": [
                spot("2026-12-03T08:00:00Z", "2026-12-03T08:15:00Z", 500),
                spot("2026-12-03T08:30:00Z", "2026-12-03T08:45:00Z", None),
                spot("2026-12-03T08:45:00Z", "2026-12-03T09:00:00Z", 500),
            ]
        },
    )

    assert state.state == "1"
    assert [slot["price_dkk_per_kwh"] for slot in state.attributes["slots"]] == [
        1.25,
        None,
        None,
    ]
    assert state.attributes["gaps"] == [
        {"start": "2026-12-03T08:15:00+00:00", "end": "2026-12-04T23:00:00+00:00"},
    ]


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(
    ("day", "published", "expected"),
    [
        (
            "2026-03-29",
            [
                ("03:00:00+02:00", "04:00:00+02:00", 600),
                ("01:00:00+01:00", "03:00:00+02:00", 500),
            ],
            [("00:00", "01:00", 1.125), ("01:00", "02:00", 1.625)],
        ),
        (
            "2026-10-25",
            [
                ("02:00:00+01:00", "03:00:00+01:00", 600),
                ("02:00:00+02:00", "02:00:00+01:00", 500),
            ],
            [("00:00", "01:00", 1.25), ("01:00", "02:00", 1.375)],
        ),
    ],
    ids=["spring-forward", "autumn-repeated-hour"],
)
async def test_shadow_prices_apply_local_tariff_to_distinct_dst_instants(
    hass, freezer, day, published, expected
):
    freezer.move_to(f"{day}T00:00:00Z")
    hass.states.async_set(
        FLOW,
        "cached",
        {
            "records": [
                flow_record(Price2=0.1, Price3=0.2, Price4=0.4),
            ]
        },
    )
    hass.states.async_set(RATES, "verified", {"records": [variable_rates()]})

    state = await install(
        hass,
        {
            day: [
                spot(f"{day}T{start}", f"{day}T{end}", price)
                for start, end, price in published
            ]
        },
    )

    assert state.attributes["slots"] == [
        {
            "start": f"{day}T{start}:00+00:00",
            "end": f"{day}T{end}:00+00:00",
            "price_dkk_per_kwh": pytest.approx(price),
        }
        for start, end, price in expected
    ]


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_tomorrow_uses_effective_tariff_even_if_today_fetch_fails(hass, freezer):
    freezer.move_to("2026-12-03T22:30:00Z")
    hass.states.async_set(
        FLOW,
        "cached",
        {
            "records": [
                flow_record(ValidTo="2026-12-04T00:00:00", Price1=0.2),
                flow_record(ValidFrom="2026-12-04T00:00:00", Price1=0.6),
            ]
        },
    )
    hass.states.async_set(RATES, "verified", {"records": [variable_rates()]})

    state = await install(
        hass,
        {
            "2026-12-03": ServiceValidationError("simulated Nord Pool failure"),
            "2026-12-04": [spot("2026-12-03T23:00:00Z", "2026-12-03T23:15:00Z", 500)],
        },
    )

    assert state.attributes["slots"][0]["price_dkk_per_kwh"] == pytest.approx(1.75)
    assert state.attributes["gaps"][0] == {
        "start": "2026-12-03T22:30:00+00:00",
        "end": "2026-12-03T23:00:00+00:00",
    }


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_ambiguous_published_intervals_do_not_count_as_known_coverage(
    hass, freezer
):
    freezer.move_to("2026-12-03T08:00:00Z")
    hass.states.async_set(FLOW, "cached", {"records": [flow_record(Price10=0.2)]})
    hass.states.async_set(RATES, "verified", {"records": [variable_rates()]})

    state = await install(
        hass,
        {
            "2026-12-03": [
                spot("2026-12-03T08:00:00Z", "2026-12-03T09:00:00Z", 500),
                spot("2026-12-03T08:15:00Z", "2026-12-03T08:30:00Z", 600),
            ]
        },
    )

    assert state.state == "0"
    assert state.attributes["gaps"] == [state.attributes["coverage_window"]]


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_shadow_routine_options_publish_a_priced_window_without_actuation(hass, freezer):
    freezer.move_to("2026-12-03T08:00:00Z")
    hass.states.async_set("sensor.battery", "65")
    hass.states.async_set("binary_sensor.home", "on")
    hass.states.async_set("binary_sensor.plug", "on")
    hass.states.async_set(FLOW, "cached", {"records": [flow_record(Price10=0.2)]})
    hass.states.async_set(RATES, "verified", {"records": [variable_rates()]})
    await install(hass, {"2026-12-03": [spot(
        "2026-12-03T08:10:00Z", "2026-12-03T08:25:00Z", -1000
    )]})
    decision_entity = "sensor.fabia_charge_decision"
    decision = hass.states.get(decision_entity)
    assert decision.state == "would_wait"
    assert decision.attributes["windows"] == []

    actual_call = ServiceRegistry.async_call

    async def read_only(registry, domain, service, *args, **kwargs):
        assert (domain, service) == ("nordpool", ACTION)
        return await actual_call(registry, domain, service, *args, **kwargs)

    with patch.object(ServiceRegistry, "async_call", read_only):
        entry, = hass.config_entries.async_entries(DOMAIN)
        form = await hass.config_entries.options.async_init(entry.entry_id)
        assert form["type"] is FlowResultType.FORM
        result = await hass.config_entries.options.async_configure(
            form["flow_id"], {"price_ceiling_dkk_per_kwh": -0.5, "wall_kwh_per_percent": 0.41}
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
            form["flow_id"], {"wall_kwh_per_percent": 0.41}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        decision = hass.states.get(decision_entity)
        assert decision.state == "would_wait"
        assert decision.attributes["windows"] == []


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("grid_reading", ["importing", "unavailable", "stale"])
async def test_shadow_routine_pause_keeps_future_grid_schedule_visible(hass, freezer, grid_reading):
    freezer.move_to("2026-12-03T08:00:00Z")
    hass.states.async_set("sensor.battery", "77.5")
    hass.states.async_set("binary_sensor.home", "on")
    hass.states.async_set("binary_sensor.plug", "on")
    hass.states.async_set("sensor.grid_power", "4100", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.charger_power", "4100", {"unit_of_measurement": "W"})
    hass.states.async_set(FLOW, "cached", {"records": [flow_record(Price10=0.2)]})
    hass.states.async_set(RATES, "verified", {"records": [variable_rates()]})
    await install(hass, {"2026-12-03": [spot(
        "2026-12-03T08:10:00Z", "2026-12-03T08:25:00Z", -1000
    )]}, data={
        "grid_power": "sensor.grid_power",
        "charger_power": "sensor.charger_power",
        "minimum_surplus_w": 1400,
        "wall_kwh_per_percent": 0.41,
    }, options={"price_ceiling_dkk_per_kwh": 0})

    assert hass.states.get("sensor.fabia_charge_decision").state == "would_pause"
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

    decision = hass.states.get("sensor.fabia_charge_decision")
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
    hass.states.async_set(FLOW, "cached", {"records": [flow_record(Price10=0.2, Price11=0.2)]})
    hass.states.async_set(RATES, "verified", {"records": [variable_rates()]})
    assert await async_setup_component(hass, "input_datetime", {"input_datetime": {
        "fabia_full_by": {"has_date": True, "has_time": True, "initial": "2026-12-03T10:30:00+00:00"},
    }})
    published = {"2026-12-03": [
        spot("2026-12-03T08:00:00Z", "2026-12-03T09:00:00Z", 1500),
        spot("2026-12-03T09:00:00Z", "2026-12-03T10:00:00Z", -1000),
    ]}
    await install(hass, published, options={
        "departure_wall_kwh_per_percent": 0.5,
        "departure_conservative_kw": 5,
        "departure_finish_allowance_minutes": 30,
    })
    decision = hass.states.get("sensor.fabia_charge_decision")
    assert decision.state == "would_wait"
    assert decision.attributes["departure_windows"] == [{
        "start": "2026-12-03T09:00:00+00:00", "end": "2026-12-03T10:00:00+00:00",
        "price_dkk_per_kwh": -0.625,
    }]
    assert decision.attributes["estimated_grid_cost_dkk"] == -3.125
    assert decision.attributes["price_coverage_complete"] is True

    # A display rename must not disconnect Full by from later price updates.
    renamed = "sensor.upcoming_dk1"
    er.async_get(hass).async_update_entity(GRID, new_entity_id=renamed)
    await hass.async_block_till_done()
    published["2026-12-03"][0]["price"] = -1500
    assert await async_setup_component(hass, "homeassistant", {})
    actual_call = hass.services.async_call

    async def read_only(registry, domain, service, *args, **kwargs):
        assert (domain, service) == ("nordpool", ACTION)
        return await actual_call(domain, service, *args, **kwargs)

    with patch.object(ServiceRegistry, "async_call", read_only):
        await actual_call("homeassistant", "update_entity", {"entity_id": renamed}, blocking=True)
        await hass.async_block_till_done()
    decision = hass.states.get("sensor.fabia_charge_decision")
    assert decision.state == "would_charge_now"
    assert decision.attributes["departure_windows"][0]["start"] == "2026-12-03T08:00:00+00:00"
    assert decision.attributes["estimated_grid_cost_dkk"] == -6.25
