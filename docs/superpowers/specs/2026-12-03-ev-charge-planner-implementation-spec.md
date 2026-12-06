# EV Charge Planner for Home Assistant

> Historical spec. See the [current price input and preview design](ev-charge-planner-pricing-and-preview-design.md) for the superseding setup, price source, and naming decisions.

## Problem Statement

I want Fabia to charge at home as cheaply as possible without having to inspect prices or guess when to start. I pay for exporting surplus power, so using solar in the car can avoid both grid purchases and export costs. On ordinary days I want Fabia to work toward 80%, but I’m willing to wait when it is above 45%. For some departures I need 100% by a specific time, even if the remaining grid energy is expensive.

Home Assistant already has Fabia’s battery and connection data, Easee charging telemetry, the import and export readings, and the tariff-aware live grid price. The old charging automation points to an unavailable planning sensor. A different automation already limits current to protect the house’s electrical capacity. A replacement must not fight that limiter or make it harder to understand why the car is waiting, charging, or drawing less power than expected.

## Solution

Deliver a Python Home Assistant custom integration installable through HACS. The Charge Controller uses measured Solar Surplus and plans the remaining grid purchases against published time-slot prices. It honors the 45% Minimum Charge Reserve, flexible 80% Routine Charge Target, and explicit Required Full Departures. It exposes Automatic, Charge now, and Pause controls, and a native diagnostic dashboard that shows the decision, schedule, cost estimate, and limits.

The first release runs in shadow mode: it reads HA and shows what it would do, but sends no charging commands. Validate the recommendations on real sessions before enabling control. At cutover the Charge Controller becomes the sole current writer, while a separate HA watchdog has stop-only authority.

## User Stories

1. As Fabia’s driver, I want charging to start and stop automatically at home, so that I don’t have to manage every session.
2. As Fabia’s driver, I want an explicit Automatic mode, so that I can hand control back to the planner after an override.
3. As Fabia’s driver, I want Charge now to bypass cost-related waiting, so that I can prepare for an unexpected trip.
4. As Fabia’s driver, I want Pause to prevent an automatic restart, so that my decision to stop charging is respected.
5. As Fabia’s driver, I want to be warned when Pause puts a required departure at risk, so that I can decide whether to resume.
6. As Fabia’s driver, I want to restore the 45% Minimum Charge Reserve without waiting for a cheap slot, so that the car remains useful on short notice.
7. As Fabia’s driver, I want above-reserve charging to aim for 80% without treating it as urgent, so that the car can wait for solar or cheap grid power.
8. As Fabia’s driver, I want a configurable routine grid price ceiling, so that an ordinary top-up doesn’t buy power I consider too expensive.
9. As Fabia’s driver, I want routine charging above the reserve to use only Solar Surplus when no ceiling is set, so that the controller does not guess what I consider cheap.
10. As the household energy user, I want usable Solar Surplus to go into Fabia, so that I can reduce paid exports and grid purchases.
11. As the household energy user, I want solar-only charging to wait for usable surplus and pause if the car can no longer charge without deliberate import, so that the system doesn’t quietly become a grid charge.
12. As Fabia’s driver, I want to set a one-off Full by date and time in HA, so that I can request 100% for a trip without changing routine policy.
13. As Fabia’s driver, I want Full by to expire after the departure, so that a one-off trip doesn’t leave the car routinely charging to 100%.
14. As Fabia’s driver, I want a Required Full Departure to ignore the routine price ceiling, so that a high tariff doesn’t cause the car to miss the target.
15. As Fabia’s driver, I want the remaining grid energy placed in the cheapest feasible slots before the deadline, so that even an expensive day costs as little as the available options allow.
16. As Fabia’s driver, I want charging to split across separated windows when useful, so that the car can skip expensive periods.
17. As Fabia’s driver, I want actual solar charging to reduce the remaining grid plan, so that the controller doesn’t buy energy the car already received.
18. As Fabia’s driver, I want hard deadlines planned without assuming future sunshine, so that a cloudy day doesn’t invalidate the plan.
19. As Fabia’s driver, I want the controller to act by the latest safe start when prices are missing or the car is falling behind, so that waiting for a better estimate doesn’t cause an avoidable missed departure.
20. As Fabia’s driver, I want an infeasible deadline identified as such, so that I’m not told the car will be full when it cannot get there on time.
21. As Fabia’s driver, I want start and finish estimates based on wall energy and achievable charging rates, so that an optimistic nameplate rating doesn’t start the car too late.
22. As Fabia’s driver, I want the estimated grid cost and the underlying plan visible, so that I can see what a charging decision is likely to cost.
23. As Fabia’s driver, I want missing prices and stale readings called out instead of shown as zero, so that I can distinguish an unavailable estimate from cheap energy.
24. As the household operator, I want a single owner of current adjustments, so that the solar and house-current logic do not compete.
25. As the household operator, I want protection based on the busiest house phase and the equipment limits, so that rapid charging doesn’t overload the available headroom.
26. As the household operator, I want charging to pause when even the 6 A minimum is not safe, so that a departure deadline or Charge now cannot bypass electrical limits.
27. As the household operator, I want stale phase data to prevent increases, so that the controller doesn’t infer headroom it can’t verify.
28. As the household operator, I want automatic starts restricted to a verifiably connected car at home, so that a stale plan doesn’t send start requests in the wrong place.
29. As the household operator, I want the vehicle’s own charge limit set before an automatic start, so that it can stop at the target if the controller goes offline.
30. As the household operator, I want HA to stop a solar-only session if the controller fails, so that it doesn’t keep importing at the previous current.
31. As Fabia’s driver, I want an already-running required-departure session to continue during a planner failure only if HA can still verify safe charging at its last applied limit, so that a software interruption doesn’t needlessly cancel a safe session.
32. As the household operator, I want to trial the controller without actuating the charger, so that I can review its decisions before handing over control.
33. As the household operator, I want shadow and active modes clearly identified on the diagnostic dashboard, so that I know whether a recommendation is hypothetical.
34. As the household operator, I want the diagnostic dashboard to explain the current decision, scheduled windows, and deadline risk, so that I can tell whether a waiting charger is behaving as intended.
35. As the household operator, I want requested and applied current, three-phase measurements, the limiting constraint, heartbeat state, and last confirmed action visible, so that I can diagnose a stop or rate reduction.
36. As the household operator, I want a safe rollback that restores the prior current writer only after the new controller stops issuing commands, so that a failed rollout cannot leave two writers active.
37. As Fabia’s driver, I want a future phone-alarm source to feed the same departure interface only when 100% is explicitly intended, so that ordinary alarms do not silently create full-charge requests.

## Implementation Decisions

- Use a HACS custom integration, not a Supervisor add-on or a separate host. Separate the Python decision module from its HA adapter. The decision module receives an observed charging snapshot, user policy, and timestamped price slots, and returns a plan, proposed action, and reason; it does not call HA or actuate hardware. The adapter supplies the live observations and presents shadow and active outputs through ordinary HA entities.
- Treat a Required Full Departure as a deadline with a target, regardless of which source supplies it. Ship a one-off HA control first. The Manual Override states are Automatic, Charge now, and Pause. Unplugging ends Pause; returning to Automatic hands control back to the planner. Charge now still observes target and electrical limits.
- Use Nord Pool DK1 prices at their published resolution and join each slot with the matching Flow Elnet tariff, Energinet rates, EWII variable charges, and VAT. The verified Nord Pool service returns DKK per MWh, so normalize to DKK per kWh before combining. Resolve tariff hours in Copenhagen local time, but compare and schedule slots by unambiguous instants, including both repeated autumn hours. Unknown rates make a cost partial or unknown, not zero. Fixed subscriptions and separately assessed invoice tax are outside the incremental grid price. Avoid claiming an export saving amount until the export contract is verified.
- Distinguish the three charging goals: immediately protect the 45% reserve, pursue 80% under routine rules, and satisfy a 100% departure when feasible. Accept split windows and reassess after observed charging progress. Future solar cannot satisfy the hard deadline on paper; measured solar received can reduce the remaining grid need. Use a conservative charge-rate estimate, verified wall-energy per percentage point, and a finish allowance before allowing automatic execution. If the deadline cannot be met, report risk and start eligible charging as soon as possible unless paused or unsafe.
- Respect the decision that one controller owns current adjustments. Combine solar or grid policy with per-phase headroom, equipment constraints, and the vehicle’s own limit. Preserve the existing 28 A reduction behavior and recovery below 26 A, with recovery no faster than 1 A per two minutes and no increase on stale phase data. Never raise existing equipment caps; 32 A is the existing controller ceiling, not a mandate to charge at 32 A. If below the eligible 6 A minimum, pause. Use measured charger draw and active phases when assessing how much surplus is available to the car. Avoid rapid solar cycling without delaying safety stops.
- Use a separate, native HA watchdog that can only stop charging. An expired controller heartbeat pauses solar-only charging and cannot authorize new starts. A running required-departure charge can continue at the last applied limit only with fresh readings confirming it is still within bounds and the car remains connected at home. If it cannot be verified safe, stop; surface failed stop commands. The watchdog does not survive HA Core downtime, so leave electrical hardware protections and the vehicle-set charge target intact.
- Ship the diagnostic dashboard with shadow mode using standard HA cards, Recorder history, and Logbook transitions. Show the decision and its inputs, expected charging windows and costs, and operational and safety state; show missing or stale inputs explicitly. Do not add a separate telemetry store or a custom frontend.
- Initially emit recommendations only. Leave existing automations untouched during observation and calibration. Before enabling the new writer, verify the local watchdog, then disable conflicting start and current writers. Roll back in reverse order: disable new writes before restoring any old writer.

## Testing Decisions

- The primary test seam is the Charge Controller’s public **observations and policy → plan, proposed action, and explanation** interface. Tests assert externally visible decisions, not internal slot-selection or current-control algorithms. There is no existing planner test suite in the workspace; the approved design’s acceptance cases and recent HA charging history provide the first fixtures and expected behaviors.
- Cover routine reserve restoration, solar above the reserve, an unmet or unset routine price ceiling, an expensive required departure, split windows, actual solar reducing future grid needs, and a forecast not making a hard deadline feasible. Include a negative grid price, missing prices at the latest safe start, an infeasible deadline, both Copenhagen clock changes, and use of DKK/kWh rather than DKK/MWh.
- Through the same seam, verify busiest-phase reduction and delayed recovery, solar-limited current, stale readings, inadequate headroom for 6 A, an unplugged or away car, Charge now, and Pause taking precedence over a hard deadline. Verify that hypothetical actions are clearly marked in shadow mode.
- Use a small HA integration smoke test as the deployment seam: real read-only telemetry and tariff inputs must appear in HA entities and on the diagnostic dashboard, without calling any charger actuator. In a separate controlled check, verify the watchdog’s behavior for lost heartbeat, stale telemetry, and a failed stop command using simulated inputs before physical cutover. Compare several real shadow sessions with observed results to calibrate timing and energy estimates.

## Out of Scope

- Reading phone alarms in the first version, recurring calendar scheduling, or making every phone alarm imply 100%.
- Using predicted solar as a guarantee for a required departure, or inventing a financial export credit or export fee.
- Exact invoice matching, fixed subscriptions, invoice-tax reconstruction, and retroactive Energy dashboard cost corrections.
- Custom dashboard cards, a new time-series database, whole-house load optimization, or changes to the office heater automation.
- Automatically enabling actuation during shadow rollout, bypassing equipment or house protection, or promising operation while HA Core and local monitoring are unavailable.

## Further Notes

The working HA instance has the battery, location, connection, charger power, lifetime energy, signed grid power, and per-phase measurements needed for a shadow trial. It has a published DK1 price service and an automatically fetched Flow Elnet schedule. Recent charging telemetry showed a median near 6.9 kW and a lower decile near 4.1 kW, so maximum advertised charging power is not an appropriate deadline assumption. No charger configuration change is needed to produce the spec or begin a read-only trial.
