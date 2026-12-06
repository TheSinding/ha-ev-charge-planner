# 08: Diagnostic dashboard

**What to build:** Use standard HA cards to understand why the car is waiting or charging, when it would finish, and what limits are binding.

**Blocked by:** 03 — Routine grid top-up; 04 — Required Full Departure; 06 — Manual Override; 07 — Shadow current decision.

**Status:** implemented; verified locally in shadow

- [x] Decision now and Upcoming plan show shadow/active state, write capability, controls, targets, explanation, charging windows, start/finish estimates, grid kWh and cost, measured solar progress, gaps, and deadline risk. The local smoke test covers shadow; no active controller was enabled.
- [x] Current and safety shows connectivity, battery, charger and grid power, Solar Surplus, all three house phase currents, requested versus applied current, binding constraint, and stale inputs. Heartbeat, watchdog, and last confirmed action are marked not applicable when unavailable in shadow.
- [x] Pilot check lets an operator explain a wait, identify the latest safe start, and explain a proposed reduction without issuing a command. All shadow recommendations are hypothetical; use Recorder and Logbook rather than a new store.

**Verification:** In-process HA Core with synthetic inputs loaded the native dashboard YAML and rendered its templates. Checked a routine wait, a Full by deadline with missing prices and a local-time latest safe start, observed battery and solar progress reducing planned grid energy, and an L2-driven 16 A → 9 A hypothetical reduction. Decision now preserves the policy explanation when only current is reduced, distinguishes L2 and stale-telemetry safety pauses from the underlying reserve policy, and still explains Manual Override: Pause as a policy decision. No charger calls, deployment, or live changes.

**Gaps:** Browser layout and controls, Recorder/Logbook playback, active-state status sources, real tariffs and telemetry, and the operator walkthrough on live shadow HA remain unverified. Dashboard installation and real-session calibration are separate tickets.
