# 06: Manual Override — Automatic, Charge now, Pause

**What to build:** See how Automatic, Charge now, and Pause change the shadow recommendation, including when a Required Full Departure is at risk.

**Blocked by:** 04 — Required Full Departure (Full by).

**Status:** implemented; locally verified in shadow mode

- [x] HA exposes the three modes. Automatic returns control to the planner; Charge now bypasses price and solar waiting but retains the routine or departure target and existing eligibility checks. It does not change any electrical limits or issue commands.
- [x] Pause recommends no start and pausing an observed ongoing session. A confirmed unplug or choosing Automatic ends Pause; unavailable plug data does not.
- [x] An infeasible Full by while paused raises a persistent HA notification without overriding Pause. Local HA smoke tests observe zero integration service calls during override changes, unplug and notification.

**Verification:** Red–green at the public plan/action/reason seam and the in-process HA seam with simulated telemetry and time. The HA smoke tests exercise the native select and read notifications via HA's websocket API. No live HA changes or charger services were used. Live UI, telemetry/freshness, electrical headroom enforcement (ticket 07), writer/watchdog behavior (tickets 11/12), and hardware responses were not verified by this ticket. No writer or watchdog was added or enabled.
