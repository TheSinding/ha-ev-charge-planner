# 03: Routine grid top-up under a price ceiling

**What to build:** Set an optional VAT-inclusive routine grid price ceiling in HA and see when the Charge Controller would buy grid energy toward the 80% Routine Charge Target.

**Blocked by:** 02 — Timestamped grid price slots.

**Status:** verified locally in shadow mode

- [x] Above the Minimum Charge Reserve, routine grid windows use the cheapest known eligible slots at or under the ceiling; negative prices are valid.
- [x] If the ceiling is unset or no slot qualifies, no routine grid start is recommended.
- [x] HA shows the proposed windows, estimated energy needed and grid cost. Incomplete pricing is explicitly marked, not presented as an exact estimate.

**Verification:** The public planner and local HA smoke test cover split windows, an inclusive ceiling, negative prices, clipped and missing slots, setting and clearing the ceiling, and the transition at a scheduled start. The HA smoke allows only a simulated read-only Nord Pool service. The public planner checks verify that qualified Solar Surplus takes precedence, that an open −0.50 DKK/kWh window under a 0 DKK/kWh ceiling stays selected when charging begins importing, and that charging pauses after the window ends if the next eligible window is still in the future. No live HA, actuators, deployments, writer or watchdog were used.

**Gaps:** Live tariff/feed coverage, HACS installation, and wall-energy and timing calibration against real EV charging sessions were not verified. The smoke checks HA entity state and options-flow data, not the browser UI or the separate dashboard ticket.
