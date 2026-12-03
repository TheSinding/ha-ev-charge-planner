# Fabia Charge Controller

A shadow-only Home Assistant custom integration for Fabia’s 45% Minimum Charge Reserve. It reads existing entities and publishes a hypothetical decision; it has no charger controls and does not change existing automations. Do not wire automations to the recommendation sensor during shadow rollout.

## Install and configure

1. In HACS, add the GitHub repository containing this integration as a custom repository in the **Integration** category. Download **Fabia Charge Controller**, then restart Home Assistant. For a local checkout, instead copy `custom_components/fabia_charge_controller/` into HA’s `config/custom_components/` and restart. The declared minimum HA version is 2026.2.3.
2. Go to **Settings → Devices & services → Add integration → Fabia Charge Controller**. Select three existing entities:

   | Input | State expected |
   | --- | --- |
   | Battery | A sensor with a numeric state from 0 to 100, expressed in percent (e.g. `44`, not `44%`). |
   | At home | A binary sensor (`on` at home), or a device tracker (`home` at home, `not_home` away). |
   | Plugged in | A binary sensor (`on` when plugged in, `off` otherwise). |

   If a source uses different states, map it to one of these forms with a read-only Template helper. Missing, unknown, unavailable, or unexpected values never produce a start recommendation. The adapter uses the reported HA state; it does not independently verify its age. Configure the source or template to report unavailable if its telemetry cannot be trusted.
3. In **Developer tools → States**, find `sensor.fabia_charge_decision`. At 44% with Fabia at home and plugged in, it shows `would_charge_now`; at 45% or with any unverified input it shows `would_wait`. Attributes show `mode: shadow`, `hypothetical: true`, the reason, and the 45% target.

## Local verification

With [uv](https://docs.astral.sh/uv/) installed, run from the repository root:

```sh
uvx --python 3.13 --with pytest-homeassistant-custom-component==0.13.316 python -m pytest -q
```

The first run may download test dependencies from PyPI. Add `--offline` after `uvx` once cached. The suite runs the pure reserve planner and loads the integration into an in-process HA Core 2026.2.3 with synthetic telemetry and local test automations. IP sockets are disabled during tests; no HA server, credentials, or hardware are needed. The smoke test checks the setup flow, state updates, unload, zero service calls, and unchanged on/off states for the test automations. It does not verify a HACS download, a browser session, or Fabia’s real telemetry or automations.
