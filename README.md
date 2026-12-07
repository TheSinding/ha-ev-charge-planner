# EV Charge Planner

A Home Assistant custom integration for a car’s 45% Minimum Charge Reserve, Solar Surplus or price-limited grid charging toward the 80% Routine Charge Target, and one-off Required Full Departures. A normal installation is read-only: it publishes hypothetical decisions and leaves existing automations alone. The local test suite separately exercises an explicitly bound writer with simulated services. No charger scripts or activation control ship with the normal install. Do not wire automations to the recommendation sensor during shadow rollout.

## Install and configure

1. In HACS, add the GitHub repository containing this integration as a custom repository in the **Integration** category. Download **EV Charge Planner**, then restart Home Assistant. For a local checkout, instead copy `custom_components/ev_charge_planner/` into HA’s `config/custom_components/` and restart. The declared minimum HA version is 2026.2.3.
2. Go to **Settings → Devices & services → Add integration → EV Charge Planner**. Select these four required entities:

   | Input | State expected |
   | --- | --- |
   | Battery | A sensor with a numeric state from 0 to 100, expressed in percent (e.g. `44`, not `44%`). |
   | At home | A binary sensor (`on` at home), or a device tracker (`home` at home, `not_home` away). |
   | Plugged in | A binary sensor (`on` when plugged in, `off` otherwise). |
   | Grid prices | A sensor supplying final quarter-hour prices in its `today` and `tomorrow` attributes (see [price input](#upcoming-grid-prices)). It can be unavailable or unpublished when selected. |

   If a source uses different states, map it with a read-only Template helper. Battery, location, and plug must report genuine readings at least every 60 seconds, even if unchanged. Both shadow and active decisions reject reports older than 60 seconds and recheck age every 15 seconds as well as on updates. Mark untrusted upstream data unavailable; do not make cached values look fresh by republishing them.
3. In **Configure**, fill in all four optional fields if you want Solar Surplus planning. To recognize an ongoing charge without enabling solar planning, fill in only **EV charging power**. Solar and current telemetry are not needed for price planning or the preview.

   | Input | Local configuration |
   | --- | --- |
   | Signed grid power | Net whole-home grid power **including the car’s draw**, positive for import and negative for export. Use a read-only Template helper to invert the sign if needed. |
   | EV charging power | the car’s measured charging draw, positive while charging and zero when idle; exclude standby and other loads. |
   | Minimum Solar Surplus for a start | Set a locally measured, conservative minimum charging power in W. This is a start threshold, not a phase or headroom check. |
   | Calibrated wall energy per battery percentage point | Use charger-side kWh delivered divided by observed percentage points gained in a representative session (e.g. 4 kWh for 10 percentage points gives `0.4`). |

   Both power sensors must report `W` or `kW` and refresh at least every 60 seconds, even if the value is unchanged. The decision checks report age on updates and every 15 seconds. Have sources mark bad underlying readings unavailable rather than repeatedly reporting cached values. Missing, invalid or stale power is not usable surplus.
4. In **Developer tools → States**, find `sensor.ev_charge_planner_charge_decision`. Below 45% with a verified home connection, it shows `would_charge_now` regardless of solar. Between 45% and 80% with solar configured, `would_charge_solar` requires two minutes of usable surplus; a dip resets qualification. An observed charge may show `would_continue_solar` if it is not importing, or `would_pause` if continuing at the observed draw would import and no selected grid window is open. Routine recommendations stop at 80%. The sensor always shows `mode: shadow`, `hypothetical: true`, a reason and the target. For eligible observations with solar configured it also shows `solar_surplus_w` (EV draw minus signed grid power, floored at zero) and `remaining_wall_kwh` (from the latest battery percentage to the current target). Unavailable estimates are not shown as zero. No export savings are estimated.

## Routine grid top-up

Under the integration’s **Configure** options, enter a VAT-inclusive price ceiling in DKK/kWh (negative and zero values are valid). Leave it blank to disable routine grid recommendations. If solar is configured, the grid estimate reuses its wall-energy calibration. Otherwise, enter a measured or validated wall-energy estimate in kWh per **battery percentage point**; if unset, routine grid windows are not estimated. Shadow estimates use a conservative 4.1 kW charging rate, not the charger's maximum power.

From 45% up to the 80% Routine Charge Target, the decision sensor prefers sustained Solar Surplus and otherwise proposes the cheapest known windows at or below your ceiling. It shows the windows, estimated wall energy still needed, next start, and a finish estimate only if the selected windows can cover the remaining energy. `estimated_priced_windows_cost_dkk` covers only the proposed grid windows; if `price_coverage_complete` is false, other hours are unknown, and the cost is not an estimate for the entire top-up. No priced windows means no cost estimate, not zero cost.

### Optional shadow current recommendations

In a shadow installation, fill in all seven current fields in **Configure**, or leave them blank to keep policy-only recommendations. This does not enable charger commands or change automations. If a writer binding is already present, Configure cannot add or remove the current configuration; use the approved cutover or rollback process.

| Input | Local configuration |
| --- | --- |
| House L1, L2, L3 current | Three nonnegative phase-current readings in `A`, including the car's draw. Match the charger phase order. |
| Applied charger current | A read-only sensor in `A` whose state is the charger's currently applied per-phase limit (not measured draw). Give it a `phase_draw_a` attribute: a three-element list of measured amperages in L1/L2/L3 order, using `null` only for phases the car will not use. Use `0` for an active phase that is idle. Match the phases expected for the next start; mark the sensor unavailable if they are unknown. |
| Equipment and vehicle caps | Verified per-phase limits in `A`. The equipment cap must not exceed the existing configured equipment ceiling; the recommendation is also capped at 32 A. |
| Maximum phase voltage | A verified conservative upper bound in `V` for converting Solar Surplus to current on the actual charging phases. |

Each current sensor must refresh at least every 60 seconds, even if unchanged. If a read-only Template helper combines several sources, mark it unavailable when **any** source is stale or unverified. Missing or stale current telemetry is not headroom.

With these inputs, the decision publishes `requested_current_a` (hypothetical; `0` means no charging), `applied_current_a` (observed, or `null`), and `current_binding_constraint` (e.g. `house_phase_l2`, `solar_surplus`, `vehicle_cap`, or `recovery_delay`). It reduces the request when a phase exceeds 28 A and immediately recommends pausing if 6 A is unsafe. A start or restart begins at 6 A; above that, recovery needs all three phases below 26 A and is limited to 1 A per two minutes. Solar-only recommendations also stay within the measured surplus including the car's existing draw. These are shadow recommendations, not a replacement for the existing limiter.

## Upcoming grid prices

Select any sensor whose `today` and `tomorrow` attributes are lists of records like this:

```json
{"start": "2026-12-03T08:15:00+01:00", "end": "2026-12-03T08:30:00+01:00", "price": -0.25}
```

Each record gives a start and exclusive end as ISO 8601 times with explicit UTC offsets (`Z` also works), and a finite numeric **final** price in DKK/kWh, including any applicable per-kWh charges and VAT. No provider, tariff lookup, separate service call, or additional markup is required. Zero and negative prices are valid. The planner uses actual instants, not list indices or a fixed day length. Bad timestamps, overlapping intervals, invalid prices, and unpublished or unavailable data leave gaps, not free energy.

The integration’s **EV Charge Planner Grid Prices** sensor (normally `sensor.ev_charge_planner_grid_prices`) shows a count of upcoming known slots, with UTC bounds and `price_dkk_per_kwh` in its `slots` attribute. `coverage_window` covers at least through the end of tomorrow in Home Assistant’s local timezone, and `gaps` lists intervals without a known price. Source changes refresh this snapshot and both grid planners immediately. Use **Configure** to change the source on the same entry.

### Upgrading an existing entry

If no price sensor is selected, **Settings → Repairs** prompts you to choose one in **Configure**; do not reinstall. Previous settings, Manual Override, existing entity IDs, the existing Full by helper and any private writer binding are retained. The bundled dashboard uses the retained IDs; existing charging automations are not rewritten. Don’t replace an installed watchdog or use these instructions to enable charging authority.

## Full by (one-off Required Full Departure)

1. Open the integration’s **Configure** dialog and enter measured wall energy per battery percentage point, a conservative achievable charge rate (not the hardware maximum), and a finish allowance. These estimates have no defaults and do not enable actuation.
2. In **Settings → Devices & services → Helpers**, create a **Date and/or time** helper named **EV Charge Planner Full By** with both date and time and with the entity ID `input_datetime.ev_charge_planner_full_by`. Set it to the desired departure in HA’s local timezone. The planner uses HA’s resolved timestamp; avoid ambiguous or nonexistent local times during clock changes in the picker. Set the helper to a past time to cancel. A request expires automatically at its deadline; the stored helper value is not cleared or rewritten.
3. Both planners use the same published grid price snapshot. The decision sensor shows `departure_deadline`, `latest_safe_start`, `next_start`, `predicted_finish`, `energy_needed_kwh`, `departure_windows`, `deadline_infeasible`, and `estimated_grid_cost_dkk`. `price_coverage_complete` covers the time available for charging before the finish allowance (or through the estimated end of charging if the deadline is infeasible). A window with unknown price is not free; a plan with any unknown window has no total cost estimate.

Below 45%, the reserve still takes priority. For the remaining energy, Full by chooses the cheapest adequate known grid windows without applying a routine ceiling. If known slots cannot cover the required charging time, it keeps those slots and fills only the remaining time with the latest unpriced intervals that fit before the finish allowance. An infeasible departure recommends charging as soon as the car is verifiably home and plugged in and its battery level is known. When configured, measured Solar Surplus may provide charging while the grid plan would wait; only observed battery progress reduces estimated grid need. Forecast solar does not enter the calculation. All recommendations and finish times are hypothetical; they do not prove that the electrical headroom or charge rate is available.

## Manual Override (shadow only)

Use `select.ev_charge_planner_manual_override` to choose **Automatic**, **Charge now**, or **Pause**. The chosen mode appears as `manual_override` on the decision sensor; `mode` remains `shadow`.

- **Automatic** hands the recommendation back to the planner.
- **Charge now** skips price and solar waiting, but still requires a verified home connection and battery level. It targets 80% or the active Full by target. It does not relax electrical limits or enable charging commands.
- **Pause** blocks hypothetical starts and shows `would_pause` if a fresh power reading confirms charging while the car is home and plugged in. Without a trusted reading it shows `would_wait`. A confirmed unplug resets Pause to Automatic; unavailable plug data does not. When a Full by deadline becomes infeasible during Pause, HA shows a persistent notification and leaves Pause in effect.

## Sidebar dashboard

Open **EV Charge Planner** in the Home Assistant sidebar. The [bundled dashboard](custom_components/ev_charge_planner/dashboard.yaml) appears automatically at `/ev-charge-planner` and is removed with the integration. If that path is already claimed, the integration leaves the existing panel untouched and logs a warning.

The dashboard uses native Sections for responsive layout. Its status and Manual Override cards use [Bubble Card v3.4.2](https://github.com/Clooos/Bubble-Card/tree/v3.4.2); its price chart uses [ApexCharts Card v2.2.3](https://github.com/RomRider/apexcharts-card/tree/v2.2.3). These are separate frontend resources, not integration dependencies. If a custom card fails to load, verify that both cards are installed under HACS and that **Settings → Dashboards → ⋮ → Resources** (Advanced Mode) lists `bubble-card.js` and `apexcharts-card.js` as JavaScript modules. The integration does not install or manage those resources. Without them, the planner, native text preview and plug-in nudge, Full by control, and Diagnostics still work.

The dashboard follows registered planner entity IDs, including those retained on upgrade. It reuses the Manual Override select, Full by helper, and integration options. It has no charger actuator buttons and does not enable writes or the watchdog. To customize the layout, create a separate dashboard from the bundled YAML.

- **Charging → Car status:** Check the battery against the 45% reserve and 80% routine target, plus verified location, plug state, and charging power. Charging status needs a configured, fresh EV charging power reading. **Decision now** shows the shadow recommendation and explains any safety pause before the underlying charging-policy reason.
- **Charging → Grid prices:** One stick per published quarter-hour shows the price in DKK/kWh, including negative values. Color is relative to the displayed horizon (blue → purple → red; purple when all prices are equal). Unavailable prices leave gaps, and a separate strip marks proposed windows without recoloring the prices. Gray blocks are unknown-price **Full by** fallback time, not cheap energy. The chart and text use local time; hover a price to see its UTC offset across clock changes.
- **Unplugged preview:** At home, the dashboard estimates what Automatic could schedule if plugged in, including split windows. It uses the Routine Charge Target and routine ceiling, or the 100% Full by policy when applicable. Full by does not use the routine ceiling. With stale battery telemetry or a missing charging estimate, the preview shows only the cheapest eligible known window (including adjacent quarters at the same price), not a full schedule. The text may suggest when to plug in; the preview cannot change the actual charging decision or send commands.
- **Charging → Planning:** Set Manual Override or Full by and check the estimated next start, finish, and grid cost. Unpriced grid energy is not free; a routine estimate covers priced windows only.
- **Diagnostics:** Check the selected windows, Full by latest safe start and deadline risk, price gaps, and electrical readings. Compare requested and applied current and check the binding constraint and meter freshness. The solar-covered power estimate is instantaneous, not accumulated solar kWh. Heartbeat, watchdog, and command confirmation are not applicable in shadow.

The history and Logbook cards use HA Recorder; keep the decision and override entities in Recorder to see their transitions. For numeric telemetry trends, add your configured battery, power and phase-current sources to a native History Graph card, or view them in HA History. There is no separate telemetry store.

## Stop-only watchdog (local verification only)

[`automations/ev_charge_planner_watchdog.yaml`](automations/ev_charge_planner_watchdog.yaml) is a standalone native HA automation, not loaded by HACS or by the integration. By default it has no stop authority, even if HA shows the automation switch as on or someone triggers it manually. Do not install, bind, or enable either the writer or the watchdog on live HA as part of this verification.

The local smoke test explicitly turns on the separate `input_boolean.ev_charge_planner_watchdog_armed` helper. A missing, unavailable, or off helper grants no authority. The native helper is not bundled and must have no forced `initial` state, so HA can restore the operator's on/off choice across Core restarts. Verify both the automation and the helper states in the dashboard. For a separately approved cutover, verify the armed watchdog using simulated services first, and disable competing start/current writers before binding the new writer. For rollback, disable the writer first, then turn the helper off before restoring the old automations. Turning off only the automation is not the approval or rollback gate.

When armed, the watchdog checks every 15 seconds. It treats an active controller heartbeat older than 30 seconds, absent, or invalid as lost. It leaves a verified idle charger alone and requests a stop otherwise, including for Solar Surplus and routine grid sessions. The only exception is an already-drawing Required Full Departure: the last active decision must report `watchdog_required_running`, before the departure deadline, with a matching applied limit and no pending command. Fresh local readbacks must still confirm the same home/plug/session states and safe three-phase load even if the car draws the full applied limit. Nothing in the watchdog can authorize a start or change current.

The local test binds the placeholder `inputs` to simulated entities and one native script that can only stop. For a separately approved cutover, the stop script must be independent of EV Charge Planner, dedicated to stopping the local charger, and safe to retry. Local session, location, connection, applied limit/`phase_draw_a`, and house phase readings must reflect genuine reports at least every 60 seconds, even if unchanged. Do not refresh stale upstream values from cached data. Use the same phase order and verified equipment and vehicle caps as the writer; unbound caps cannot authorize continuation. After requesting a stop, the watchdog requires a fresh idle session report and valid zero phase draw, both reported after the first stop request. Retries do not reset that timestamp. Without proof in 30 seconds it posts a persistent **EV Charge Planner watchdog: stop unconfirmed** notification and retries; a successful service return is not proof of stopping. The alert stays until dismissed. The active writer reports its own unconfirmed stop in the decision sensor and dashboard when its readback deadline is missed, even with a healthy heartbeat.

## Local verification

With [uv](https://docs.astral.sh/uv/) installed, run from the repository root:

```sh
uvx --python 3.13 --with pytest-homeassistant-custom-component==0.13.316 python -m pytest -q
```

The first run may download test dependencies from PyPI. Add `--offline` after `uvx` once cached. The suite runs the pure planner and in-process Home Assistant Core 2026.2.3 with synthetic states, local Lovelace requests and simulated services. It checks offset-aware prices and Copenhagen clock changes, negative prices, gaps and overlapping records, late price updates, upgrade and Configure flows, sidebar lifecycle, and a read-only unplugged preview. With Node.js on `PATH`, it also executes the chart generators and price color callback from the served Lovelace config; without Node.js, that test is skipped. Writer and watchdog tests use simulated bindings, including plugging in after a hypothetical open window to verify that only the actual connection can authorize charging.

These tests do not verify deployment, browser layout or Recorder playback, live price feeds, real script permissions, physical phase mapping, telemetry freshness or calibration. The watchdog cannot protect during a Home Assistant Core outage or replace electrical hardware protections and the vehicle-set charge target. Compare with real sessions during a separately authorized read-only rollout before any cutover.
