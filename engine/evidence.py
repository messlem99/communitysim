"""Assess independently supplied field outcomes after a simulation has finished."""

import csv
import json
from hashlib import sha256
from io import StringIO
from math import fsum, hypot

from .compiler import fields
from .models import Port
from .scenario import timestamp
from .workflow import run


def read_checked(root, asset):
    fields(asset, "file sha256", ("file", "sha256"))
    data = (root / asset["file"]).read_bytes()
    if sha256(data).hexdigest() != asset["sha256"]:
        raise ValueError(f"{asset['file']}: evidence checksum mismatch")
    return data


def qualification(spec, root):
    fields(spec, "case source conditions experiment observations window comparisons forcing",
           ("case", "source", "conditions", "experiment", "window", "comparisons"))
    if spec["case"] not in ("stream", "dingle", "ate", "installation"):
        raise ValueError("case must be stream, dingle, ate, or installation")
    for key in ("source", "conditions"):
        if not isinstance(spec[key], str) or not spec[key].strip():
            raise ValueError(f"{key} must document the evidence")
    asset = spec["experiment"]
    config = json.loads(read_checked(root, asset))
    if any("expected" in test for test in config["experiment"].get("tests", {}).values()):
        raise ValueError("keep reference outcomes out of the execution configuration")
    if config.get("controller", {}).get("type", "schedule") != "schedule":
        raise ValueError("field qualification requires a reproducible scheduled input")
    if not isinstance(spec["comparisons"], dict):
        raise ValueError("comparisons must be named objects")
    keys = spec["comparisons"].keys()
    required = {
        "stream": {"battery_power", "stored_energy"},
        "dingle": {"meter_power"},
        "ate": {"settlement_total"},
        "installation": {"meter_power"},
    }[spec["case"]]
    if not required <= keys:
        raise ValueError(f"{spec['case']} requires comparisons {sorted(required)}")
    certain = spec.get("observations")
    if any(item.get("mode", "trace") == "trace" for item in spec["comparisons"].values()) and not certain:
        raise ValueError("trace comparisons require an independent observations asset")

    def references(obj):
        if isinstance(obj, dict):
            if "file" in obj:
                yield obj["file"]
            for value in obj.values():
                yield from references(value)
        elif isinstance(obj, list):
            for value in obj:
                yield from references(value)

    experiment_path = (root / asset["file"]).resolve().parent
    referenced = {(experiment_path / file).resolve() for file in references(config)}
    if "forcing" in spec or spec["case"] == "installation":
        forcing = {}
        for file in spec.get("forcing", []):
            value = sha256(read_checked(root, file)).hexdigest()
            forcing[(root / file["file"]).resolve()] = value
        if referenced != forcing.keys():
            raise ValueError("pin every forcing file referenced by the experiment")
    if certain:
        wanted = (root / certain["file"]).resolve()
        if any(location == wanted or sha256(location.read_bytes()).hexdigest() == certain["sha256"]
               for location in referenced):
            raise ValueError("outcome data cannot also be a scenario input")
    report = run(config, (root / asset["file"]).resolve().parent)
    if report["status"] != "completed":
        return {"case": spec["case"], "status": "execution_error", "run": report}
    start, stop = spec["window"]
    if any(type(index) is not int for index in (start, stop)) or not 0 <= start < stop <= len(report["rows"]):
        raise ValueError("window must select a nonempty held-out interval range")
    readings = {}
    if certain:
        table = csv.DictReader(StringIO(read_checked(root, certain).decode("utf-8-sig"), newline=""))
        if "time" not in (table.fieldnames or ()) or len(set(table.fieldnames)) != len(table.fieldnames):
            raise ValueError("outcomes CSV needs a time column and unique column names")
        for row in table:
            when = timestamp(row["time"])
            if when in readings:
                raise ValueError("duplicate observation timestamp")
            readings[when] = row
    checks = {}
    for name, item in spec["comparisons"].items():
        fields(item, "signal column max_error mode expected statistic window unit", ("signal", "max_error"))
        limit = Port("error", 0).check(item["max_error"], name)
        signal = item["signal"]
        mode = item.get("mode", "trace")
        if name == "settlement_total" and mode != "settlement":
            raise ValueError("settlement_total requires an economic outcome")
        if name in ("battery_power", "stored_energy", "meter_power") and mode != "trace":
            raise ValueError(f"{name} requires timestamped outcomes")
        lo, hi = item.get("window", (start, stop))
        if any(type(index) is not int for index in (lo, hi)) or not start <= lo < hi <= stop:
            raise ValueError(f"{name}: comparison window must be inside the declared evidence window")
        selected = report["rows"][lo:hi]
        if mode == "trace":
            outputs = report["resolved"]["manifest"]["outputs"]
            devices = report["resolved"]["manifest"]["topology"]["devices"]
            device = signal.rsplit(".", 1)[0]
            if name in ("battery_power", "stored_energy"):
                endpoint = ".power" if name == "battery_power" else ".energy"
                if devices.get(device, {}).get("type") not in {"Battery", "BatteryInverter", "ProtectedBattery"} or not signal.endswith(endpoint):
                    raise ValueError(f"{name} must refer to a battery output")
            if name == "meter_power" and not (signal.startswith("meter/") and signal.endswith(".power")):
                raise ValueError("meter_power must refer to a meter output")
            spec_unit = outputs[signal]["unit"]
            if item.get("unit", spec_unit) != spec_unit or spec["case"] == "installation" and "unit" not in item:
                raise ValueError(f"{name}: specify the signal unit {spec_unit}")
            clock = "start" if outputs[signal]["timestamp"] == "interval_start" else "end"
            value_col = item["column"]
            if value_col not in table.fieldnames:
                raise ValueError(f"{name}: unknown observation column {value_col}")
            pairs = []
            for row in selected:
                sample = readings.get(timestamp(row[clock]), {}).get(value_col)
                if sample is not None and sample.strip():
                    pairs.append((row, Port("outcome").check(float(sample), name)))
            if len(pairs) != len(selected):
                checks[name] = {"status": "inconclusive", "reason": "missing independent outcome samples",
                                "samples": len(pairs), "expected_samples": len(selected)}
                continue
            residuals = [row["signals"][signal] - reference for row, reference in pairs]
            index = max(range(len(pairs)), key=lambda i: abs(residuals[i]))
            worst, expected = pairs[index]
            actual = worst["signals"][signal]
            rmse = hypot(*residuals) / len(pairs)**.5
            bias = fsum(residuals) / len(pairs)
            maximum = abs(residuals[index])
            metrics = {"absolute_max": maximum, "rmse": rmse, "absolute_bias": abs(bias)}
            statistic = item.get("statistic", "absolute_max")
            if statistic not in metrics:
                raise ValueError(f"{name}: unknown error statistic {statistic}")
            error = metrics[statistic]
            evidence = {"time": worst[clock], "samples": len(pairs), "unit": spec_unit,
                        "statistic": statistic, "rmse": rmse, "bias": bias, "absolute_max": maximum}
        elif mode == "settlement":
            if lo != 0 or hi != len(report["rows"]):
                raise ValueError("settlement comparison requires the full settlement period")
            actual = Port("currency").check(report["settlement"][signal], name)
            expected = Port("currency").check(item["expected"], name)
            error = abs(actual - expected)
            evidence = {"samples": 1}
        else:
            raise ValueError(f"{name}: unknown comparison mode")
        checks[name] = evidence | {"status": "passed" if error <= limit else "failed",
                                   "actual": actual, "reference": expected, "error": error, "limit": limit}
    statuses = {check["status"] for check in checks.values()}
    state = "failed" if "failed" in statuses else ("inconclusive" if "inconclusive" in statuses else "passed")
    return {"case": spec["case"], "status": state, "source": spec["source"],
            "conditions": spec["conditions"], "window": spec["window"], "observations": certain,
            "experiment_asset": asset, "forcing_assets": spec.get("forcing", []),
            "comparisons": checks, "run": report}
