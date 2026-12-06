# EV Charge Planner: configurable prices and plug-in preview

## Setup

New installations require a battery sensor, at-home entity, plugged-in sensor, and quarter-hour price sensor. The initial form does not ask for solar, metering, current limits, or calibration. Add those later under Configure; solar is optional and its absence does not prevent price-based planning or the preview. Keep existing entries, options, controls, and authorization state on upgrade. Existing installations without a selected price sensor should be prompted to select one; do not infer a provider or require reinstalling the integration. A temporary outage or unpublished day is a data gap, not a reason to block choosing a price sensor.

## Price input

The selected HA sensor supplies `today` and `tomorrow` attributes with lists of `{start, end, price}` records. The live example is `sensor.nord_pool_adjusted_price_dk1`: both lists can have 96 entries, using ISO-8601 offset-aware times and a numeric `price` in DKK/kWh. This entity is built upstream from the official Nord Pool data and adds the supplier's pricing. Use its final per-slot prices unchanged; no second markup, tariff lookup, or VAT calculation. No fixed source entity, provider, or Nord Pool action is required by the planner. Use timestamps rather than list positions or a fixed 96-slot assumption; preserve repeated clock-change intervals, negative prices, and explicit coverage gaps. Recompute when the configured entity changes, and use the same normalized prices for routine, departure, and preview decisions.

## Native sidebar preview

The bundled native dashboard should show a visual timeline of the upcoming prices, emphasizing the suggested cheap window and distinguishing missing data. Show a short nudge with a local start and end when the car would benefit from plugging in before the window; compute this from price data even when the car is unplugged. This is informational only, not a start recommendation or a timed notification. Respect a configured routine price ceiling; if none is set, label the cheapest window as a preview, not a grid-charging plan. If there are no eligible or known future slots, say why without showing a fake price or plug-in time. Keep default operation read-only and use standard Home Assistant cards.

## Generic naming and upgrade

Use EV or car in UI, dashboard, code, tests, and current documentation. Avoid vehicle-specific default entity IDs anywhere in the new flow. If older installations require legacy identifiers for migration, isolate them in migration code and test upgrade behavior without breaking retained configuration, dashboard references, or existing charging automations. Git history is not rewritten. No installation or cutover is part of this change.
