import csv
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from math import fsum, isclose
from pathlib import Path

from .assessment import validate_tests
from .compiler import fields
from .models import DEMAND, FLAG, POWER, Port


@dataclass
class Experiment:
    model: object
    times: tuple
    hours: float
    inputs: dict
    gateway: tuple
    settlement: dict | None
    tests: dict
    forecasts: dict
    controller_period: int
    warmup: int
    recovery: int
    command_delay: tuple
    gateways: dict
    channels: dict


def timestamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError(f"timestamp requires a UTC offset: {value}")
    return stamp.astimezone(timezone.utc)


def series(value, times, path, port, name):
    if isinstance(value, dict):
        fields(value, "file column", ("file", "column"))
        with (path / value["file"]).open(newline="", encoding="utf-8-sig") as file:
            rows = csv.DictReader(file)
            if not {"time", value["column"]} <= set(rows.fieldnames or ()):
                raise ValueError(f"{name}: required columns are absent")
            data = {}
            for row in rows:
                time = timestamp(row["time"])
                if time in data:
                    raise ValueError(f"{name}: duplicate timestamp {time.isoformat()}")
                data[time] = float(row[value["column"]])
        try:
            values = [data[time] for time in times]
        except KeyError as exc:
            raise ValueError(f"{name}: missing sample at {exc.args[0].isoformat()}") from exc
    elif isinstance(value, list):
        values = value
    else:
        values = [value] * len(times)
    if len(values) != len(times):
        raise ValueError(f"{name}: expected {len(times)} samples, got {len(values)}")
    return tuple(port.check(v, name) for v in values)


def forecast_binding(records, name):
    targets = defaultdict(dict)
    if not isinstance(records, list):
        raise ValueError(f"{name}: forecasts must be an array of issued versions")
    for record in records:
        fields(record, "issued target value", ("issued", "target", "value"))
        issued, target = timestamp(record["issued"]), timestamp(record["target"])
        if issued > target or issued in targets[target]:
            raise ValueError(f"{name}: forecast is issued after its target or duplicated")
        targets[target][issued] = Port("forecast").check(record["value"], name)
    return {
        target: (tuple(sorted(versions)), versions)
        for target, versions in targets.items()
    }


def forecasts_at(experiment, index):
    time = experiment.times[index]
    visible = {}
    for name, spec in experiment.model.forecasts.items():
        records = experiment.forecasts[name]
        visible[name] = []
        start = experiment.times[0]
        interval = experiment.times[1] - start
        for offset in range(spec["horizon"]):
            target = time + interval * offset
            if target not in records:
                continue
            issued_times, values = records[target]
            latest = bisect_right(issued_times, time) - 1
            if latest >= 0:
                issued = issued_times[latest]
                visible[name].append({
                    "issued": issued.isoformat(), "target": target.isoformat(), "value": values[issued],
                })
    return visible


def compile_experiment(model, config, path=Path("."), contracts=None):
    fields(config, "start seconds steps inputs gateway settlement tests forecasts controller_period warmup_steps recovery_steps command_delay gateways channels",
           ("start", "seconds", "steps"))
    start = timestamp(config["start"])
    seconds, steps = config["seconds"], config["steps"]
    if any(type(value) is not int or value <= 0 for value in (seconds, steps)):
        raise ValueError("seconds and steps must be positive integers")
    period = config.get("controller_period", 1)
    warmup = config.get("warmup_steps", 0)
    recovery = config.get("recovery_steps", 0)
    if type(period) is not int or not 1 <= period <= steps:
        raise ValueError("controller_period must be a positive number of base steps")
    if any(type(n) is not int or n < 0 for n in (warmup, recovery)) or warmup + recovery >= steps:
        raise ValueError("warm-up and recovery must leave an operating interval")
    times = tuple(start + timedelta(seconds=index * seconds) for index in range(steps + 1))
    inputs = {}
    manifest = model.manifest()["inputs"]
    supplied = config.get("inputs", {})
    unknown = supplied.keys() - manifest.keys()
    if unknown:
        raise ValueError(f"scenario cannot bind {sorted(unknown)}")
    for name, spec in manifest.items():
        if name in supplied:
            inputs[name] = series(supplied[name], times[:-1], path, model.inputs[name], name)
        elif spec["required"]:
            raise ValueError(f"missing scenario input {name}")

    gateway = series(config.get("gateway", 1), times[:-1], path, FLAG, "gateway")
    command_delay = series(config.get("command_delay", model.gate["delay"]),
                           times[:-1], path, Port("steps", 0), "command_delay")
    if any(type(delay) is not int and not delay.is_integer() for delay in command_delay):
        raise ValueError("command_delay requires whole base steps")
    command_delay = tuple(map(int, command_delay))
    def networks(key, allowed):
        result = {}
        for name, spec in config.get(key, {}).items():
            if name not in allowed:
                raise ValueError(f"{key}: unknown link {name}")
            fields(spec, "online command_delay")
            if key == "channels" and "command_delay" in spec and model.exposed[name]["access"] != "write":
                raise ValueError(f"{name}: only write channels can delay commands")
            entry = {}
            if "online" in spec:
                entry["online"] = series(spec["online"], times[:-1], path, FLAG, name)
            if "command_delay" in spec:
                delays = series(spec["command_delay"], times[:-1], path, Port("steps", 0), name)
                if any(int(delay) != delay for delay in delays):
                    raise ValueError(f"{name}: command delay requires whole base steps")
                entry["command_delay"] = tuple(map(int, delays))
            result[name] = entry
        return result

    gateways = networks("gateways", model.gateways)
    channels = networks("channels", model.exposed)
    settlement = config.get("settlement")
    if settlement is not None:
        fields(settlement, "interval_steps import export sharing eligible allocation flexibility tariffs wear terminal version contract terms",
               ("interval_steps", "eligible"))
        span = settlement["interval_steps"]
        if type(span) is not int or span <= 0 or any(n % span for n in (steps, warmup, recovery)):
            raise ValueError("settlement needs complete intervals")
        eligible = settlement["eligible"]
        if not isinstance(eligible, list) or set(eligible) - model.meters.keys() or len(set(eligible)) != len(eligible):
            raise ValueError("eligible must list distinct installation meters")
        settlement = settlement.copy()
        tariffs = settlement.get("tariffs", {})
        if tariffs.keys() - model.meters.keys():
            raise ValueError("tariffs refer to unknown meters")
        for meter in model.meters:
            tariff = tariffs.get(meter, {})
            fields(tariff, "import export")
            if any(key not in tariff and key not in settlement for key in ("import", "export")):
                raise ValueError(f"{meter}: import and export tariffs are required")
        settlement["tariffs"] = {
            meter: {key: series(value, times[:-1:span], path, Port("currency/kWh"), meter)
                    for key, value in tariff.items()}
            for meter, tariff in tariffs.items()
        }
        version = settlement.get("version", "interval-v1")
        if not isinstance(version, str) or not version.strip():
            raise ValueError("settlement version must be a nonempty identifier")
        settlement["version"] = version
        contract = settlement.get("contract")
        if contract is not None and (contract, version) not in (contracts or {}):
            raise ValueError(f"unregistered settlement contract {contract!r}, version {version!r}")
        if "terms" in settlement:
            if not isinstance(settlement["terms"], dict):
                raise ValueError("settlement terms must be an object")
            if contract is None:
                raise ValueError("additional settlement terms require a registered contract")
        for group, unit in (("wear", "kW"), ("terminal", "kWh")):
            for signal, rate in settlement.get(group, {}).items():
                if signal not in model.outputs or model.outputs[signal].unit != unit:
                    raise ValueError(f"{group}: {signal} must have unit {unit}")
                Port("rate", 0).check(rate, signal)
        for key in ("import", "export", "sharing"):
            settlement[key] = series(
                settlement.get(key, 0), times[:-1:span], path, Port("currency/kWh"), key
            )

        allocation = settlement.get("allocation", {})
        owners = set(model.meters.values())
        if not isinstance(allocation, dict) or allocation.keys() - owners:
            raise ValueError("sharing allocation must name installation owners")
        if allocation:
            weights = [Port("share", 0, 1).check(weight, owner)
                       for owner, weight in allocation.items()]
            if not isclose(fsum(weights), 1, rel_tol=0, abs_tol=1e-12):
                raise ValueError("sharing allocation must sum to one")
        flexibility = settlement.get("flexibility")
        if flexibility is not None:
            fields(flexibility, "meters baseline request payment penalty",
                   ("meters", "baseline", "request", "payment"))
            points = flexibility["meters"]
            if (not isinstance(points, list) or not points or
                    set(points) - model.meters.keys() or len(set(points)) != len(points)):
                raise ValueError("flexibility must name distinct installation meters")
            settlement["flexibility"] = flexibility | {
                name: series(flexibility.get(name, 0), times[:-1], path, port, name)
                for name, port in {
                    "baseline": POWER, "request": DEMAND,
                    "payment": Port("currency/kWh", 0), "penalty": Port("currency/kWh", 0),
                }.items()
            }

    tests = config.get("tests", {})
    validate_tests(tests, model, steps, settlement)
    tests = {
        name: ({"window": [warmup, steps]} if warmup and test["metric"] != "settlement" else {})
        | test | ({"expected": series(test["expected"], times[:-1], path,
                                       Port("reference"), name)} if test["metric"] == "trace" else {})
        for name, test in tests.items()
    }

    bindings = config.get("forecasts", {})
    if bindings.keys() != model.forecasts.keys():
        raise ValueError("forecast bindings must match the declared forecasts")
    forecasts = {name: forecast_binding(records, name) for name, records in bindings.items()}
    return Experiment(model, times, seconds / 3600, inputs, gateway, settlement, tests, forecasts, period, warmup, recovery, command_delay, gateways, channels)
