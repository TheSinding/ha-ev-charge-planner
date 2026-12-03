# 12: Stop-only watchdog

**What to build:** Verify that a separate native HA watchdog can stop charging after Charge Controller failure without ever starting a session or raising current.

**Blocked by:** 11 — Active current writer, built but disabled.

**Status:** ready-for-agent

- [ ] Simulate heartbeat loss: stop a solar-only session. An already-running Required Full Departure session may continue at its last applied limit only while fresh local phase, location, and connection readings verify it remains within bounds.
- [ ] Simulate stale or unsafe readings and failed stop commands. Stop when safety cannot be established and surface failed stops to the operator.
- [ ] Verify watchdog behavior without driving the physical charger. Do not enable live actuation as part of this ticket.
