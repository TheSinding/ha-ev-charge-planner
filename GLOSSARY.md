# Home energy

Language for managing household energy and charging an EV at home.

## Car charging

**Routine Charge Target**:
The battery level the Charge Controller aims for on ordinary days: 80%. It is distinct from a hard departure requirement.

**Minimum Charge Reserve**:
The battery level the car should restore without waiting for cheap charging: 45%. Between this reserve and 80%, the Routine Charge Target may wait.

**Required Full Departure**:
A departure for which the car must reach 100% by a specified time, even if grid energy is expensive.

**Solar Surplus**:
Solar power available to the car after the rest of the house's current demand. Using it can avoid both grid purchases and the cost of exporting excess production.

**Charge Controller**:
The system that plans and automatically starts or stops charging an EV at home.

**Manual Override**:
A user instruction to charge now or pause, taking precedence over automatic charging decisions. Returning to Automatic hands control back to the Charge Controller.
