# 07: Current decision in shadow mode

**What to build:** See what current the Charge Controller would request, what the charger actually applies, and why the two differ.

**Blocked by:** 05 — Solar Surplus routine charging.

**Status:** implemented; verified locally with synthetic observations

- [x] Combine solar or grid policy with the busiest house phase, actual charging phases and draw, and the configured equipment and vehicle caps. Never assume 32 A is available.
- [x] Reduce above 28 A on any phase; recover only below 26 A, by at most 1 A per two minutes, and never raise current on stale measurements.
- [x] If 6 A is unsafe, recommend a pause immediately. Show requested and applied current and the binding constraint. Test these decisions without actuation.

**Local verification:** `tests/test_current.py` exercises the public policy-plan-to-current decision with grid/reserve and Solar Surplus observations. `tests/test_home_assistant.py` checks the shadow entity in local HA Core with synthetic telemetry and asserts zero service calls in the current smoke test.

**Verification gaps:** No live HA access or changes. Fabia's actual phase mapping, applied-limit semantics, report freshness, voltage bound, and equipment/vehicle caps still need verification against real sessions in the read-only rollout. No writer or watchdog was added or enabled by this ticket.
