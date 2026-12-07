# Two-Site Controller Comparison

The two-site experiment connects a supervisory controller to independent gateways and participant meters. The west branch has a higher impedance than the east branch. An EV departs from the east site after the first interval. The reference controller schedules the charge before departure and directs the battery discharge to the west site.

```mermaid
flowchart LR
    EMS[Supervisory controller] <--> GW1[West gateway]
    EMS <--> GW2[East gateway]
    GW1 <--> W[West battery and load]
    GW2 <--> E[East battery, EV and load]
    W --- F[Radial feeder]
    E --- F
    PV[PV installation] --- F
    W --> M[Participant metering and settlement]
    E --> M
    PV --> M
```

The topology shows how power and communications take separate paths. Routing discharge to the east battery leaves the west branch below 0.95 pu while preserving the total net metered power.

| Controller change | Observed effect | Aggregate energy and peak | Detailed assessment |
| --- | --- | --- | --- |
| Discharge sent to the east participant | West voltage falls from 0.9690 to 0.9472 pu. Cost rises from 1.41 to 1.56. | Equal | Detected |
| Command sent on the closed east path | One request is recorded at issue. The command delivers no power. | Equal | Detected |
| East battery charged in place of the EV | Departure energy falls from 1.50 to 1.00 kWh. | Equal | Detected |

As the comparison shows, all three changes preserve net energy and peak net metered power. The detailed analysis distinguishes each behavior through measurements at the affected boundary. The reference controller is executed twice with the same configuration. Both runs produce the same digest of the interval records and operating results.

For the resistive west branch, the receiving voltage in pu is the high-voltage root of the radial power equation. Here `P` is per-unit active consumption and `R` is per-unit branch resistance.

```math
V_\mathrm{west}=\frac{1+\sqrt{1-4RP}}{2}
```

The west meter imports 3 kWh at 0.40 and the east meter imports 3.5 kWh at 0.10. The producer exports 2 kWh at 0.02 and earns a 0.05 sharing credit per shared kWh. These metering and tariff values give the reference cost of 1.41 currency units.

```sh
energy-workspace controller-comparison > comparison.json
```

Load the **Two-site community** example in the workspace for an editable version with a reusable battery subsystem, coupled inverter voltage response, and two dispatch schedules. It has its own model settings and output values. Use the same experiment revision when comparing those schedules. [Workspace guide](workbench.md)
