# 03: Routine grid top-up under a price ceiling

**What to build:** Set an optional VAT-inclusive routine grid price ceiling in HA and see when the Charge Controller would buy grid energy toward the 80% Routine Charge Target.

**Blocked by:** 02 — Timestamped grid price slots.

**Status:** verified locally in shadow mode

- [x] Above the Minimum Charge Reserve, routine grid windows use the cheapest known eligible slots at or under the ceiling; negative prices are valid.
- [x] If the ceiling is unset or no slot qualifies, no routine grid start is recommended.
- [x] HA shows the proposed windows, estimated energy needed and grid cost. Incomplete pricing is explicitly marked, not presented as an exact estimate.

**Verification:** The public planner and local HA smoke test cover split windows, an inclusive ceiling, negative prices, clipped and missing slots, setting and clearing the ceiling, and the transition at a scheduled start. The HA smoke allows only a simulated read-only Nord Pool service. The post-merge planner check verifies that qualified Solar Surplus takes precedence over an eligible grid window. No live HA, actuators, deployments, writer or watchdog were used.

**Gaps:** Live tariff/feed coverage, HACS installation, and wall-energy and timing calibration against Fabia sessions were not verified. The smoke checks HA entity state and options-flow data, not the browser UI or the separate dashboard ticket.
