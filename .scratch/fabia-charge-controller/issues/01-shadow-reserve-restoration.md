# 01: Walking skeleton — shadow decision for reserve restoration

**What to build:** Install the HACS custom integration and see what the Charge Controller would do to restore Fabia’s Minimum Charge Reserve, without handing it control of the charger.

**Blocked by:** None (can start immediately).

**Status:** ready-for-agent

- [ ] The Home Assistant integration reads Fabia’s battery, at-home, and plugged-in state and exposes a proposed action and reason. The decision module is testable without HA.
- [ ] At 44%, when home and plugged in, the recommendation is to charge now to restore the 45% reserve. Away, unplugged, or unverified connection/location does not recommend a start.
- [ ] Every recommendation is marked hypothetical; an HA smoke test verifies that shadow mode calls no charger actuator and leaves existing automations untouched.
