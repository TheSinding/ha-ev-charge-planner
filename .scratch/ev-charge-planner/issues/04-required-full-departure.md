# 04: Required Full Departure (Full by)

**What to build:** Set a one-off Full by date and time in HA and see how the car would reach 100%, including what happens if prices are missing or the deadline is already infeasible.

**Blocked by:** 02 — Timestamped grid price slots.

**Status:** implemented; verified locally in shadow mode

- [x] The request expires at departure. The planner accepts a source-independent target and deadline; an alarm source is not part of this ticket.
- [x] The planner picks the cheapest adequate known slots, including split windows, regardless of the routine ceiling. Forecast solar does not count toward feasibility.
- [x] Using configured wall energy per percentage point, a conservative achievable charging rate, and a finish allowance, HA shows the latest safe start and predicted finish. Missing prices do not delay charging past the latest safe start.
- [x] An infeasible deadline is flagged and the recommendation is to charge as soon as eligible, subject to safety and Pause when those features are available. No commands are sent.

**Local verification:** Pure planner tests exercise split and expensive windows, reserve priority, missing prices, infeasibility and eligibility, expiry, observed battery progress, negative prices, and both Copenhagen clock changes. The in-process HA smoke tests use a native date/time helper, synthetic telemetry, and simulated Nord Pool responses. They verify timed replanning and expiry, visible estimates and risk, measured solar progress, and no integration service calls other than the read-only Nord Pool price action.

**Verification gaps:** No live HA or hardware, HACS install, browser UI, real tariff feeds, or timing calibration against real EV charging sessions were verified. The native helper’s picker was not tested during either clock change; the planner’s elapsed-time math was. Manual Pause, phase safety, the active writer, and the watchdog are later tickets and were neither exercised nor enabled here.
