# Verification and Validation

Every result is tied to a reference, a measurement or calculation boundary, an operating range, and a declared comparison rule. An automated test can verify that the implementation follows its equations. A measured experiment can estimate how closely those equations reproduce a specific device or installation. An integration test can show that a controller and simulator agree on signal values, timing, and session behavior. These are separate claims.

## Evidence by model and interface

| Claim | Reference and boundary | Result and interpretation |
| --- | --- | --- |
| Battery energy balance and power limits | Analytical updates under signed AC requests, efficiencies, and energy bounds | Verifies the configured storage model's dispatch and interval accounting. [Tests](../tests/test_engine.py) |
| Measured battery installation power | Six 20 kV waveform captures from the EPFL campus battery installation and the corresponding published setpoint endpoints | Ten of twelve plateau windows are within 25 kW. The largest error is 47.12 kW. The result applies to short AC setpoint tracking at the measurement boundary. [EPFL study](../field/epfl.md) |
| Cell voltage under discharge pulses | Independent measured terminal voltage on five held-out Nissan Leaf cell pulses at 25 °C | Pooled RMSE is 10.37 mV. Pulse 10 exceeds 20 mV RMSE, with a worst absolute residual of 36.56 mV. [Leaf study](../field/README.md#nissan-leaf-cell) |
| EV charge and departure | Analytical energy change and a scheduled departure | Verifies energy accumulation and the recorded pre-departure state. [Tests](../tests/test_engine.py) |
| Thermal state update | Analytic trajectory and equilibrium for fixed forcing in a single thermal zone | Verifies the specified thermal equation under constant inputs. [Tests](../tests/test_engine.py) |
| Balanced radial feeder | Closed-form two-bus calculation and pandapower's independent Newton–Raphson comparison on 21 cases on 33-, 69-, and 141-bus feeders | Reference agreement for bus voltage magnitudes, slack power, branch currents, and losses. [Feeder study](../field/feeder.md) |
| Metering and settlement | Hand-calculated imports, exports, tariffs, sharing, recovery cost, and terminal value | Verifies the stated calculation and cost boundaries. The Eigg study independently rebuilds published hourly model inputs and balances. [Settlement tests](../tests/test_engine.py) · [Eigg study](../field/README.md#isle-of-eigg) |
| Offline transformation of measured power | Observed feeder power and the published moving-average series for Daijiapu | Verifies reconstruction of the published series on a withheld time block. [Daijiapu study](../field/README.md#daijiapu-microgrid) |
| Controller assessment sensitivity | Seven seeded divergences with paired runs and independently specified expected effects | All seven are detected in the defined scenarios. [Campaign](../field/qualification.md#controller-defect-campaign) |
| Controller and gateway exchange | Separate project-supplied HTTP controller and an OpenEMS ESS-compatible endpoint test | Verifies the tested session, sign and scale mapping, and specified outage behavior using local fixtures. [Protocol evidence](../ems/README.md) · [Tests](../tests/test_qualification.py) |

The equipment models describe the supervisory variables they expose. The measured EPFL study observes the AC connection, and the Leaf study observes a single cell's terminal voltage. Internal BMS decisions, state-of-charge estimation, manufacturer protections, site deployment, and an independently operated EMS require evidence at their own boundaries.

## Reference data and experiment design

1. **Declare what is being predicted.** Choose the physical variable, unit, sign, sensing boundary, and operating conditions. For example, an inverter request, a meter's observed import, and the change in stored energy are distinct quantities.
2. **Identify what drives the run.** Document initial conditions, commands, weather, unserved demand profiles, available equipment and scenario events. Store observed outcomes separately from run inputs. For Leaf, measured current drives the circuit and measured terminal voltage is the target. For EPFL, the published setpoint endpoints drive the simulation and reconstructed AC power is the target.
3. **Choose the comparison clock.** Record how the source timestamps relate to simulator intervals. Align measured state to the observation time of that state. Align average power to the same integration window and average before comparing when sources use different sampling rates.
4. **Fix the comparison criteria.** State the evaluation window, metric, limit, required coverage, and aggregation. If a criterion was selected as a study rule after the data became available, report its criteria as such. Avoid interpreting a project-defined engineering threshold as instrument uncertainty or contractual acceptance.
5. **Keep the assessment reproducible.** Pin the source revision and data hash. Retain the resolved configuration, initial conditions, analysis commands, software versions and outcomes including failed and inconclusive cases.

For a new dataset with recorded timestamps and independent reference columns, use an evidence manifest to check alignment, pin source files, and store the configured assessment separately from the outcomes. [Evidence manifest](../field/qualification.md#evidence-manifest)

## Metrics and denominators

Let $`r_i=\hat y_i-y_i`$ be the signed difference between the simulated and reference values at an aligned sample. The sign of $`r_i`$ follows the variable's declared convention. For $`N`$ samples, the common metrics are

```math
\begin{aligned}
\operatorname{bias}&=\frac{1}{N}\sum_{i=1}^{N}r_i, &
\operatorname{MAE}&=\frac{1}{N}\sum_{i=1}^{N}|r_i|, \\[0.25em]
\operatorname{RMSE}&=\sqrt{\frac{1}{N}\sum_{i=1}^{N}r_i^2}, &
e_{\max}&=\max_{1\leq i\leq N}|r_i|.
\end{aligned}
```

Pooled RMSE weights each included sample equally. A per-event criterion evaluates each event over its declared interval. This distinction matters for Leaf, where the pooled score satisfies the bound and pulse 10 fails its own criterion. In EPFL each window is a single reconstructed mean, with an absolute error in kW. The ten cycle averages used to form that mean describe one window, so they do not increase the number of independent operating events.

When a required value cannot be aligned or is unavailable, the qualification verdict is inconclusive. Record the missing timestamp or series so another run can reproduce the verdict. [Assessment reference](../tests/README.md#trace-assessments) · [Time semantics](configuration.md#time-and-availability)

## Reproduction and artifacts

| Check | Command | Evidence to retain |
| --- | --- | --- |
| Analytical and interface checks | `python -m unittest discover -s tests -v` | Python version, test names and verdicts |
| Standard radial feeders | `python -m field.feeder --case all > feeder-reference.json` | Pinned case provenance, convergence, base quantities, branch and bus errors |
| Analytical and scale checks | `python -m field.scale --buses 1000` and `python -m field.scale --buses 1000 --annual` | Closed-form discrepancies, annual interval count, runtime, peak RSS and aggregate energy |
| EPFL | `energy-workspace field epfl --output out/epfl` | `epfl.json`, `epfl-run.json`, summary with source hashes, and the locally derived cycle averages |
| Leaf | `energy-workspace field leaf --rebuild --output out/leaf` | Selected source and pulse split, fitted coefficients, per-pulse residuals |
| Eigg | `energy-workspace field eigg --rebuild --output out/eigg` | Both demand reconstructions, complete hourly balance and source hashes |
| Daijiapu | `energy-workspace field qiling --output out/qiling` | Filter selection and fixed calibration offset, held-out residuals |
| Controller campaign | `energy-workspace campaign > campaign.json` | Reference and changed controller traces, detector, and expected effect |
| Release example | `energy-workspace release examples/release.json --junit release.xml > release.json` | Scenario verdicts and JSON and JUnit results |

The report status and process exit code serve different purposes. A completed simulation can produce a failed requirement. EPFL, Leaf, and Eigg retain known discrepancies and return status 1 under their declared assessments. An execution or configuration error returns status 2. CI verifies that known negative results are preserved alongside the automated checks. [Commands and status](engineering.md) · [Verification workflow](../.github/workflows/verify.yml)
