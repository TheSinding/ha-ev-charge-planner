# EV Charge Planner quarter-hour price horizon

Replace the sidebar price line with a chronological price-stick chart: one narrow vertical bar per published 15-minute interval with a price, proportional to its real DKK/kWh value including negatives. Normalize color across finite prices in the displayed horizon, from blue at the cheapest end to red at the most expensive, with purple between and a neutral midpoint if every price is equal. Missing prices remain gaps even when an unknown interval is in a plan. Plot real time, not array order, and keep repeated clock-change intervals distinct. Tooltip/legend must distinguish actual price and proposed windows; retain the text nudge.

Overlay the existing cheapest proposed grid windows on the price horizon without obscuring the price colors. Keep separate blocks for a split schedule, and reflect the existing price ceiling and Full by planning policy. The overlay is not a new charger command or a change to the actual planner.

When unplugged, show a distinctly labeled hypothetical cheapest schedule if fresh battery telemetry and the required planning estimates are available. Use the same price and charging rules; any hypothetical connected state is scoped to the preview and cannot feed real recommendations or actuator paths. If battery telemetry is stale or estimates are missing, highlight only the cheapest eligible upcoming window and do not claim a complete charge plan. Unknown prices are never cheap. Make status legible if no usable prices or no qualifying slot exists.

Keep the Bubble Card layout, use ApexCharts v2.2.3 already required if practical, and add no further dependency. No live Home Assistant deployment, actuator calls, watchdog changes, or setup changes are part of this feature.
