# 05: Solar Surplus routine charging

**What to build:** See when measured Solar Surplus would let Fabia charge toward its Routine Charge Target without deliberately importing grid energy.

**Blocked by:** 01 — Shadow decision for reserve restoration.

**Status:** ready-for-agent

- [ ] Estimate surplus available to Fabia from signed grid power and the car’s existing draw.
- [ ] Recommend a solar-only start only after sustained usable surplus; recommend pausing when continuing would deliberately import and avoid rapid restarts.
- [ ] Observed charging progress reduces remaining energy at the next replan. Show measured surplus and the reason for the recommendation without claiming an export saving amount.
