# Energy Management Simulation

The simulator evaluates supervisory energy management decisions in installations with batteries, EV charging, PV, flexible loads, and settlement meters. It compiles the installation and its signal connections, advances equipment and controllers over a declared time grid, and records the physical, operational, and financial consequences. An experiment can use an internal controller, a Python adapter, a trained Gymnasium policy, or an external HTTP controller.

The installation, scenario, and controller are separate inputs. Two controllers can therefore face the same demand, forecasts, outages, equipment limits, and tariffs. A comparison checks that the resolved experiments are equivalent before presenting differences in outcomes.

## License and citation

CommunitySim is available without a license fee for qualifying academic research, with attribution to CommunitySim and its developer, Messlem Abdelkader. A separate paid written license is required before any use outside that grant, including internal company evaluation and commercial research. Contact the repository owner to discuss licensing. [License](LICENSE) · [Citation](CITATION.cff) · [Third-party notices](THIRD_PARTY_NOTICES.md) · [Licensing contact](https://github.com/messlem99)

## Documentation

| Guide | Topics |
| --- | --- |
| [Run an experiment](examples/README.md) | Worked installations, profiles, controller variants, and release gates |
| [Configure an installation and experiment](docs/configuration.md) | Configuration schema, signal paths, sample times, inputs, and assessment windows |
| [Simulation engine](engine/README.md) | Compilation, dependencies, execution order, and module map |
| [Equipment and power flow](engine/models.md) | Battery limits, equivalent circuit, EV and thermal models, and radial network equations |
| [Metering and settlement](engine/settlement.md) | Sign convention, aggregation boundaries, sharing, flexibility compensation, and terminal value |
| [Controller design](docs/controller-design.md) | Signal bindings, control blocks, rules, Python environments, battery MPC and portable policies |
| [Controller integration](ems/README.md) | Registry, signal binding, HTTP lifecycle, and OpenEMS ESS endpoints |
| [Supervisory controller verification](field/supervisory-comparison.md) | Matched fault detection, controller trajectories, measurements, and mixed-equipment workloads |
| [Two-site controller comparison](docs/controller-comparison.md) | Editable dispatch and settlement example |
| [Simulation workspace](docs/workbench.md) | Model construction, data import, revisions, batch runs, and diagnostic timelines |
| [Verification and validation](docs/validation.md) | Evidence by claim, error metrics, measured results, and reproducibility |
| [Field studies](field/README.md) | Data provenance, experimental methods, figures, and case-specific results |
| [Project records and data handling](docs/operation.md) | Saved experiments, comparison records, and provider data boundaries |
| [Commands and reports](docs/engineering.md) | CLI entry points, report formats, and exit status |
| [API reference](engine/api.py) | Python entry points for execution, comparisons, release runs, and evidence qualification |

## Installation

Use Python 3.11 or later. Run example commands from the repository root because configurations may refer to local profiles by relative path.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install .
energy-workspace inspect examples/site.json > interface.json
energy-workspace validate examples/site.json > resolved.json
energy-workspace run examples/site.json > run.json
```

The `rl` installation extra adds Gymnasium. The `validation` extra adds the MATLAB file reader used by the EPFL measured installation study. The [feeder reference](field/feeder.md) uses pandapower 3.3.2 in a separate environment.

## From configuration to evidence

| Input or operation | What it establishes |
| --- | --- |
| Installation | Equipment parameters, meter ownership, electrical connections, subsystem instances and exposed signals |
| Scenario | Time grid, operating conditions, time-series inputs, forecast issue times, gateway behavior, tariffs, and assessments |
| Controller | The decision method and its bindings to available telemetry, forecasts, and writable commands |
| Run | Interval outputs, command requests and delivery, end states, settlement, and assessments |
| Comparison | Differences between controllers evaluated under equivalent resolved conditions |
| Release | A repeatable set of assessments with JSON and optional JUnit results |

In `examples/site.json`, a residence and a PV producer have separate meters. The experiment supplies demand and PV generation. The controller sends a battery request, the battery applies its energy and power limits, and the meter combines the resulting AC flows at its boundary. The assessment can compare grid exchange and stored energy rather than treating requested dispatch as delivered power. See the [worked example](examples/README.md) and [meter equations](engine/settlement.md).

To run the regression cases in parallel and retain the assessments in machine-readable form, use the release command.

```sh
energy-workspace release examples/release.json --jobs 2 --junit release.xml > release.json
```

## Model scope

Power is measured in kW and energy in kWh. At a settlement meter, positive power means import and negative power means export. The radial network model uses balanced, steady-state AC equations with active and reactive power inputs. When the installation binds equipment to bus voltages, the runtime iterates the equipment response and network solution to the specified voltage tolerance before updating component state. Component protection and operating limits enter through the configured models and their declared inputs. See the [model equations and circuit diagrams](engine/models.md) and [execution order](engine/README.md#execution-order).

The controller period is a multiple of the base simulation interval. Forecasts are revealed according to their issue time. Communication can delay commands and make measurements unavailable. Results preserve the distinction between event time, measurement time and availability time. Assessment deadlines should use the timing resolution of the modeled process. See the [scenario reference](docs/configuration.md#time-and-availability) and [controller session](ems/README.md#http-lifecycle).

## Evidence at a glance

| Study | Reference | Result |
| --- | --- | --- |
| [Balanced radial feeder](field/feeder.md) | Independent Newton–Raphson solves of 33-, 69-, and 141-bus cases | Bus voltages, slack power, branch currents, and branch losses across 21 operating points |
| [EPFL battery installation](field/epfl.md) | Published dispatch endpoints and three-phase measurements at the 20 kV connection | Ten of twelve assessment windows met the 25 kW error limit. Largest error was 47.12 kW |
| [Nissan Leaf cell](field/README.md#nissan-leaf-cell) | Recorded pulse current and measured cell voltage | 10.37 mV pooled held-out RMSE. One of five pulses exceeded the 20 mV per-pulse limit |
| [Isle of Eigg](field/README.md#isle-of-eigg) | Published hourly simulation results and demand inputs | Published energy balance closed. Demand reconstructed from the planning inputs was 40,544.30 kWh lower over the modeled year |
| [Daijiapu microgrid](field/README.md#daijiapu-microgrid) | Published one-minute measurements and offline filtered series | Held-out filter reconstruction RMSE of approximately 0.0000294 kW after applying the calibration offset |
| [Controller defect campaign](field/qualification.md#controller-defect-campaign) | Paired reference and changed controller implementations with stated analytical outcomes | All seven seeded defects were detected |

The charger and heating replays, closed-loop EMHASS comparison and persistent benchmark provide separate measurements of model behavior and execution. [Extended validation](field/extended-validation.md)

Each study identifies the reference signal, operating boundary, and comparison method. The evidence guide explains how to distinguish numerical agreement, measured behavior, and controller interoperability. [Evidence and interpretation](docs/validation.md)

## Reproduce the checks

```sh
python -m unittest discover -s tests -v
energy-workspace campaign --summary > campaign.json
python -m pip install '.[validation]'
energy-workspace field epfl --output out/epfl
```

The EPFL command writes a report and exits with status 1 when a window exceeds its tolerance. Reports retain the failing cases. The [verification workflow](.github/workflows/verify.yml) runs the suite on Python 3.11, 3.12 and 3.13, reproduces selected field studies from pinned sources, and exports verification reports.
