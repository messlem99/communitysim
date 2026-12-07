# Installation and Experiment Reference

A saved experiment is a JSON object with `installation`, `experiment`, and optional `controller` and `controllers` entries. The compiler resolves model structure before the scenario binds its inputs. To inspect an unfamiliar configuration, start with the interface report.

```sh
energy-workspace inspect examples/registered.json > interface.json
energy-workspace validate examples/registered.json
```

## Installation

| Key | Contents |
| --- | --- |
| `meters` | Map from meter ID to owner ID. Each power component identifies the meter at its AC boundary. |
| `components` | Map from instance ID to component type or subsystem, parameters, and a meter where required. |
| `subsystems` | Reusable definitions for component instances, signal links, and subsystem terminals. |
| `signals` | Map from destination port to source port. Units must agree. Each destination has a single source. |
| `expose` | Map from controller-facing name to `source` and `access`. Read access selects an output. Write access selects a command input. |
| `feeder` | Balanced radial network model, slack and base quantities, branches, and a bus binding for each meter. |

An equipment port is named by instance and terminal. For example, `battery.request` is a requested AC setpoint and `battery.power` is the AC power after local limits. A meter produces signed power and separate import and export quantities such as `meter/home.power`, `meter/home.import`, and `meter/home.export`. EMS names occupy a separate namespace and can be filtered and renamed by a controller registry entry. [Compiler](../engine/compiler.py) · [Component equations](../engine/models.md)

## Time and availability

| Entry | Interpretation |
| --- | --- |
| `start` | First interval start as an ISO 8601 timestamp with UTC offset |
| `seconds`, `steps` | Base-interval duration and interval count |
| `controller_period` | Number of base intervals between EMS decisions |
| `warmup_steps`, `recovery_steps` | Initial warm-up and final recovery windows used when interpreting an experiment |
| `gateway` | Common availability state as one value or a time series |
| `command_delay` | Delay from issuance to delivery in whole base intervals, as a scalar or series |
| `forecasts` | Forecast revisions keyed by the configured feed. Each record declares `issued`, `target`, and `value`. |

For a base interval from $`t_k`$ to $`t_{k+1}`$, the controller sees measurements whose availability time is at or before $`t_k`$. A completed-interval meter measurement represents the power over the interval. A state such as stored energy is sampled at the interval end. A forecast for a future target is visible at or after its issue time. [Scenario compiler](../engine/scenario.py) · [Runtime](../engine/runtime.py)

## Input series

Bind each externally driven port under `experiment.inputs`. Supply a constant, an array with one value per interval, or a CSV reference resolved relative to the experiment file.

```json
{
  "house.demand": {"file": "profiles.csv", "column": "demand_kw"},
  "pv.generation": 0,
  "battery.charge_limit": [2, 2, 1, 1]
}
```

The CSV uses a `time` column with timezone-aware timestamps aligned to the experiment intervals. Power samples describe the interval average for the named input. A complete four-step configuration demonstrates how recorded profiles, availability, participant behavior, and controller commands combine. [Site example](../examples/site.json) · [Profile file](../examples/profiles.csv)

## Controller registry

Register each controller with a `driver` and maps of local names to installation-facing `observations`, `actions`, and optional `forecasts`. Select one entry with `"controller": {"type": "registered", "id": "Scheduled"}`. The binding resolves access, units and command destinations before the experiment runs. [Registry example](../examples/registered.json) · [Controller guide](../ems/README.md#registered-controllers)

## Assessment windows

An assessment names a metric, target signal or economic result, and bounds. A `window` of `[start, stop]` uses the half-open interval range $`[start, stop)`$. A trace reference is indexed on the experiment time grid. Its expected values are evidence for the assessment and do not drive the model.

For operational response, a trigger may have a deadline expressed in intervals or seconds. The seconds mode evaluates the timestamp attached to the event and the timestamp attached to the observed state. For financial comparisons, document the settlement period, rules, eligible meter set, and treatment of recovery and end-of-run state. [Assessment code](../engine/assessment.py) · [Settlement equations](../engine/settlement.md)

## Compare runs

```sh
energy-workspace suite examples/site.json examples/controllers.json --jobs 2 > suite.json
energy-workspace compare reference.json candidate.json
```

The suite produces a map of controller ID to run report. Extract the two run reports you intend to compare. The comparison checks the resolved installation and experiment so that a change in the environment cannot be attributed to the controller. [Experiment workflow](../engine/workflow.py)

## Branch diagnostics

Set `installation.feeder.branch_outputs` to true to record current magnitude and active and reactive losses for each energized radial branch. The branch identifier is the downstream bus. Signals use `branch/<bus>.current` in per unit, `branch/<bus>.loss` in kW, and `branch/<bus>.reactive_loss` in kvar. The compiler declares these as interval-end outputs. Use the [feeder guide](../field/feeder.md) for the electrical base, equations, and numerical tolerances.

## Gateway and channel timing

Declare each gateway in `installation.gateways` and select its name on each readable or writable entry in `installation.expose`. Omit the selection to use the default gateway. `delay`, `telemetry_delay` and `expiry` use the simulation tick as their unit. A read binding can override telemetry delay. In `experiment.gateways` and `experiment.channels`, supply per-tick `online` flags or `command_delay` values independently. Channel settings take precedence for command delay. The default experiment gateway availability acts as a master enable.

| Command order | Behavior |
| --- | --- |
| `arrival` | Apply valid commands in arrival order, including an older issue that arrives late. |
| `latest` | Discard an arriving command if a newer issue has already been applied on that channel. |
| `fifo` | Hold later issues behind earlier scheduled deliveries on the same channel. |

A delivery can fail when availability changes between issue and arrival. Each trace records delivery, supersession, and offline issues separately from equipment response.

## Voltage-dependent equipment

A `battery_inverter` or `inverter` accepts independent active and reactive requests. Its nameplate apparent power and priority select the feasible operating point. Bind a voltage-sensitive input to a feeder bus with `installation.voltage_inputs`, for example `{"inverter.voltage": "bus2"}`. The runtime evaluates configured volt/var responses and ZIP load fractions against the solved voltages. It iterates from the same interval-start component state until the configured voltage residual converges, then commits the state once. The feeder accepts `coupling_iterations`, `coupling_tolerance` and `coupling_relaxation` to configure the iteration. [Equipment equations](../engine/models.md)

A read binding can set `telemetry_availability` to `"acquisition_and_delivery"` when an outage should leave a measurement gap after the route has recovered. Both the sampled interval and the delivery interval must be online. The default `"delivery"` models a device that retains its measurements during an interruption and can deliver them according to its configured delay. For an HTTP controller with `"transport": "gateway"`, `transport_gateway` selects the named path that controls step-message delivery. [Controller protocol](../ems/README.md)
