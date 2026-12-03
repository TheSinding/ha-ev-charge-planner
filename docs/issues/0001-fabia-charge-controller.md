---
status: ready-for-agent
---

# 0001 — Fabia Charge Controller

**Current state:** Design and implementation spec approved for a shadow-mode rollout. Implementation has not started. Existing charging and current-limiting automations remain in control.

## References

- [Implementation spec](../superpowers/specs/2026-12-03-fabia-charge-controller-implementation-spec.md)
- [Approved design and diagnostic dashboard](../superpowers/specs/2026-12-03-fabia-charge-controller-design.md)
- [ADR: one current writer and a stop-only HA watchdog](../adr/0001-single-owner-of-car-charging-current.md)

## Implementation checklist

- [ ] Build and test the standalone planner against the approved charging and deadline rules.
- [ ] Add the HACS integration and read-only HA inputs, including future Nord Pool prices and Flow Elnet tariff slots.
- [ ] Add the native diagnostic dashboard; verify shadow mode sends no charger commands.
- [ ] Compare shadow recommendations to real sessions and calibrate energy and charging-rate estimates.
- [ ] Build and test current control and the native stop-only watchdog with simulated inputs.
- [ ] Obtain explicit cutover approval, disable competing writers, and verify the first automatic session. Keep rollback available.

The first rollout ends at shadow mode. Do not enable automatic charger commands as part of that rollout.
