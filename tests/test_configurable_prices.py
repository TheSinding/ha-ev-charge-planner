"""Exercise the configured price feed through public Home Assistant seams."""

from datetime import UTC, datetime, timedelta
import json
from shutil import which
import subprocess
from unittest.mock import patch

import pytest
from homeassistant.components import frontend, websocket_api
from homeassistant.core import ServiceRegistry
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.helpers.template import Template
from homeassistant.setup import async_setup_component
from homeassistant.util.dt import utcnow
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ev_charge_planner import DOMAIN

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

SOURCE = "sensor.test_prices"
PRICES = "sensor.ev_charge_planner_grid_prices"
DECISION = "sensor.ev_charge_planner_charge_decision"
BASIC = {
    "battery": "sensor.test_battery",
    "at_home": "binary_sensor.test_home",
    "plugged_in": "binary_sensor.test_plug",
}


def slot(start, end, price):
    return {"start": start, "end": end, "price": price}


async def test_minimal_setup_accepts_unpublished_source_and_reacts_when_it_arrives(hass, freezer):
    freezer.move_to("2026-12-03T08:00:00Z")
    form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert {key.schema for key in form["data_schema"].schema} == {*BASIC, "price_sensor"}
    hass.states.async_set(SOURCE, "unavailable")
    with patch.object(ServiceRegistry, "async_call", autospec=True) as call:
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], {**BASIC, "price_sensor": SOURCE},
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        assert hass.states.get(PRICES).state == "0"

        hass.states.async_set(SOURCE, ".9", {"tomorrow": [slot(
            "2026-12-04T08:00:00Z", "2026-12-04T08:15:00Z", -0.75,
        )]})
        await hass.async_block_till_done()
        assert hass.states.get(PRICES).attributes["slots"] == [{
            "start": "2026-12-04T08:00:00+00:00", "end": "2026-12-04T08:15:00+00:00",
            "price_dkk_per_kwh": -0.75,
        }]
        # Same scalar state, changed attributes; no polling or service call needed.
        hass.states.async_set(SOURCE, ".9", {"tomorrow": []})
        await hass.async_block_till_done()
        assert hass.states.get(PRICES).state == "0"
        call.assert_not_called()


async def test_prices_still_update_routine_plan_when_the_display_is_disabled(hass, freezer):
    freezer.move_to("2026-12-03T08:00:00Z")
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, data={**BASIC, "price_sensor": SOURCE},
        options={"price_ceiling_dkk_per_kwh": 1, "wall_kwh_per_percent": 0.4},
    )
    entry.add_to_hass(hass)
    display = er.async_get(hass).async_get_or_create(
        "sensor", DOMAIN, "ev_charge_planner_grid_prices", config_entry=entry,
        suggested_object_id="ev_charge_planner_grid_prices", disabled_by=er.RegistryEntryDisabler.USER,
    )
    hass.states.async_set(BASIC["battery"], "65")
    hass.states.async_set(BASIC["at_home"], "on")
    hass.states.async_set(BASIC["plugged_in"], "on")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(display.entity_id) is None
    assert hass.states.get(DECISION).attributes["windows"] == []

    hass.states.async_set(SOURCE, "0.5", {"today": [slot(
        "2026-12-03T08:15:00Z", "2026-12-03T08:30:00Z", 0.5,
    )]})
    await hass.async_block_till_done()
    assert hass.states.get(DECISION).attributes["next_start"] == "2026-12-03T08:15:00+00:00"

    hass.states.async_set(SOURCE, "unavailable")
    await hass.async_block_till_done()
    assert hass.states.get(DECISION).attributes["windows"] == []


async def test_user_owned_price_source_can_use_the_planner_default_name(hass, freezer):
    freezer.move_to("2026-12-03T08:00:00Z")
    registry = er.async_get(hass)
    source = registry.async_get_or_create(
        "sensor", "template", "my_prices", suggested_object_id="ev_charge_planner_grid_prices",
    ).entity_id
    assert source == PRICES
    hass.states.async_set(source, "1", {"today": [slot(
        "2026-12-03T08:00:00Z", "2026-12-03T08:15:00Z", 1,
    )]})

    form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {**BASIC, "price_sensor": source},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    entry = result["result"]
    normalized, = [
        entity.entity_id for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
        if hass.states.get(entity.entity_id).attributes.get("slots")
    ]
    assert normalized != source
    assert hass.states.get(normalized).attributes["slots"][0]["price_dkk_per_kwh"] == 1

    form = await hass.config_entries.options.async_init(entry.entry_id)
    rejected = await hass.config_entries.options.async_configure(
        form["flow_id"], {"price_sensor": normalized},
    )
    assert rejected["errors"] == {"price_sensor": "invalid_price_source"}
    accepted = await hass.config_entries.options.async_configure(form["flow_id"], {"price_sensor": source})
    assert accepted["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()


async def test_existing_entry_keeps_registry_ids_and_can_choose_an_unpublished_source(hass, hass_ws_client):
    assert await async_setup_component(hass, "lovelace", {})
    client = await hass_ws_client(hass)
    timing = {
        "departure_wall_kwh_per_percent": 0.4, "departure_conservative_kw": 4.1,
        "departure_finish_allowance_minutes": 30,
    }
    entry = MockConfigEntry(domain=DOMAIN, version=1, data={
        **BASIC, "grid_power": "sensor.net_power", "charger_power": "sensor.charge_power",
        "minimum_surplus_w": 1400, "wall_kwh_per_percent": 0.4,
    }, options={"price_ceiling_dkk_per_kwh": -0.5, **timing})
    entry.add_to_hass(hass)
    # These are deployed legacy registry keys, not defaults for a new entry.
    registry = er.async_get(hass)
    decision = registry.async_get_or_create(
        "sensor", DOMAIN, "fabia_charge_decision", config_entry=entry,
        suggested_object_id="ev_charge_planner_grid_prices_decision",
    ).entity_id
    prices = registry.async_get_or_create(
        "sensor", DOMAIN, "fabia_grid_prices", config_entry=entry,
        suggested_object_id="fabia_grid_prices",
    ).entity_id
    override = registry.async_get_or_create(
        "select", DOMAIN, "fabia_manual_override", config_entry=entry,
        suggested_object_id="existing_override",
    ).entity_id
    old_helper = "input_datetime.fabia_full_by"
    deadline = (utcnow() + timedelta(days=1)).replace(microsecond=0)
    hass.states.async_set(old_helper, "scheduled", {
        "has_date": True, "has_time": True, "timestamp": deadline.timestamp(),
    })
    hass.states.async_set(BASIC["battery"], "65")
    hass.states.async_set(BASIC["at_home"], "on")
    hass.states.async_set(BASIC["plugged_in"], "on")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(decision).attributes["mode"] == "shadow"
    assert hass.states.get(decision).attributes["departure_deadline"] == deadline.isoformat()
    await hass.services.async_call("select", "select_option", {
        "entity_id": override, "option": "Pause",
    }, blocking=True)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, "select_price_sensor") is not None

    form = await hass.config_entries.options.async_init(entry.entry_id)
    suggested = {key.schema: key.description for key in form["data_schema"].schema}
    assert suggested["price_sensor"] is None
    assert suggested["solar_wall_kwh_per_percent"]["suggested_value"] == 0.4
    assert suggested["price_ceiling_dkk_per_kwh"]["suggested_value"] == -0.5
    feedback = await hass.config_entries.options.async_configure(form["flow_id"], {"price_sensor": prices})
    assert feedback["errors"] == {"price_sensor": "invalid_price_source"}
    incomplete = await hass.config_entries.options.async_configure(form["flow_id"], {
        "price_sensor": SOURCE, "grid_power": "sensor.net_power",
    })
    assert incomplete["errors"] == {"base": "incomplete_solar_configuration"}
    result = await hass.config_entries.options.async_configure(form["flow_id"], {
        "price_sensor": SOURCE, "price_ceiling_dkk_per_kwh": -0.5,
        "grid_power": "sensor.net_power", "charger_power": "sensor.charge_power",
        "minimum_surplus_w": 1400, "solar_wall_kwh_per_percent": 0.4, **timing,
    })
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert hass.states.get(decision).attributes["mode"] == "shadow"
    assert hass.states.get(decision).attributes["departure_deadline"] == deadline.isoformat()
    assert hass.states.get(override).state == "Pause"
    assert hass.states.get(prices).state == "0"
    assert ir.async_get(hass).async_get_issue(DOMAIN, "select_price_sensor") is None

    await client.send_json_auto_id({"type": "lovelace/config", "url_path": "ev-charge-planner"})
    config = (await client.receive_json())["result"]
    charging, diagnostics = config["views"]
    assert charging["path"] == "fabia"  # Preserve bookmarked v1 dashboard URLs.
    cards = [card for section in charging["sections"] for card in section["cards"]]
    controls = next(card for card in cards if card.get("title") == "Planning controls")
    full_by_row = next(row for row in controls["entities"] if row["type"] == "conditional")
    assert full_by_row["conditions"][0]["entity"] == full_by_row["row"]["entity"] == old_helper
    select = next(card for card in cards if card.get("card_type") == "select")
    assert select["entity"] == override
    gauge = next(card for card in cards if card["type"] == "gauge")
    assert gauge["entity"] == decision
    statuses = [card for card in cards if card.get("card_type") == "button"]
    assert {card["entity"] for card in statuses} == {decision}
    decision_card = next(card for card in cards if card.get("title") == "Decision now")
    assert "Manual Override: Pause" in Template(decision_card["content"], hass).async_render()
    history = next(card for section in diagnostics["sections"] for card in section["cards"]
                   if card["type"] == "history-graph")
    assert history["entities"] == [decision, override]
    preview = next(card for card in cards if card.get("title") == "Grid price preview")
    assert f"'{prices}'" in preview["content"]
    chart = next(card for card in cards if card["type"] == "custom:apexcharts-card")
    assert {series["entity"] for series in chart["series"]} == {prices, decision}


async def test_unplugged_sidebar_preview_and_options_reload(hass, freezer, hass_ws_client):
    await hass.config.async_set_time_zone("Europe/Copenhagen")
    assert await async_setup_component(hass, "lovelace", {})
    websocket_api.async_register_command(hass, frontend.websocket_get_panels)
    client = await hass_ws_client(hass)
    freezer.move_to("2026-10-25T00:00:00Z")

    async def request(kind, **data):
        await client.send_json_auto_id({"type": kind, **data})
        response = await client.receive_json()
        assert response["success"]
        return response["result"]

    async def card():
        config = await request("lovelace/config", url_path="ev-charge-planner")
        preview = next(card for section in config["views"][0]["sections"] for card in section["cards"]
                       if card.get("title") == "Grid price preview")
        assert preview["type"] == "markdown"
        return Template(preview["content"], hass).async_render(parse_result=False)

    hass.states.async_set(BASIC["battery"], "65")
    hass.states.async_set(BASIC["at_home"], "on")
    hass.states.async_set(BASIC["plugged_in"], "off")
    hass.states.async_set(SOURCE, "1", {"today": [
        slot("2026-10-25T02:15:00+02:00", "2026-10-25T02:30:00+02:00", 1),
        slot("2026-10-25T02:30:00+02:00", "2026-10-25T02:45:00+02:00", -0.5),
        slot("2026-10-25T02:45:00+02:00", "2026-10-25T02:00:00+01:00", -0.5),
    ]})
    form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    with patch.object(ServiceRegistry, "async_call", autospec=True) as call:
        result = await hass.config_entries.flow.async_configure(form["flow_id"], {**BASIC, "price_sensor": SOURCE})
        await hass.async_block_till_done()
        entry = result["result"]
        text = await card()
        assert "Unplugged preview" in text
        assert "Cheapest window preview (no routine price ceiling)" in text
        assert "not a charging schedule" in text
        assert "Plug in before" in text
        assert "02:30 CEST" in text and "02:00 CET" in text
        assert "-0.5 DKK/kWh" in text
        assert "Blank price intervals are unknown" in text
        assert hass.states.get(DECISION).state == "would_wait"
        assert hass.states.get(DECISION).attributes.get("next_start") is None

        freezer.tick(61)
        hass.states.async_set(BASIC["at_home"], "on")
        hass.states.async_set(BASIC["plugged_in"], "off")
        await hass.async_block_till_done()
        text = await card()
        assert "Battery level is unverified" in text and "not a charging schedule" in text
        assert "Plug in before" not in text
        assert "02:30 CEST" in text and "02:00 CET" in text

        alternate = "sensor.alternate_prices"
        hass.states.async_set(alternate, "1", {"today": [
            slot("2026-10-25T01:15:00Z", "2026-10-25T01:30:00Z", 0.6),
        ]})
        options = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(options["flow_id"], {
            "price_sensor": alternate, "price_ceiling_dkk_per_kwh": 0.5,
        })
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        text = await card()
        assert "No known future slot meets the routine price ceiling" in text
        assert "Plug in before" not in text
        hass.states.async_set(SOURCE, "1", {"today": []})
        await hass.async_block_till_done()
        assert hass.states.get(PRICES).state == "1"
        hass.states.async_set(alternate, "unavailable")
        await hass.async_block_till_done()
        assert "No known future prices" in await card()
        panels = await request("get_panels")
        assert [path for path, panel in panels.items() if panel["title"] == "EV Charge Planner"] == ["ev-charge-planner"]
        assert len(hass.config_entries.async_entries(DOMAIN)) == 1
        call.assert_not_called()


async def test_unplugged_full_by_preview_distinguishes_unpriced_fallback(hass, freezer, hass_ws_client):
    assert await async_setup_component(hass, "lovelace", {})
    client = await hass_ws_client(hass)
    start = datetime(2026, 12, 3, 10, tzinfo=UTC)
    freezer.move_to(start)
    hass.states.async_set(BASIC["battery"], "95")
    hass.states.async_set(BASIC["at_home"], "on")
    hass.states.async_set(BASIC["plugged_in"], "off")
    hass.states.async_set("input_datetime.ev_charge_planner_full_by", "2026-12-03 11:00:00", {
        "has_date": True, "has_time": True, "timestamp": (start + timedelta(hours=1)).timestamp(),
    })
    hass.states.async_set(SOURCE, "2", {"today": [
        slot("2026-12-03T10:00:00Z", "2026-12-03T10:15:00Z", 3),
        slot("2026-12-03T10:45:00Z", "2026-12-03T11:00:00Z", -1),
    ]})
    entry = MockConfigEntry(domain=DOMAIN, version=2, data={**BASIC, "price_sensor": SOURCE}, options={
        "price_ceiling_dkk_per_kwh": 0.5,
        "departure_wall_kwh_per_percent": 0.5, "departure_conservative_kw": 5,
        "departure_finish_allowance_minutes": 15,
    })
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await client.send_json_auto_id({"type": "lovelace/config", "url_path": "ev-charge-planner"})
    config = (await client.receive_json())["result"]
    card = next(card for section in config["views"][0]["sections"] for card in section["cards"]
                if card.get("title") == "Grid price preview")
    text = Template(card["content"], hass).async_render(parse_result=False)
    assert "Unplugged preview" in text and "not cheap energy" in text
    decision = hass.states.get(DECISION)
    assert decision.state == "would_wait"
    assert decision.attributes["departure_windows"] == []
    preview = decision.attributes["unplugged_preview"]
    assert preview["target_percent"] == 100
    assert [(w["start"], w["end"], w["price_dkk_per_kwh"]) for w in preview["windows"]] == [
        ("2026-12-03T10:00:00+00:00", "2026-12-03T10:15:00+00:00", 3),
        ("2026-12-03T10:30:00+00:00", "2026-12-03T10:45:00+00:00", None),
    ]

    freezer.tick(61)
    hass.states.async_set(BASIC["at_home"], "on")
    hass.states.async_set(BASIC["plugged_in"], "off")
    await hass.async_block_till_done()
    preview = hass.states.get(DECISION).attributes["unplugged_preview"]
    assert [w["price_dkk_per_kwh"] for w in preview["windows"]] == [3]
    text = Template(card["content"], hass).async_render(parse_result=False)
    assert "Cheapest known window before Full by" in text and "not a charging schedule" in text

    hass.states.async_set(BASIC["battery"], "100")
    await hass.async_block_till_done()
    assert "Charge target is already met" in Template(card["content"], hass).async_render()
    assert hass.states.get(DECISION).attributes["unplugged_preview"]["windows"] == []


@pytest.mark.skipif(not which("node"), reason="Node is needed to execute the Lovelace chart generators")
async def test_chart_plots_normalized_intervals_and_preview_without_filling_gaps(hass, freezer, hass_ws_client):
    await hass.config.async_set_time_zone("Europe/Copenhagen")
    assert await async_setup_component(hass, "lovelace", {})
    client = await hass_ws_client(hass)
    freezer.move_to("2026-10-25T00:00:00Z")
    hass.states.async_set(SOURCE, "999", {"today": [
        slot("2026-10-25T02:00:00+01:00", "2026-10-25T02:15:00+01:00", -0.5),
        slot("2026-10-25T02:15:00+02:00", "2026-10-25T02:30:00+02:00", "unknown"),
        slot("2026-10-25T02:00:00+02:00", "2026-10-25T02:15:00+02:00", 1),
        slot("2026-10-25T02:15:00+01:00", "2026-10-25T02:30:00+01:00", 0),
        slot("2026-10-27T02:00:00Z", "2026-10-27T02:15:00Z", 100),
    ]})
    entry = MockConfigEntry(domain=DOMAIN, version=2, data={**BASIC, "price_sensor": SOURCE},
                            options={"price_ceiling_dkk_per_kwh": 0})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await client.send_json_auto_id({"type": "lovelace/config", "url_path": "ev-charge-planner"})
    config = (await client.receive_json())["result"]
    chart = next(card for section in config["views"][0]["sections"] for card in section["cards"]
                 if card["type"] == "custom:apexcharts-card")
    assert chart["now"]["show"]
    assert chart["apex_config"]["xaxis"]["labels"]["datetimeUTC"] is False
    assert [series["type"] for series in chart["series"]] == ["column", "area", "area"]
    assert chart["apex_config"]["tooltip"]["enabledOnSeries"] == [0]
    assert all(series["extend_to"] is False for series in chart["series"])
    epoch = int(utcnow().timestamp() * 1000)
    quarter = 15 * 60 * 1000
    data = {
        "states": {PRICES: dict(hass.states.get(PRICES).attributes), DECISION: {
            "departure_deadline": "2026-10-25T02:00:00Z",
            "departure_windows": [
                slot("2026-10-25T00:00:00Z", "2026-10-25T00:15:00Z", 1),
                slot("2026-10-25T00:15:00Z", "2026-10-25T00:30:00Z", None),
                slot("2026-10-25T01:00:00Z", "2026-10-25T01:15:00Z", -0.5),
            ],
        }}, "chart": chart, "start": epoch,
    }
    for window in data["states"][DECISION]["departure_windows"]:
        window["price_dkk_per_kwh"] = window.pop("price")
    script = """
      const {states, chart, start} = JSON.parse(require('node:fs').readFileSync(0));
      const end = start + 49 * 3600000;
      const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
      const color = eval(`(${chart.apex_config.fill.colors[0].slice(5)})`);
      async function plot(states) {
        return Promise.all(chart.series.map(s =>
          new AsyncFunction('entity', 'start', 'end', 'hass', 'moment', s.data_generator)(
            {attributes: states[s.entity] ?? {}}, new Date(start), new Date(end))));
      }
      function colors(data) {
        return data.map(([x, value], dataPointIndex) => color({value, dataPointIndex, seriesIndex: 0,
          w: {config: {series: [{data}]}}}));
      }
      (async () => {
        const plotData = await plot(states);
        const decision = states[chart.series[1].entity];
        decision.unplugged_preview = {windows: [decision.departure_windows[2]]};
        console.log(JSON.stringify([plotData, await plot(states), await plot({}), colors(plotData[0]),
          colors([[start, -3], [start + 1, -3]]), colors([[start, -1], [start + 1, 0], [start + 2, 1]])]));
      })();
    """
    result = await hass.async_add_executor_job(lambda: subprocess.run(
        ["node", "-e", script], input=json.dumps(data, default=dict),
        text=True, capture_output=True, check=True, timeout=10,
    ))
    (price, proposed, unknown), preview, empty, colors, equal, symmetric = json.loads(result.stdout)
    assert price == [[epoch + quarter // 2, 1], [epoch + 9 * quarter // 2, -0.5],
                     [epoch + 11 * quarter // 2, 0]]
    assert proposed == [[epoch, 1], [epoch + quarter - 1, 1], [epoch + quarter, None],
                        [epoch + 4 * quarter, 1], [epoch + 5 * quarter - 1, 1], [epoch + 5 * quarter, None]]
    assert unknown == [[epoch + quarter, 1], [epoch + 2 * quarter - 1, 1], [epoch + 2 * quarter, None]]
    assert preview == [price, proposed[3:], []]
    assert empty == [[], [], []]
    blue, purple, red = "rgb(37, 99, 235)", "rgb(147, 51, 234)", "rgb(220, 38, 38)"
    assert colors == [red, blue, "rgb(110, 67, 234)"]
    assert equal == [purple, purple]
    assert symmetric == [blue, purple, red]
