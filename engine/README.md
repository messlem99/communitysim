# Simulation Engine

An installation defines meters, equipment instances, an optional feeder, and a set of named ports exposed to the energy management system (EMS). A separate experiment supplies initial operating conditions, time-series inputs, controller timing, and assessments. The compiler builds the execution order and returns a manifest used to bind and run the experiment.

## Site and signal connections

For the installation in Figure 1, the PV inverter, battery inverter, and site load contribute signed AC powers at one metering point. The gateway exchanges commands and telemetry with the EMS. The runtime calculates meter records from the equipment outputs, so a gateway outage affects communication while the electrical balance continues.

<img src="./installation.svg" width="100%" alt="PV, battery inverter and load join the site AC bus. A settlement meter connects it to the grid. A separate gateway path links battery controls to the EMS.">

**Figure 1.** One site with a shared AC bus and settlement meter. Solid lines show electrical connections. Dashed blue lines show supervisory commands and telemetry.

A component declares numerical parameters, typed input and output ports, and an initial state. `signals` connects an output to an input of the same unit. The compiler orders these dependencies and checks that each input has a single writer. A delay block makes memory explicit. It presents its initial value during the first interval and samples its input after that interval has completed. Each subsystem instance retains its own physical state. The [`inspect`](../main.py) command prints the required scenario inputs, writable commands, readable telemetry, and execution order. [Component contract](models.py) · [Compiler](compiler.py#L96)

| Installation key | Meaning |
| --- | --- |
| `meters` | Meter identifiers and owners. Each power component identifies its meter. |
| `components` | Named component or subsystem instances and parameters. |
| `subsystems` | Reusable definitions with internal connections and public ports. |
| `signals` | Destination input mapped to its source output. |
| `expose` | EMS signal names mapped to a component port and access mode. |
| `feeder` | Radial branches, slack voltage, power base, and meter-to-bus connections. |

## Interval data

Use constants, arrays aligned to the base interval, or a CSV binding with `file` and `column`. A CSV binding resolves relative to the experiment file and uses a `time` column with ISO 8601 timestamps and UTC offsets. Power profiles represent interval averages in kW. An EV uses its arrival energy at connection and reports its departure energy immediately before departure. [Input compilation](scenario.py#L37)

A forecast record has `issued`, `target`, and `value` fields. At a decision time, the controller sees the most recent version of each target whose issue time has passed. The run preserves the forecast actually shown to the controller. [Forecast selection](scenario.py#L63)

## Execution order

Let $`t_k`$ denote the start of base interval $`k`$, $`\Delta t`$ the interval duration in seconds, and $`m`$ the controller period in base intervals. The runtime schedules controller decisions at

```math
t_{jm}=t_0+jm\Delta t,\qquad j=0,1,\ldots
```

At the start of interval $`k`$, telemetry includes completed samples that have become available through the gateway. The runtime calls the EMS when a decision is due, processes pending command deliveries, expires old commands, and evaluates the components in dependency order. It then calculates the metering and feeder outputs and updates the state of delay blocks. Each row has an interval start and end. A measurement record identifies its sample time and when it became available. [Runtime](runtime.py#L78)

The scenario can override the delivery delay at each issuing step. Commands issued or due for delivery while the gateway is offline are dropped. A setpoint already delivered remains active until its configured expiry. `warmup_steps` runs the model before the assessed operating period. `recovery_steps` marks the final portion of the run so settlement can report it separately. The Python simulation object can checkpoint component state, pending commands, and recorded history in process. [Scenario timing](scenario.py) · [Simulation state](runtime.py)

## Engine modules

| Module | Responsibility |
| --- | --- |
| [`models.py`](models.py), [`network.py`](network.py) | Equipment state updates and balanced feeder calculation. See the [model equations](models.md). |
| [`scenario.py`](scenario.py), [`runtime.py`](runtime.py) | Data binding, event order, signal timing, and trace generation. |
| [`controller.py`](controller.py), [`openems.py`](openems.py), [`gym.py`](gym.py) | Controller sessions, the ESS gateway, and policy execution. See the [controller guide](../ems/README.md). |
| [`settlement.py`](settlement.py) | [Energy and cash-flow accounting](settlement.md). |
| [`workflow.py`](workflow.py), [`assessment.py`](assessment.py), [`evidence.py`](evidence.py) | Experiment execution, thresholds, trace errors, and independent reference checks. |
| [`release.py`](release.py), [`batch.py`](batch.py), [`campaign.py`](campaign.py), [`reporting.py`](reporting.py) | Parallel comparisons, controller mutation cases, and structured reports. |
| [`diagnosis.py`](diagnosis.py), [`interop.py`](interop.py), [`assistant.py`](assistant.py) | Trace evidence, local MCP tools, and constrained draft changes. |
| [`figure.py`](figure.py), [`api.py`](api.py) | Figure rendering and public Python entry points. |

Use the [examples](../examples/README.md) for executable installations and the [verification guide](../tests/README.md) for the corresponding checks.

## Streaming interval results

For long time series, instantiate `Simulation(experiment, retain_rows=False)` and consume each result from `advance` or `step`. The runtime preserves delayed telemetry up to its configured history window. The caller collects the metrics or stores the interval rows needed for later analysis. Use the retained execution path for built-in settlement, trace assessments, and complete run reports. See the [annual feeder measurements](../field/feeder.md#annual-time-series-results).
