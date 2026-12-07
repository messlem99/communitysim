# Field Cases

The [supervisory controller comparison](supervisory-comparison.md) reports paired detection and false-positive rates, closed-loop trajectories, and full-system workloads.

The [two-plug charging station replay](charging-site.md) compares a full month of combined and per-plug AC power under a shared station limit.

The [measured equipment and closed-loop experiments](extended-validation.md) cover charging station AC power, hydronic heating and room response, EMHASS dispatch and archived time-series execution.

The studies below compare published simulation outputs, recorded electrical measurements, and an independent feeder solver. The [examples](../examples/README.md) provide the deterministic inputs used for software checks.

| Case | Source data | Compared quantity |
| --- | --- | --- |
| [Isle of Eigg](#isle-of-eigg) | Published electricity demand inputs and modeled hourly energy balance | Reconstructed supply and independently rebuilt demand against the published demand output |
| [Daijiapu microgrid](#daijiapu-microgrid) | One-minute EMS feeder power and the authors' moving-average series | Reconstructed moving average on a held-out block |
| [Nissan Leaf cell](#nissan-leaf-cell) | Recorded discharge-pulse current and measured cell voltage | Voltage from the equivalent circuit against five held-out pulses |
| [EPFL battery installation](epfl.md) | Published setpoints and synchronized three-phase waveforms at a 20 kV connection | Measured AC power averaged over fixed before and after windows |
| [Balanced feeder reference](feeder.md) | 33-, 69-, and 141-bus cases solved with pandapower's Newton–Raphson method | Voltage, slack power, branch current, and branch loss agreement over 21 operating points |

## Isle of Eigg

Run `python main.py field eigg`. The command saves an experiment and full evidence report under `out/field`. Exit status 1 records the demand discrepancy. Both assessments are included in the report. With `--rebuild`, the command downloads the pinned source files and rebuilds the experiment from scratch. [Published model and inputs](https://github.com/TahaAhmedSiddiqui/Energy-Modelling---Isle-of-Eigg/tree/86a3469f1191de291043b62e3cb0fee3746cff2d)

The replay sums all electricity balance entries other than the published demand row, including signed storage and curtailment flows. It compares that reconstruction against the demand row for each of the 8,760 hours. A second assessment derives demand separately by multiplying the annual electricity demand input by each published hourly profile fraction. The packaged data preserve both series and the observed discrepancy. The successful balance check establishes internal closure of the published model output. The original island operating measurements and optimization decisions are outside the replay evidence. [Current scenario notebook and results](https://github.com/TahaAhmedSiddiqui/Energy-Modelling---Isle-of-Eigg/tree/86a3469f1191de291043b62e3cb0fee3746cff2d/1.%20Current%20Scenario)

The hourly accounting closes to within $`10^{-6}`$ kW and reconstructed supply totals 334,608.3838 kWh. Demand rebuilt from the stated annual input and profile totals 294,064.0880 kWh. The published output exceeds the rebuilt demand by 40,544.2958 kWh, with the same direction of difference in every month, as Figure 1 illustrates.

<img src="./eigg.svg" width="100%" alt="Monthly electricity demand in the published Eigg output and rebuilt from the stated annual demand and hourly profile.">

**Figure 1.** Eigg electricity demand over the model year. The curves show the published demand output and the demand rebuilt from the stated input files.

## Daijiapu Microgrid

Run `python main.py field qiling`. The generated `out/field/qiling.json` records measured feeder power, the published moving average, and both reconstructed traces. The author workbook is downloaded locally and checked against its pinned SHA-256. The upstream repository declares no license, so the workbook and derived time series are excluded from this repository. Confirm use rights with the publisher for commercial redistribution. [Author workbook and measurement description](https://github.com/tycmj-seu/Measured-power-data-in-Qiling-line/tree/e18bc5d9ae529d209619cc29fa87b77400f35e9b)

The workbook supplies 1,440 one-minute EMS samples and the authors' moving-average output. On elapsed minutes 60–659, the reconstruction selects the odd centered window between 1 and 121 minutes with the lowest squared error, then estimates a constant offset from the same calibration block. It evaluates those fixed parameters on minutes 780–1,379. The method inferred a 61-minute window and an offset of approximately −0.9870 kW. Holdout RMSE is 0.9870 kW before the offset and approximately 0.0000294 kW after applying it. The centered filter uses future samples and is an offline reproduction of the published trace. The case provides no evidence about live EMS control or storage dispatch. [Workbook](https://github.com/tycmj-seu/Measured-power-data-in-Qiling-line/blob/e18bc5d9ae529d209619cc29fa87b77400f35e9b/Original%20Data%20and%20Simulation%20Results.xlsx)

Both sources index their examples by elapsed hour. The displayed calendar dates are plotting anchors. The reports carry upstream URLs and SHA-256 values for the exact source revisions.

## Nissan Leaf Cell

Run `python main.py field leaf`. Add `--rebuild` to recreate the case from the pinned measurement file. The pinned source contains current and terminal-voltage measurements from discharge pulses on a 2013 Nissan Leaf cell maintained at 25 °C ambient temperature. The experiment uses one-second samples from each 30-second discharge pulse. The applied current is the measured pulse input. The final preceding rest voltage initializes each pulse. [Oak Ridge National Laboratory data](https://doi.org/10.5281/zenodo.2580327) · [Pinned measurement files](https://github.com/batterysim/nissan-leaf-data/tree/b2222ed14a678424c1ba4cd07b4adea38b9d08b0)

The first-order circuit is fitted on pulses 1, 3, 5, 7, and 9 and evaluated on the other five. Pooled held-out voltage RMSE is 10.37 mV over 150 samples. Pulse 10 exceeds the 20 mV assessment limit with an RMSE of 20.73 mV. Its residual becomes positive after the first portion of the pulse, as Figure 2 illustrates. The command returns status 1 and preserves the per-pulse and pooled results. [Circuit and equations](../engine/models.md#cell-equivalent-circuit)

<img src="./pulse.svg" width="100%" alt="Measured and simulated voltage for test pulse 10 with a second panel showing the signed voltage residual over time.">

**Figure 2.** Held-out discharge pulse 10 at 25 °C. Both voltage curves use the same recorded current input. The residual is simulated minus measured voltage.

| Held-out pulse | Samples | Voltage RMSE (mV) | Maximum absolute error (mV) | 20 mV RMSE verdict |
| --- | ---: | ---: | ---: | --- |
| 2 | 30 | 2.30 | 3.67 | Pass |
| 4 | 30 | 6.50 | 9.03 | Pass |
| 6 | 30 | 5.85 | 7.68 | Pass |
| 8 | 30 | 5.06 | 6.44 | Pass |
| 10 | 30 | 20.73 | 36.56 | Fail |
| Pooled | 150 | 10.37 | 36.56 | Pass |

The fit searches a polarization time constant from 1 to 60 s and solves for ohmic and polarization resistances by least squares. It rejects candidates with a negative resistance. It selects a 25 s time constant, an ohmic resistance of 1.6755 mΩ and a polarization resistance of 1.5347 mΩ. The held-out responses supply current and their own preceding measured rest voltages as boundary and initial conditions. The assessment uses voltage samples 1 through 30 s after each pulse begins. The concatenated simulator timestamps index the selected pulses. The report retains the original pulse start times in seconds. The five measurements represent held-out discharge events from one cell and temperature. They establish the voltage error for this condition without exercising pack control or changes in ambient temperature. [Pulse selection and fitting](leaf.py)


## EPFL battery installation

The [installation study](epfl.md) documents the measurement boundary, three-phase power reconstruction, and all twelve plateau assessments. Ten windows meet the 25 kW error limit. Both windows of the 500 kW charging capture exceed the limit, including a 47.12 kW error in the late window.

## Balanced feeder reference

The [numerical verification](feeder.md) compares three standard feeders with pandapower. It includes load scaling, slack voltage changes, remote injections, and net export. Closed-form star networks and annual synthetic feeders test the numerical implementation and measure computational scaling.
