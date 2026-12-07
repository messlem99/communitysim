"""Bind local controller ports to the compiled installation interface."""

from dataclasses import replace
from datetime import datetime
from operator import ge, gt, le, lt

from .compiler import fields, ident
from .models import Port


OPERATORS = {"gt": gt, "ge": ge, "lt": lt, "le": le}
RESERVED = {"registered", "schedule", "rules", "http", "graph", "rl", "mpc", "python"}


def rules(model, config, run_id):
    fields(config, "type version rules fallback max_age", ("rules",))
    ordered = config["rules"]
    if not isinstance(ordered, list) or not ordered:
        raise ValueError("rule controller requires an ordered list of rules")

    def assignments(commands):
        if not isinstance(commands, dict):
            raise ValueError("commands must be an object")
        for key, value in commands.items():
            entry = model.exposed.get(key)
            if entry is None or entry["access"] != "write":
                raise ValueError(f"{key}: no writable controller port")
            model.inputs[entry["source"]].check(value, key)
        return commands

    fallback = assignments(config.get("fallback", {}))
    age = Port("s", 0).check(config["max_age"], "max_age") if "max_age" in config else None
    compiled = []
    for rule in ordered:
        fields(rule, "input operator threshold conditions match commands", ("commands",))
        if "conditions" in rule:
            if rule.keys() & {"input", "operator", "threshold"}:
                raise ValueError("Specify either a single condition or a group.")
            conditions = rule["conditions"]
        else:
            conditions = [{key: value for key, value in rule.items() if key not in ("commands", "match")}]
        mode = rule.get("match", "all")
        if mode not in ("all", "any") or not isinstance(conditions, list) or not conditions:
            raise ValueError("A rule needs conditions and an all or any match mode.")
        for condition in conditions:
            fields(condition, "input operator threshold", ("input", "operator", "threshold"))
            entry = model.exposed.get(condition["input"])
            if entry is None or entry["access"] != "read" or condition["operator"] not in OPERATORS:
                raise ValueError(f'{condition["input"]}: invalid observation or comparison operator')
            Port("threshold").check(condition["threshold"], "threshold")
        compiled.append((conditions, all if mode == "all" else any, assignments(rule["commands"])))
    if run_id is None:
        return None

    def controller(frame):
        if not frame["gateway"]:
            controller.debug = {}
            return {}
        now = datetime.fromisoformat(frame["time"])
        def matches(condition):
            reading = frame["measurements"][condition["input"]]
            stamp = reading["time"]
            fresh = age is None or (stamp is not None and
                                    0 <= (now - datetime.fromisoformat(stamp)).total_seconds() <= age)
            return (reading["quality"] in ("available", "imputed") and reading["value"] is not None and fresh
                    and OPERATORS[condition["operator"]](reading["value"], condition["threshold"]))

        for index, (conditions, group, commands) in enumerate(compiled):
            if group(matches(condition) for condition in conditions):
                controller.debug = {"matched_rule": index + 1}
                return fallback | commands
        controller.debug = {"matched_rule": 0}
        return fallback.copy()

    return controller


def selected(config):
    selection = config.get("controller", {})
    if selection.get("type") != "registered":
        return selection
    fields(selection, "type id", ("id",))
    name = ident(selection["id"])
    library = config.get("controllers", {})
    if not isinstance(library, dict) or name not in library:
        raise ValueError(f"unknown registered controller {name}")
    entry = library[name]
    fields(entry, "driver observations actions forecasts preprocess", ("driver", "observations", "actions"))
    return selection | entry


def browser_driver(controller):
    return controller["driver"] if controller.get("type") == "registered" else controller


def bindings(model, config):
    reads, writes = config["observations"], config["actions"]
    forecasts = config.get("forecasts", {})
    driver = config["driver"]
    if not isinstance(driver, dict) or driver.get("type") == "registered":
        raise ValueError("registered drivers must be concrete")
    if driver.get("type") not in RESERVED:
        if not isinstance(driver.get("version"), str) or not driver["version"].strip():
            raise ValueError("custom controller drivers require a version")
    for mapping in (reads, writes, forecasts):
        if not isinstance(mapping, dict) or any(
            not isinstance(endpoint, str) or not endpoint for endpoint in mapping.values()
        ) or len(set(mapping.values())) != len(mapping):
            raise ValueError("controller bindings must be one-to-one objects")
        for name in mapping:
            ident(name)
    if reads.keys() & writes.keys():
        raise ValueError("controller input and output names must be distinct")
    exposed = {}
    for ports, mode in ((reads, "read"), (writes, "write")):
        for name, endpoint in ports.items():
            entry = model.exposed.get(endpoint)
            if entry is None or entry["access"] != mode:
                raise ValueError(f"{name}: {endpoint} must expose {mode} access")
            exposed[name] = entry
    filtered = {}
    for name, endpoint in forecasts.items():
        if endpoint not in model.forecasts:
            raise ValueError(f"{name}: unknown forecast {endpoint}")
        filtered[name] = model.forecasts[endpoint]
    preprocess = config.get("preprocess", {})
    if not isinstance(preprocess, dict) or preprocess.keys() - reads.keys():
        raise ValueError("Preprocessing must name bound observations.")
    for name, spec in preprocess.items():
        fields(spec, "offset scale minimum maximum missing")
        for value in spec.values():
            Port("preprocess").check(value, name)
        if spec.get("scale", 1) <= 0 or spec.get("minimum", -float("inf")) > spec.get("maximum", float("inf")):
            raise ValueError(f"{name}: invalid preprocessing limits or scale")
    if driver["type"] == "mpc" and preprocess:
        raise ValueError("The built-in MPC uses physical units for its energy input.")
    return replace(model, exposed=exposed, forecasts=filtered)


def bind_registered(bind, model, config, steps, run_id, adapters):
    local = bindings(model, config)
    control = bind(local, config["driver"], steps, run_id, adapters)
    if run_id is None:
        return None

    def controller(frame):
        local_frame = frame | {
            "measurements": {name: frame["measurements"][signal].copy()
                             for name, signal in config["observations"].items()},
            "forecasts": {name: [item.copy() for item in frame["forecasts"].get(signal, [])]
                          for name, signal in config.get("forecasts", {}).items()},
        }
        for name, spec in config.get("preprocess", {}).items():
            reading = local_frame["measurements"][name]
            value = reading["value"] if reading["quality"] == "available" else spec.get("missing")
            if value is not None:
                scaled = (value - spec.get("offset", 0)) / spec.get("scale", 1)
                reading["value"] = Port("preprocessed").check(
                    min(spec.get("maximum", float("inf")), max(spec.get("minimum", -float("inf")), scaled)), name)
                if reading["quality"] != "available":
                    reading["quality"] = "imputed"
        commands = control(local_frame)
        controller.debug = getattr(control, "debug", {})
        if not isinstance(commands, dict) or commands.keys() - config["actions"].keys():
            raise ValueError("controller returned an unmapped command")
        return {config["actions"][name]: value for name, value in commands.items()}

    if hasattr(control, "finish"):
        controller.finish = control.finish
    return controller
