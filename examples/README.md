# Executable Examples

Run these commands from the checkout after installing the package. The examples supply deterministic inputs for inspecting model behavior and verifying execution. The [field cases](../field/README.md) identify their separate published sources and comparison methods.

| Configuration | What to inspect |
| --- | --- |
| [`site.json`](site.json) with [`profiles.csv`](profiles.csv) | Two owners, PV generation, battery dispatch, and settlement |
| [`feedback.json`](feedback.json) | A delay block makes the previous metered power available to the controller |
| [`heating.json`](heating.json) | Forecast revision, a heating curtailment, and the recovery period |
| [`ems.json`](ems.json) | Separate HTTP controller, gateway outage, and restored dispatch |
| [`gateway.json`](gateway.json) with [`devices.json`](devices.json) | Reading and writing the OpenEMS ESS channels |
| [`release.json`](release.json) with [`controllers.json`](controllers.json) | Defined controller comparisons and requirements |

## Site experiment

```sh
energy-workspace inspect examples/site.json
energy-workspace validate examples/site.json
energy-workspace run examples/site.json > run.json
```

Inspect the typed interface before running the experiment. Use `run.json` to compare the battery's target, applied power, site power, and resulting stored energy. The [settlement guide](../engine/settlement.md) explains how the interval energies enter the report.

## Curtailment and recovery

```sh
energy-workspace run examples/heating.json > heating-run.json
```

Follow outdoor forecasts by issue time and compare the temperature and heating power across the curtailment. The configured comfort limit is violated, so the command returns status 1 and preserves the trajectory. The [thermal equations](../engine/models.md#thermal-zone) explain the state changes.

## Release comparison

```sh
energy-workspace release examples/release.json --jobs 2 --junit release.xml > release.json
```

The release plan applies each named requirement to its configured run. Controller comparisons use the same resolved inputs and report differences in cost and terminal state. The [verification guide](../tests/README.md) defines how these checks are evaluated.
