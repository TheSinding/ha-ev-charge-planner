# 08: Diagnostic dashboard

**What to build:** Use standard HA cards to understand why Fabia is waiting or charging, when it would finish, and what limits are binding.

**Blocked by:** 03 — Routine grid top-up; 04 — Required Full Departure; 06 — Manual Override; 07 — Shadow current decision.

**Status:** ready-for-agent

- [ ] Decision now and Upcoming plan show shadow/active state, write capability, controls, targets, explanation, charging windows, start/finish estimates, grid kWh and cost, measured solar progress, gaps, and deadline risk.
- [ ] Current and safety shows connectivity, battery, charger and grid power, Solar Surplus, all three house phase currents, requested versus applied current, binding constraint, and stale inputs. Heartbeat, watchdog, and last confirmed action are marked not applicable when unavailable in shadow.
- [ ] Pilot check lets an operator explain a wait, identify the latest safe start, and explain a proposed reduction without issuing a command. All shadow recommendations are hypothetical; use Recorder and Logbook rather than a new store.
