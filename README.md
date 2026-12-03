# Fabia Charge Controller

A shadow-only Home Assistant custom integration for Fabia’s 45% Minimum Charge Reserve and optional Solar Surplus or price-limited grid charging toward the 80% Routine Charge Target. It reads existing entities and publishes a hypothetical decision; it has no charger controls and does not change existing automations. Do not wire automations to the recommendation sensor during shadow rollout.

## Install and configure

1. In HACS, add the GitHub repository containing this integration as a custom repository in the **Integration** category. Download **Fabia Charge Controller**, then restart Home Assistant. For a local checkout, instead copy `custom_components/fabia_charge_controller/` into HA’s `config/custom_components/` and restart. The declared minimum HA version is 2026.2.3.
2. Go to **Settings → Devices & services → Add integration → Fabia Charge Controller**. Select these three required entities:

   | Input | State expected |
   | --- | --- |
   | Battery | A sensor with a numeric state from 0 to 100, expressed in percent (e.g. `44`, not `44%`). |
   | At home | A binary sensor (`on` at home), or a device tracker (`home` at home, `not_home` away). |
   | Plugged in | A binary sensor (`on` when plugged in, `off` otherwise). |

   If a source uses different states, map it with a read-only Template helper. Configure these three sources or templates to report unavailable when their readings cannot be trusted; the adapter does not independently verify their age.
3. For Solar Surplus, fill in all four optional fields. Leave them blank to disable solar recommendations. For an existing reserve-only entry, remove and re-add the integration to configure solar.

   | Input | Local configuration |
   | --- | --- |
   | Signed grid power | Net whole-home grid power **including** Fabia, positive for import and negative for export. Use a read-only Template helper to invert the sign if needed. |
   | Fabia charging power | Fabia’s measured charging draw, positive while charging and zero when idle; exclude standby and other loads. |
   | Minimum Solar Surplus for a start | Set a locally measured, conservative minimum charging power in W. This is a start threshold, not a phase or headroom check. |
   | Calibrated wall energy per battery percentage point | Use charger-side kWh delivered divided by observed percentage points gained in a representative session (e.g. 4 kWh for 10 percentage points gives `0.4`). |

   Both power sensors must report `W` or `kW` and refresh at least every 60 seconds, even if the value is unchanged. The decision checks report age on updates and every 15 seconds. Have sources mark bad underlying readings unavailable rather than repeatedly reporting cached values. Missing, invalid or stale power is not usable surplus.
4. In **Developer tools → States**, find `sensor.fabia_charge_decision`. Below 45% with a verified home connection, it shows `would_charge_now` regardless of solar. Between 45% and 80% with solar configured, `would_charge_solar` requires two minutes of usable surplus; a dip resets qualification. An observed charge may show `would_continue_solar` if it is not importing, or `would_pause` if continuing at the observed draw would import. At 80%, it no longer recommends charging. The sensor always shows `mode: shadow`, `hypothetical: true`, a reason and the target. For eligible observations with solar configured it also shows `solar_surplus_w` (Fabia draw minus signed grid power, floored at zero) and `remaining_wall_kwh` (from the latest battery percentage to the current target). Unavailable estimates are not shown as zero. Per-phase current recommendations and export savings are not estimated.

## Routine grid top-up

Under the integration’s **Configure** options, enter a VAT-inclusive price ceiling in DKK/kWh (negative and zero values are valid). Leave it blank to disable routine grid recommendations. If solar is configured, the grid estimate reuses its wall-energy calibration. Otherwise, enter a measured or validated wall-energy estimate in kWh per **battery percentage point**; if unset, routine grid windows are not estimated. Shadow estimates use a conservative 4.1 kW charging rate, not the charger's maximum power.

From 45% up to the 80% Routine Charge Target, the decision sensor prefers sustained Solar Surplus and otherwise proposes the cheapest known windows at or below your ceiling. It shows the windows, estimated wall energy still needed, next start, and a finish estimate only if the selected windows can cover the remaining energy. `estimated_priced_windows_cost_dkk` covers only the proposed grid windows; if `price_coverage_complete` is false, other hours are unknown, and the cost is not an estimate for the entire top-up. No priced windows means no cost estimate, not zero cost.

## Upcoming grid prices

`sensor.fabia_grid_prices` shows the count of fully priced slots from now through the end of tomorrow in Copenhagen. Its `slots` preserve Nord Pool's published start/end times in UTC and report VAT-inclusive `price_dkk_per_kwh` (or `null`). `coverage_window` defines the horizon and `gaps` lists intervals without a complete price, including unpublished hours. A count of zero means no known slots, not free energy.

The sensor refreshes on setup and every 15 minutes. It requires one configured Nord Pool integration entry and uses only its read-only `get_prices_for_date` action for DK1 in DKK. Flow Elnet tariffs come from `sensor.flow_elnet_tariff_cache` (`records`), not the live price sensor. Provide verified additional rates through a read-only sensor named `sensor.fabia_grid_variable_rates`, with an available state and a `records` attribute containing a list of mappings:

| Record field | Expected value |
| --- | --- |
| `valid_from`, `valid_to` | ISO 8601 timestamps with UTC offsets; start inclusive, end exclusive. Use only a verified effective period. |
| `energinet_system`, `energinet_transmission` | Each applicable Energinet variable rate in DKK/kWh excluding VAT. |
| `ewii_variable` | Sum of the applicable EWII variable per-kWh charges in DKK/kWh excluding VAT. |

Do not include fixed subscriptions or separately assessed invoice tax. The controller adds 25% VAT once to the spot price (converted from DKK/MWh) and the pre-VAT variable charges. No Energinet or EWII rate values are bundled; missing, expired, or ambiguous inputs remain unknown. Prices do not change the reserve recommendation or control charging.

## Local verification

With [uv](https://docs.astral.sh/uv/) installed, run from the repository root:

```sh
uvx --python 3.13 --with pytest-homeassistant-custom-component==0.13.316 --with pynordpool==0.3.2 python -m pytest -q
```

The first run may download test dependencies from PyPI. Add `--offline` after `uvx` once cached. The suite runs the pure planner and loads the integration into an in-process HA Core 2026.2.3 with synthetic telemetry, simulated Nord Pool responses, and local test automations. IP sockets are disabled during tests; no HA server, credentials, or hardware are needed. The decision smoke tests check the setup flow, state updates, solar qualification (including dips reported in a burst), expiry, observed battery progress, routine price options and scheduled windows, unload, zero service calls without Nord Pool, and unchanged on/off states for the test automations. The price tests allow only the read-only Nord Pool price action, using its real HA action schema with simulated responses. These tests do not verify a HACS download, a browser session, the live tariff and rate feeds, or Fabia’s real telemetry, calibration or automations.
