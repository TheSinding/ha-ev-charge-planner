---
status: ready-for-agent
---

# 0001 — EV Charge Planner

**Current state:** The integration supports local shadow-mode verification. Live rollout and cutover are not authorized by this issue. Existing charging and current-limiting automations remain in control.

## References

- [Current price input and preview design](../superpowers/specs/ev-charge-planner-pricing-and-preview-design.md)
- [Original implementation spec](../superpowers/specs/2026-12-03-ev-charge-planner-implementation-spec.md)
- [Approved design and diagnostic dashboard](../superpowers/specs/2026-12-03-ev-charge-planner-design.md)
- [ADR: one current writer and a stop-only HA watchdog](../adr/0001-single-owner-of-car-charging-current.md)

## Implementation checklist

- [x] Build and test the standalone planner against the approved charging and deadline rules.
- [x] Add the HACS integration and read-only HA inputs, including a configurable price sensor.
- [x] Add the native diagnostic dashboard; verify shadow mode sends no charger commands.
- [ ] Compare shadow recommendations to real sessions and calibrate energy and charging-rate estimates.
- [x] Build and test current control and the native stop-only watchdog with simulated inputs.
- [ ] Obtain explicit cutover approval, disable competing writers, and verify the first automatic session. Keep rollback available.

The first rollout ends at shadow mode. Do not enable automatic charger commands as part of that rollout.
