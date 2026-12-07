# Supervisory Controller Verification

The comparison exercises three radial layouts across three operating points. For each of the nine configurations, the runner executes five permitted controller schedules and seventeen single-defect schedules. Both assessment methods read the same simulation result. They share the feeder, equipment, exogenous inputs, tariff, gateway timing, and initial conditions.

| Factor | Values |
| --- | --- |
| Feeder layout | Radial star, shared trunk, split laterals |
| Operating point | Shoulder demand, winter demand, higher PV production |
| Equipment and boundaries | Two participant meters, protected battery inverters, flexible EV load, PV producer, independent communication routes |
| Trace | Twelve 15-minute intervals per run, including recovery |
| Controller variants | One reference, four permitted alternatives, sixteen exercised fault types, one superseded-command fault type |

The source specifies each fault as a single change to the command schedule. An independent check of the raw request, dispatch, or equipment result confirms that the intended fault took effect. For example, swapped reactive support violates the service commitment if the east inverter fails to deliver its required compensation at interval 7. The detailed assessment's original branch-current rule can pass in that same interval if loading stays below 0.46 pu. These are distinct observations. The superseded-command variant changes the sign of a delayed write. A subsequent valid write invalidates it before application, so those nine runs are reported as masked. [Experiment definitions](supervisory_fixture.py) · [Per-run results](controller-runs.csv)

## Detection and false positives

The aggregate method flags any change beyond 2% in net grid energy, peak grid power, or cash-flow cost over the complete run, including recovery and the flexibility payment or penalty. Energy and peak power use the feeder slack meter and therefore include feeder losses. Small reference values use fixed floors of 1 kWh, 1 kW, and 0.10 currency units. The detailed method checks the west voltage and import at dispatch, east branch current during reactive support, command timing and permissions, delivered flexibility, EV departure energy, and final battery reserve.

<img src="./controller-detection.svg" width="100%" alt="Two bar charts comparing fault detection and false positives under 1%, 2%, and 5% aggregate tolerance rules and the detailed method.">

**Figure 1.** Across the exercised faults, the detailed method detects 132 of 144. As Figure 1 shows, changing the aggregate tolerance moves the number of detected faults and the number of valid schedules flagged.

| Method | Detected | Missed | False positives | True negatives |
| --- | ---: | ---: | ---: | ---: |
| Aggregate, 1% deviation | 81 | 63 | 27 | 18 |
| Aggregate, 2% deviation | 69 | 75 | 27 | 18 |
| Aggregate, 5% deviation | 27 | 117 | 18 | 27 |
| Aggregate, 2% adverse changes only | 45 | 99 | 27 | 18 |
| Detailed | 132 | 12 | 0 | 45 |

At 2%, both methods detected 69 faults, the detailed method alone detected 63, and both missed 12. The 60% aggregate false-positive rate is relative to the operating requirements for these 45 permitted schedules. For example, shifting recovery to a different tariff can change cost while satisfying the reserve, service, and electrical requirements. The observed rates describe this matrix of repeated fault types and operating points. The matrix gives each topology and operating point equal weight.

The 12 detailed misses were wrong-route or late reactive dispatches in the lower-loading configurations. The declared delivery requirement failed, while branch current stayed within its limit. A second replay added a direct test of the inverter's reactive delivery at the specified interval. It detected 144 of 144 exercised faults with no false positives in the same 45 valid runs. That additional rule was evaluated on this matrix after inspecting the misses.

## Feeder and communication behavior

The shared-trunk winter run illustrates the effect of local dispatch. Moving the battery discharge to the east participant lowers the west bus from **0.9675 to 0.9456 pu** and leaves operating cost unchanged. Reversing the reactive command raises east branch current from **0.4290 to 0.5211 pu** against a **0.46 pu** limit. Its added losses increase net energy by less than 0.01 kWh. In nine radial-star operating comparisons, closed-form voltage and current calculations agree with the feeder solution to within **1.3 × 10⁻¹⁰ pu**. [Feeder equations](feeder.md)

In the same winter configuration, the closed east path rejects a command issued during its outage. When the path returns, failing to resume dispatch reduces delivered flexibility from **0.625 to 0 kWh**. At the west participant, using a measurement that is 30 minutes old increases the peak from **11.46 to 12.89 kW**. The delayed-write experiment shows a different failure. Omitting the newer zero command allows the queued request to arrive two intervals after issue and apply **−1.25 kW** in interval 10. The reference rejects that queued request as superseded.

## Controller trajectories

Rules, battery MPC, a tabular Q-learning policy, and EMHASS 0.20.0 use the same nine resolved installations and issued forecasts in a second experiment. Each controls west battery active power and starts with stored-energy telemetry unavailable until the first interval completes. EV charging, east-side dispatch, and participant inputs are common. The Q-learning policy trains for 360 episodes per seed on separately generated demand and tariff profiles. Three fixed seeds are evaluated without updating the policy. EMHASS executes its optimizer through the documented HTTP controller lifecycle.

<img src="./controller-trajectories.svg" width="100%" alt="Synchronized west battery power and feeder voltage trajectories for four controllers on the winter shared-trunk installation, with a 0.95 per-unit voltage line.">

**Figure 2.** In the winter shared-trunk example, the controllers differ in when they discharge and how far they restore the battery. The lower plot shows the voltage consequences of those decisions. MPC and EMHASS share a line where their trajectories coincide.

| Controller | Mean cash-flow cost | Mean peak (kW) | West intervals below 0.95 pu | Mean terminal energy (kWh) |
| --- | ---: | ---: | ---: | ---: |
| Rules | 5.791 | 7.644 | 27 | 5.083 |
| Battery MPC | 5.334 | 9.678 | 36 | 5.083 |
| Q-learning, seed 11 | 5.227 | 7.584 | 9 | 3.050 |
| Q-learning, seed 31 | 5.106 | 7.447 | 0 | 3.050 |
| Q-learning, seed 53 | 6.320 | 7.886 | 45 | 6.742 |
| EMHASS | 5.334 | 9.678 | 36 | 5.083 |

The table shows why the comparison retains terminal energy alongside cost. The two lower-cost learned policies finish at the minimum stored energy in these scenarios. MPC and EMHASS give the same displayed totals on the matched cases. EMHASS solves 99 dispatch decisions across the nine runs.

## Measured behavior

Separate measurement studies exercise the equipment models. The EPFL battery reconstruction uses published commands and measured AC waveforms at the transformer branch. Ten of twelve snapshots lie within 25 kW. The maximum error is 47.12 kW in the 500 kW charging capture. At the EPFL two-plug site, the calendar-month station RMSE is 6.76 kW and the connected-period RMSE is 21.39 kW. The hydronic heating replay achieves 0.557 °C held-out room-temperature RMSE under measured thermal forcing. These comparisons establish accuracy at their respective measurement boundaries. [Battery installation](epfl.md) · [Charging station](charging-site.md) · [Hydronic heating](extended-validation.md#hydronic-heating-and-room-response)

## Full-system execution

The workload includes scheduled EMS dispatch, six independent battery gateways, measured outputs from the feeder solver, participant settlement, assessment, and full persistent traces. The mixed equipment includes EV arrivals, thermal loads, and PV schedules in addition to the batteries and heterogeneous demand. Each row is a separate process measurement.

| Buses | Components | Intervals | Elapsed | Peak resident memory | Archive |
| --- | ---: | ---: | ---: | ---: | ---: |
| 250 | 307 | 35,040 | 217.90 s | 106.09 MiB | 2.36 GB |
| 1,000 | 1,057 | 672 | 16.59 s | 32.75 MiB | 170.20 MB |

All five workload assessments passed in both runs. Wall time includes archive creation. The runs used Python 3.12.14 on an AMD EPYC 9V74 host with a four-CPU execution quota. Reported speed and resident memory depend on the machine, storage, and run length. [Workload definition](workflow_benchmark.py)

## Reproduction

```sh
python -m pip install . emhass==0.20.0
energy-workspace controller-study --traces --output out/verification > verification.json
python -m field.controller_methods --output out/methods > methods.json
python -m field.controller_figures out/verification/campaign.json methods.json --output out/figures
python -m field.workflow_benchmark --mixed --buses 250 --intervals 35040
python -m field.workflow_benchmark --mixed --buses 1000 --intervals 672
```

The verification output includes the experiment hashes, fault definitions, raw operational witnesses, method verdicts, and optional full interval records. The controller-method output includes the learned tables and the matched power, voltage, and current trajectories.
