# 09: Shadow deployment on the real HA instance

**What to build:** Review the Charge Controller on the real Home Assistant instance without handing it control of the car.

**Blocked by:** 08 — Diagnostic dashboard.

**Status:** ready-for-agent

- [ ] Verify read-only telemetry and final quarter-hour prices from the configured price sensor appear in the entities and sidebar dashboard. Confirm unpublished slots show as gaps.
- [ ] Verify the integration makes no charger actuator calls. Leave existing charging and current-limiting automations in their current states.
- [ ] Review the dashboard with the operator before starting calibration.
