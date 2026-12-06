# 13: Approved cutover to the Charge Controller

**What to build:** In an agreed window, hand control of the car to the Charge Controller as the sole current writer, with an independent stop-only watchdog and a verified rollback path.

**Blocked by:** 10 — Calibration from real shadow sessions; 11 — Active current writer, built but disabled; 12 — Stop-only watchdog; explicit operator approval.

**Status:** ready-for-agent

**Rollout gate:** Outside the first rollout. Do not enable commands without explicit approval and an agreed cutover window.

- [ ] Verify the watchdog without driving the physical charger and confirm that calibration and safety checks passed.
- [ ] Record existing settings and disable competing start/current writers before enabling new writes. Keep hardware limits and the vehicle-set target in place.
- [ ] Verify the first automatic session with the operator. If rolling back, confirm the new writer has stopped issuing commands before restoring the old writers.
