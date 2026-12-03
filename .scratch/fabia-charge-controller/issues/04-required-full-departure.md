# 04: Required Full Departure (Full by)

**What to build:** Set a one-off Full by date and time in HA and see how Fabia would reach 100%, including what happens if prices are missing or the deadline is already infeasible.

**Blocked by:** 02 — Timestamped grid price slots.

**Status:** ready-for-agent

- [ ] The request expires at departure. The planner accepts a source-independent target and deadline; an alarm source is not part of this ticket.
- [ ] The planner picks the cheapest adequate known slots, including split windows, regardless of the routine ceiling. Forecast solar does not count toward feasibility.
- [ ] Using configured wall energy per percentage point, a conservative achievable charging rate, and a finish allowance, HA shows the latest safe start and predicted finish. Missing prices do not delay charging past the latest safe start.
- [ ] An infeasible deadline is flagged and the recommendation is to charge as soon as eligible, subject to safety and Pause when those features are available. No commands are sent.
