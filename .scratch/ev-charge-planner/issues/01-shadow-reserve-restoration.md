# 01: Walking skeleton — shadow decision for reserve restoration

**What to build:** Install the HACS custom integration and see what the Charge Controller would do to restore the car’s Minimum Charge Reserve, without handing it control of the charger.

**Blocked by:** None (can start immediately).

**Status:** done

- [x] The Home Assistant integration reads the car’s battery, at-home, and plugged-in state and exposes a proposed action and reason. The decision module is testable without HA.
- [x] At 44%, when home and plugged in, the recommendation is to charge now to restore the 45% reserve. Away, unplugged, or unverified connection/location does not recommend a start.
- [x] Every recommendation is marked hypothetical; an HA smoke test verifies that shadow mode calls no charger actuator and leaves existing automations untouched.
