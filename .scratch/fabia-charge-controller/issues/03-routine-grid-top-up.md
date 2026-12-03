# 03: Routine grid top-up under a price ceiling

**What to build:** Set an optional VAT-inclusive routine grid price ceiling in HA and see when the Charge Controller would buy grid energy toward the 80% Routine Charge Target.

**Blocked by:** 02 — Timestamped grid price slots.

**Status:** ready-for-agent

- [ ] Above the Minimum Charge Reserve, routine grid windows use the cheapest known eligible slots at or under the ceiling; negative prices are valid.
- [ ] If the ceiling is unset or no slot qualifies, no routine grid start is recommended.
- [ ] HA shows the proposed windows, estimated energy needed and grid cost. Incomplete pricing is explicitly marked, not presented as an exact estimate.
