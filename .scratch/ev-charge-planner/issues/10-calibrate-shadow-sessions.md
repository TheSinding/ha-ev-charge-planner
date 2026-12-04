# 10: Calibration from real shadow sessions

**What to build:** Compare shadow recommendations with several real Fabia charging sessions and verify that the estimated energy and timing are suitable for later cutover.

**Blocked by:** 09 — Shadow deployment on the real HA instance.

**Status:** ready-for-agent

**Operator involvement:** Requires real charging sessions and operator review; this cannot be completed from simulated data alone.

- [ ] Compare proposed start, energy, and finish with actual wall energy and battery progress across several sessions; record and validate wall energy per percentage point, a conservative achievable rate, and the finish allowance.
- [ ] Exercise unplug and stale-data scenarios and confirm that the dashboard explains them.
- [ ] Record findings and any remaining blockers; leave existing writers untouched and shadow mode in effect.
