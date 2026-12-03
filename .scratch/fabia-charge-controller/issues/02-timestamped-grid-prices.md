# 02: Timestamped grid price slots

**What to build:** See the tariff-aware grid prices and coverage the Charge Controller can use for future charging, without mistaking missing prices for free energy.

**Blocked by:** 01 — Shadow decision for reserve restoration.

**Status:** ready-for-agent

- [ ] Use Nord Pool DK1 at its published resolution, convert DKK/MWh to DKK/kWh, and combine each slot with the matching Flow Elnet tariff, Energinet rates, and EWII variable charges. Apply VAT once; exclude fixed subscriptions and separately assessed invoice tax.
- [ ] Resolve tariffs in Copenhagen local time and identify slots by unambiguous instants. Tests cover spring-forward and both repeated autumn hours.
- [ ] Missing prices or rates remain unknown, and HA shows known coverage and gaps.
