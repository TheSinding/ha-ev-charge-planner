# 11: Active current writer — built but disabled

**What to build:** Verify with simulated inputs that the Charge Controller can own start, stop, and current commands after cutover, while the live shadow rollout remains unable to actuate the charger.

**Blocked by:** 06 — Manual Override; 07 — Shadow current decision.

**Status:** ready-for-agent

- [ ] Set and confirm the vehicle target before starting. Start only with verified home, plugged-in and safe inputs, and avoid repeated wake or start requests on unknown input.
- [ ] Test that charging and current commands respect the decision and safety limits, and that shadow mode never issues them.
- [ ] Publish a heartbeat, last applied limit, and last confirmed action for diagnostics and the watchdog. Do not enable the writer on the live instance.
