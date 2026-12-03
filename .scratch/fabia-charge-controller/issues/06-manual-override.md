# 06: Manual Override — Automatic, Charge now, Pause

**What to build:** See how Automatic, Charge now, and Pause change the shadow recommendation, including when a Required Full Departure is at risk.

**Blocked by:** 04 — Required Full Departure (Full by).

**Status:** ready-for-agent

- [ ] HA exposes the three modes. Automatic returns control to the planner; Charge now bypasses price and solar waiting but cannot override targets or safety limits.
- [ ] Pause recommends no start and pausing an ongoing session. It ends on unplug or return to Automatic.
- [ ] If Pause makes the deadline infeasible, notify without overriding Pause. Shadow mode issues no charger commands.
