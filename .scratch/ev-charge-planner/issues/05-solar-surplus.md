# 05: Solar Surplus routine charging

**What to build:** See when measured Solar Surplus would let the car charge toward its Routine Charge Target without deliberately importing grid energy.

**Blocked by:** 01 — Shadow decision for reserve restoration.

**Status:** done

- [x] Estimate surplus available to the car from signed grid power and the car’s existing draw.
- [x] Recommend a solar-only start only after sustained usable surplus; recommend pausing when continuing would deliberately import and avoid rapid restarts.
- [x] Observed charging progress reduces remaining energy at the next replan. Show measured surplus and the reason for the recommendation without claiming an export saving amount.

**Verified locally:** Planner and in-process Home Assistant tests cover the reserve path, solar qualification and pauses, unavailable/stale power, observed battery progress, and no service calls. Local configuration is documented in `README.md`. No live HA or hardware was used.
