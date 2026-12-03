# 09: Shadow deployment on the real HA instance

**What to build:** Review the Charge Controller on the real Home Assistant instance without handing it control of Fabia.

**Blocked by:** 08 — Diagnostic dashboard.

**Status:** ready-for-agent

- [ ] Verify real read-only telemetry and tariff inputs appear in the entities and dashboard.
- [ ] Verify the integration makes no charger actuator calls. Leave existing charging and current-limiting automations in their current states.
- [ ] Review the dashboard with the operator before starting calibration.
