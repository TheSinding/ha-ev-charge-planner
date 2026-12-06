# 07: Current decision in shadow mode

**What to build:** See what current the Charge Controller would request, what the charger actually applies, and why the two differ.

**Blocked by:** 05 — Solar Surplus routine charging.

**Status:** implemented; verified locally with synthetic observations

- [x] Combine solar or grid policy with the busiest house phase, actual charging phases and draw, and the configured equipment and vehicle caps. Never assume 32 A is available.
- [x] Reduce above 28 A on any phase; recover only below 26 A, by at most 1 A per two minutes, and never raise current on stale measurements.
- [x] If 6 A is unsafe, recommend a pause immediately. Show requested and applied current and the binding constraint. Test these decisions without actuation.

**Local verification:** `tests/test_current.py` exercises the public policy-plan-to-current decision with grid/reserve and Solar Surplus observations. The recovery regression reproduced `charge_now` at 5 A and 0 A before the fix; both cases now recommend a pause at 0 A and retain the observed applied current. The full local planner and in-process HA suite passed 74 tests after merging Full by and Manual Override into the worker branch. The current smoke test in `tests/test_home_assistant.py` uses synthetic telemetry and asserts zero service calls.

**Verification gaps:** No live HA access or changes. The car's actual phase mapping, applied-limit semantics, report freshness, voltage bound, and equipment/vehicle caps still need verification against real sessions in the read-only rollout. No writer or watchdog was added or enabled by this ticket.
