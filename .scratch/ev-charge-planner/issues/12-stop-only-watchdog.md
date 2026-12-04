# 12: Stop-only watchdog

**What to build:** Verify that a separate native HA watchdog can stop charging after Charge Controller failure without ever starting a session or raising current.

**Blocked by:** 11 — Active current writer, built but disabled.

**Status:** implemented and verified locally with simulated services only.

- [x] Expired heartbeat stops a solar-only session. Only a verified, already-running Required Full Departure continues at its last applied limit; subsequent stale local readings stop it. A changed or unverified session, missing decision, and routine grid charge cannot qualify.
- [x] Stale or unsafe local telemetry requests a stop. A raised service error or return without valid new idle and zero-draw readback produces a persistent notification and a stop retry. Confirmed stops do not retry.
- [x] The native YAML ships disabled and is not installed by the integration. In-process HA Core exercises its own schedule, native script, service and notification boundaries with simulated telemetry and services. Default shadow sends no commands even with simulated writer services present. No live HA changes, controls, or deployment were performed.

**Local verification:** 152 tests passed with the offline README command. Red tests showed the missing automation, missing safe-departure continuation, missing failure notification, missing running-session evidence on the public decision, and missing watchdog status when the controller is absent. Green tests use only the public decisions and local HA smoke seams, including the shipped dashboard template.

**Verification gaps:** No real stop script, hardware acknowledgements, entity mapping or report cadence, configured caps, dashboard UI, or cutover/rollback were verified. The watchdog survives controller loss while HA Core and local signals are available, not an HA Core outage. See the README for the local binding contract and remaining cutover checks.
