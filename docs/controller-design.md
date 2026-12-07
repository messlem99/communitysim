# Controller design

Open **Controller lab** from the example selector to run a graph, Python function, battery MPC or dense policy against the same installation. In **Controllers**, select an implementation, choose the readable signals and writable commands, give each an alias, and activate it. Run the experiment and select a time with the results cursor to inspect the controller's recorded intermediate values.

| Implementation | Authoring and execution |
| --- | --- |
| Rules | Combine predicates with **All** or **Any** and set the action for each matching rule. |
| Control blocks | Connect observations, parameters and earlier blocks to arithmetic, comparison, selection, clamp and other blocks. Connect the result to a writable action. |
| Python | Edit or import a source file. Generate a starter from the selected inputs and outputs, then implement the function. Optionally attach a trained model or other artifact. |
| Battery MPC | Bind stored energy and dispatch, select demand and tariff forecasts, and set horizon, energy and power limits, discretization and terminal value. |
| Dense policy | Import portable layers with ordered observation aliases, activations and action bounds. Use the Python runner for other model formats or custom preprocessing. |
| External | Register an approved HTTP endpoint and use the same signal bindings. [Controller protocol](../ems/README.md) |

Bindings determine the controller's visible measurements and allowable commands. You can apply scale, offset, bounds and a missing-value policy to each selected observation. A missing value is represented by `None` with the default policy. The inspection frame records measurement quality and observation time. Equipment and communication limits still determine which requested commands are delivered and what the equipment applies.

## Python controller

Bind `grid` to meter power, `energy` to stored energy, and `dispatch` to battery power. Set the numeric parameters or use the supplied defaults.

```python
def control(observation):
    power = observation["grid"]
    energy = observation["energy"]
    if power is None or energy is None:
        return {"dispatch": 0.0}

    threshold = parameters.get("peak_kw", 5.0)
    reserve = parameters.get("reserve_kwh", 2.0)
    discharge = parameters.get("discharge_kw", 3.0)
    debug["above_threshold"] = int(power > threshold)
    return {"dispatch": -discharge if energy > reserve and power > threshold else 0.0}
```

The runner supplies `parameters` and the optional uploaded `artifact` as bytes at initialization. During each call, `frame` carries the observation metadata, `forecast` carries available forecast vintages, and `debug` accepts named scalar values. A fresh worker initializes for each run. Setup and step deadlines bound calls that fail to return. The runner uses a read-only, non-root Docker container with networking disabled, resource limits and a private temporary directory.

Pull the standard environment before running Python controllers.

```sh
docker pull python:3.12-slim
energy-workspace workspace
```

To import an optimizer or policy library, build a local environment with the required packages and register it at startup. For example, put the following in a Dockerfile.

```dockerfile
FROM python:3.12-slim
RUN pip install --no-cache-dir numpy==2.4.0
```

```sh
docker build -t community-controller:numeric .
energy-workspace workspace --controller-image numeric=community-controller:numeric
```

Select `numeric` as the controller's runtime environment. For repeatable deployment, pin the base image by digest and record the versions of the packages used to train or serialize the artifact.

## Portable policy

The `inputs` list gives the exact training order. Each row of `weights` maps the preceding layer to one unit and pairs with one element of `bias`. Supported activations are `linear`, `relu` and `tanh`. Declare outputs in final-layer order. The runner clips the final activation to −1 through +1 and scales that interval to each command's configured lower and upper bound.

```json
{
  "type": "policy",
  "inputs": ["grid"],
  "outputs": {"dispatch": [-3, 3]},
  "layers": [
    {"weights": [[-0.2]], "bias": [0], "activation": "tanh"}
  ]
}
```

Use the same preprocessing and action conventions used during training. For controller training and evaluation against the same simulation model, see the [Gymnasium adapter](../engine/gym.py).
