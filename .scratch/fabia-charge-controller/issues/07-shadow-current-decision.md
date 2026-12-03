# 07: Current decision in shadow mode

**What to build:** See what current the Charge Controller would request, what the charger actually applies, and why the two differ.

**Blocked by:** 05 — Solar Surplus routine charging.

**Status:** ready-for-agent

- [ ] Combine solar or grid policy with the busiest house phase, actual charging phases and draw, and the configured equipment and vehicle caps. Never assume 32 A is available.
- [ ] Reduce above 28 A on any phase; recover only below 26 A, by at most 1 A per two minutes, and never raise current on stale measurements.
- [ ] If 6 A is unsafe, recommend a pause immediately. Show requested and applied current and the binding constraint. Test these decisions without actuation.
