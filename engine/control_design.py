"""Declarative control blocks, portable dense policies, and battery MPC."""

from math import tanh
from operator import add, ge, gt, le, lt, mul, sub

from .compiler import fields, ident
from .models import Port


ARITHMETIC = {"add": add, "subtract": sub, "multiply": mul, "min": min, "max": max}
COMPARE = {"gt": gt, "ge": ge, "lt": lt, "le": le}
ARITY = {**dict.fromkeys((*ARITHMETIC, *COMPARE, "coalesce", "and", "or"), 2),
         "abs": 1, "not": 1, "select": 3, "clamp": 3}


def numeric(value, label):
    return Port("controller value").check(value, label)


def checked_object(value, label):
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    return value


def ports(model, outputs):
    if not outputs or any(model.exposed.get(name, {}).get("access") != "write" for name in outputs):
        raise ValueError("Select existing writable controller outputs.")


def operation(kind, args):
    if kind == "select":
        return args[1] if args[0] else args[2]
    if kind == "coalesce":
        return args[1] if args[0] is None else args[0]
    if any(value is None for value in args):
        return None
    if kind in ARITHMETIC:
        return ARITHMETIC[kind](*args)
    if kind in COMPARE:
        return int(COMPARE[kind](*args))
    if kind in ("and", "or"):
        return int(all(args) if kind == "and" else any(args))
    if kind == "not":
        return int(not args[0])
    if kind == "abs":
        return abs(args[0])
    return max(args[1], min(args[2], args[0]))


def graph(model, config, run_id):
    fields(config, "type version blocks outputs parameters", ("blocks", "outputs"))
    outputs = checked_object(config["outputs"], "outputs")
    params = checked_object(config.get("parameters", {}), "parameters")
    ports(model, outputs)
    for name, value in params.items():
        ident(name)
        numeric(value, name)
    available = {name for name, entry in model.exposed.items() if entry["access"] == "read"}
    compiled = []
    blocks = config["blocks"]
    if not isinstance(blocks, list) or not 1 <= len(blocks) <= 128:
        raise ValueError("A block controller needs 1 to 128 blocks.")
    for item in blocks:
        fields(item, "id op args value source index", ("id", "op"))
        name, kind = ident(item["id"]), item["op"]
        if name in available:
            raise ValueError(f"duplicate block name {name}")
        args = item.get("args", [])
        if not isinstance(args, list) or any(not isinstance(ref, str) or ref not in available for ref in args):
            raise ValueError(f"{name}: use earlier blocks or bound observations")
        if kind == "constant":
            get = ("value", numeric(item.get("value"), name))
        elif kind == "parameter" and item.get("source") in params:
            get = ("value", params[item["source"]])
        elif kind == "forecast" and item.get("source") in model.forecasts:
            index = item.get("index", 0)
            if type(index) is not int or not 0 <= index < model.forecasts[item["source"]]["horizon"]:
                raise ValueError(f"{name}: invalid forecast offset")
            get = ("forecast", (item["source"], index))
        elif kind in ARITY and len(args) == ARITY[kind]:
            get = (kind, args)
        else:
            raise ValueError(f"{name}: unsupported block or incorrect input count")
        compiled.append((name, *get))
        available.add(name)
    if any(not isinstance(ref, str) or ref not in available for ref in outputs.values()):
        raise ValueError("Each output must be wired to a block or observation.")
    if run_id is None:
        return None

    def control(frame):
        values = {name: entry["value"] if entry["quality"] in ("available", "imputed") else None
                  for name, entry in frame["measurements"].items()}
        for name, kind, args in compiled:
            if kind == "value":
                value = args
            elif kind == "forecast":
                feed, offset = args
                value = forecast_value(frame, feed, offset)
            else:
                value = operation(kind, [values[source] for source in args])
            values[name] = numeric(value, name) if value is not None else None
        control.debug = {name: values[name] for name, _, _ in compiled}
        return {action: values[name] for action, name in outputs.items() if values[name] is not None}

    return control


def forecast_value(frame, feed, offset):
    from datetime import datetime, timedelta

    target = datetime.fromisoformat(frame["time"]) + timedelta(seconds=offset * frame["interval_seconds"])
    return next((row["value"] for row in frame["forecasts"].get(feed, [])
                 if datetime.fromisoformat(row["target"]) == target), None)


def policy(model, config, run_id):
    fields(config, "type version inputs outputs layers missing", ("inputs", "outputs", "layers"))
    reads, writes = config["inputs"], config["outputs"]
    if (not isinstance(reads, list) or not reads or len(set(reads)) != len(reads)
            or any(model.exposed.get(name, {}).get("access") != "read" for name in reads)):
        raise ValueError("Policy inputs must be unique bound observations in training order.")
    outputs = checked_object(writes, "outputs")
    ports(model, outputs)
    for name, limits in outputs.items():
        if not isinstance(limits, list) or len(limits) != 2 or numeric(limits[0], name) >= numeric(limits[1], name):
            raise ValueError(f"{name}: expected two increasing action bounds")
        port = model.inputs[model.exposed[name]["source"]]
        for bound in limits:
            port.check(bound, name)
    layers = config["layers"]
    if not isinstance(layers, list) or not 1 <= len(layers) <= 12:
        raise ValueError("Expected 1 to 12 neural layers.")
    width = len(reads)
    for layer in layers:
        fields(layer, "weights bias activation", ("weights", "bias", "activation"))
        weights, bias = layer["weights"], layer["bias"]
        if (layer["activation"] not in ("linear", "relu", "tanh") or not isinstance(weights, list)
                or not 1 <= len(weights) <= 512 or not isinstance(bias, list) or len(bias) != len(weights)):
            raise ValueError("Invalid dense layer dimensions or activation.")
        for row, intercept in zip(weights, bias, strict=True):
            if not isinstance(row, list) or len(row) != width:
                raise ValueError("Layer input widths must match the preceding layer.")
            numeric(intercept, "bias")
            for coefficient in row:
                numeric(coefficient, "weight")
        width = len(weights)
    if len(writes) != width:
        raise ValueError("The final layer must have one unit per writable action.")
    missing = config.get("missing")
    if missing is not None:
        numeric(missing, "missing input")
    if run_id is None:
        return None

    def control(frame):
        vector = [frame["measurements"][name]["value"] for name in reads]
        if missing is None and None in vector:
            control.debug = {"input_unavailable": 1}
            return {}
        vector = [missing if value is None else value for value in vector]
        for layer in layers:
            activation = layer["activation"]
            vector = [numeric(sum(a*b for a, b in zip(row, vector, strict=True)) + intercept, "activation")
                      for row, intercept in zip(layer["weights"], layer["bias"], strict=True)]
            if activation == "relu":
                vector = [max(0, v) for v in vector]
            elif activation == "tanh":
                vector = [tanh(v) for v in vector]
        control.debug = dict(zip(writes, vector, strict=True))
        return {name: (low + (high - low) * (min(1, max(-1, value)) + 1) / 2)
                for (name, (low, high)), value in zip(writes.items(), vector, strict=True)}

    return control


def mpc(model, config, run_id):
    fields(config, "type version energy dispatch load price parameters",
           ("energy", "dispatch", "load", "price", "parameters"))
    read = model.exposed.get(config["energy"], {})
    if read.get("access") != "read" or model.outputs[read["source"]].unit != "kWh":
        raise ValueError("Bind the stored-energy observation in kWh.")
    ports(model, [config["dispatch"]])
    action = model.inputs[model.exposed[config["dispatch"]]["source"]]
    if action.unit != "kW":
        raise ValueError("Bind a signed battery dispatch command in kW.")
    for feed, unit in ((config["load"], "kW"), (config["price"], "currency/kWh")):
        if model.forecasts.get(feed, {}).get("unit") != unit:
            raise ValueError(f"Bind forecast {feed} in {unit}.")
    params = config["parameters"]
    fields(params, "capacity power horizon resolution target terminal_penalty export_price", ("capacity", "power"))
    capacity = Port("kWh", .001).check(params["capacity"], "capacity")
    power = Port("kW", .001).check(params["power"], "power")
    action.check(-power, "negative dispatch")
    action.check(power, "positive dispatch")
    horizon, resolution = params.get("horizon", 12), params.get("resolution", 30)
    if type(horizon) is not int or not 1 <= horizon <= 48 or type(resolution) is not int or not 4 <= resolution <= 60:
        raise ValueError("MPC needs 1–48 forecast intervals and 4–60 storage subdivisions.")
    target = Port("kWh", 0, capacity).check(params.get("target", capacity / 2), "target")
    penalty = Port("cost/kWh", 0).check(params.get("terminal_penalty", 1), "terminal penalty")
    export = Port("cost/kWh", 0).check(params.get("export_price", 0), "export price")
    states = [capacity * index / resolution for index in range(resolution + 1)]
    if run_id is None:
        return None

    def control(frame):
        energy = frame["measurements"][config["energy"]]["value"]
        data = []
        for offset in range(horizon):
            load, price = (forecast_value(frame, config[key], offset) for key in ("load", "price"))
            if load is None or price is None:
                break
            data.append((load, price))
        if energy is None or not data:
            control.debug = {"horizon": 0}
            return {}
        hours = frame["interval_seconds"] / 3600
        def choose(initial, following, load, price):
            def cost(next_state, downstream):
                command = (next_state - initial) / hours
                grid = load + command
                return hours * (max(grid, 0) * price + min(grid, 0) * export) + downstream
            return min((cost(next_state, downstream), (next_state - initial) / hours)
                       for next_state, downstream in zip(states, following, strict=True)
                       if abs(next_state - initial) <= hours * power + 1e-10)
        value = [penalty * abs(e - target) for e in states]
        for load, price in reversed(data[1:]):
            value = [choose(initial, value, load, price)[0] for initial in states]
        # Include the observed state itself as the feasible zero-dispatch choice
        # when the grid spacing exceeds what the battery can reach in one step.
        if not any(abs(e - energy) <= hours * power + 1e-10 for e in states):
            control.debug = {"horizon": len(data), "grid_resolution_limited": 1}
            return {config["dispatch"]: 0}
        objective, command = choose(energy, value, *data[0])
        control.debug = {"horizon": len(data), "objective": objective}
        return {config["dispatch"]: max(-power, min(power, command))}

    return control
