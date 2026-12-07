"""Replay a measured two-plug charging installation over a full calendar month."""

import argparse
import csv
from collections import defaultdict
from datetime import datetime, timedelta
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from engine.evidence import qualification
from engine.models import DualChargerAllocation

from .cases import source
from .ev import AC_LIMIT_KW, HASH, URL

START = datetime(2023, 5, 1)
STOP = datetime(2023, 6, 1)
ZONE = ZoneInfo("Europe/Zurich")
MINUTE = timedelta(minutes=1)
PLUGS = ("CCS1", "CCS2")
FIELDS = ("Date and time", "Session", "Preq (W)", "P (W)")


def normalize(payload, start, stop):
    from openpyxl import load_workbook

    book = load_workbook(BytesIO(payload), read_only=True, data_only=True)
    records = {plug: {} for plug in PLUGS}
    try:
        for plug, series in records.items():
            rows = book[plug].values
            header = next(rows)
            columns = [header.index(name) for name in FIELDS]
            for row in rows:
                when, session, request, power = (row[i] for i in columns)
                if when is None or when < start:
                    continue
                if when >= stop:
                    break
                if when in series:
                    raise ValueError(f"{plug}: repeated minute {when}")
                if session is None:
                    # An explicitly empty session is distinct from a missing data row.
                    series[when] = (None, 0, 0 if power is None else power / 1000)
                else:
                    series[when] = (session,
                                    request / 1000 if type(request) in (float, int) and request >= 0 else None,
                                    power / 1000 if type(power) in (float, int) and power >= 0 else None)
    finally:
        book.close()
    return records


def packed(file):
    return {"file": file.name, "sha256": sha256(file.read_bytes()).hexdigest()}


def split_windows(samples, start, stop):
    timeline = []
    current = []
    steps = (stop - start) // MINUTE
    for i in range(steps):
        when = start + i * MINUTE
        values = [samples[plug].get(when, (None, None, None)) for plug in PLUGS]
        # Both controller inputs and outcomes must exist. Retain every gap as a split between cases.
        if any(request is None or power is None for _, request, power in values):
            if current:
                timeline.append(current)
                current = []
            continue
        current.append((when, values))
    if current:
        timeline.append(current)
    if not timeline:
        raise ValueError("the charging workbook contains no simultaneous complete measurements")
    return timeline, steps


def station_inputs(window):
    """Align requests and mark a new session even when no idle minute intervenes."""
    previous = [None, None]
    for _, values in window:
        inputs = {"station_limit": AC_LIMIT_KW}
        for i, (session, request, _) in enumerate(values):
            prefix = f"plug{i + 1}"
            inputs[prefix + "_request"] = request
            inputs[prefix + "_connected"] = int(session is not None)
            inputs[prefix + "_new_session"] = int(session is not None and session != previous[i])
            previous[i] = session
        yield inputs


def fit(payload):
    windows, _ = split_windows(normalize(payload, datetime(2023, 4, 1), START), datetime(2023, 4, 1), START)
    active = []
    for window in windows:
        for inputs, (_, values) in zip(station_inputs(window), window, strict=True):
            if inputs["plug1_connected"] or inputs["plug2_connected"]:
                active.append((inputs, tuple(power for _, _, power in values)))
    if not active:
        raise ValueError("the April calibration period contains no active CCS samples")

    def squared_error(delay):
        station = DualChargerAllocation({"station_power": AC_LIMIT_KW, "startup_seconds": delay})
        state = station.initial()
        total = 0
        for inputs, measured in active:
            state, simulated = station.step(state, inputs, 1 / 60)
            total += sum((actual - modeled)**2 for actual, modeled in zip(measured, simulated.values(), strict=True))
        return total

    return min(range(0, 241, 5), key=squared_error)


def study(output, limit_kw, *, calibrated=False, month=None):
    payload = source(output / "sources", "Measurement_data.xlsx", {"Measurement_data.xlsx": (URL, HASH)})
    delay = fit(payload) if calibrated else 0
    month = month or (6 if calibrated else 5)
    if calibrated and month != 6:
        raise ValueError("the calibrated comparison uses the June holdout")
    start, stop = (STOP, datetime(2023, 7, 1)) if month == 6 else (START, STOP)
    timeline, steps = split_windows(normalize(payload, start, stop), start, stop)
    summaries = []
    groups = defaultdict(list)
    for index, window in enumerate(timeline):
        directory = output / f"window-{index + 1}"
        directory.mkdir(parents=True, exist_ok=True)
        checks, inputs, signals = {}, {}, {}
        allocation = list(station_inputs(window))
        components = {"allocator": {"type": "dual_charger_allocation",
                                    "parameters": {"station_power": AC_LIMIT_KW, "startup_seconds": delay}}}
        inputs.update({f"allocator.{name}": [item[name] for item in allocation]
                       for name in allocation[0] if name != "station_limit"})
        for p in (1, 2):
            name = f"plug{p}"
            series = [values[p - 1] for _, values in window]
            inputs[f"{name}.connected"] = [int(session is not None) for session, _, _ in series]
            inputs[f"{name}.arrival"] = 0
            signals[f"{name}.station_limit"] = f"allocator.{name}_limit"
            inputs[f"{name}.request"] = inputs[f"allocator.{name}_request"]
            components[name] = {"type": "charger", "meter": "station",
                                "parameters": {"capacity": AC_LIMIT_KW * len(window) / 60 + 1,
                                               "power": AC_LIMIT_KW}}
            checks[name] = {"signal": f"{name}.power", "column": name, "unit": "kW",
                            "max_error": limit_kw, "statistic": "rmse"}
        checks["meter_power"] = checks["plug1"] | {"signal": "meter/station.power", "column": "station"}
        config = {"installation": {"meters": {"station": "operator"}, "signals": signals, "components": components},
                  "experiment": {"start": window[0][0].replace(tzinfo=ZONE).isoformat(),
                                 "seconds": 60, "steps": len(window), "inputs": inputs}}
        config_file = directory / "experiment.json"
        config_file.write_text(json.dumps(config, separators=(",", ":")), encoding="utf-8")
        readings = directory / "outcomes.csv"
        with readings.open("w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(["time", "plug1", "plug2", "station"])
            for when, values in window:
                p1, p2 = (power for _, _, power in values)
                writer.writerow([(when.replace(tzinfo=ZONE) + MINUTE).isoformat(), p1, p2, p1 + p2])
        manifest = {"case": "installation", "source": URL,
                    "conditions": "Shared 172.5 kW allocation, paired CCS measurements, local clock, study RMSE screen",
                    "window": [0, len(window)], "experiment": packed(config_file),
                    "observations": packed(readings), "comparisons": checks}
        (directory / "evidence.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        verdict = qualification(manifest, directory)
        if verdict["status"] == "execution_error":
            raise ValueError(verdict["run"]["errors"][0]["error"])
        for (_, values), row in zip(window, verdict["run"]["rows"], strict=True):
            connected = tuple(session is not None for session, _, _ in values)
            outcomes = dict(zip(("plug1", "plug2"), (power for _, _, power in values), strict=True))
            measured_station = sum(outcomes.values())
            site_error = row["signals"]["meter/station.power"] - measured_station
            if any(connected):
                groups["station_active"].append(site_error)
            if all(connected):
                groups["station_both_connected"].append(site_error)
            for plug, active in zip(("plug1", "plug2"), connected, strict=True):
                if active:
                    groups[plug + "_active"].append(row["signals"][plug + ".power"] - outcomes[plug])
        summaries.append({"start": config["experiment"]["start"], "intervals": len(window),
                          "experiment": verdict["run"]["experiment"], "comparisons": verdict["comparisons"]})
    used = sum(window["intervals"] for window in summaries)
    totals = {}
    for test in ("plug1", "plug2", "meter_power"):
        errors = [(window["intervals"], window["comparisons"][test]["rmse"]) for window in summaries]
        totals[test] = (sum(length * rmse**2 for length, rmse in errors) / used)**.5
    active = {name: {"minutes": len(errors), "rmse_kw": (sum(error**2 for error in errors) / len(errors))**.5}
              for name, errors in groups.items()}
    active_names = {"station_active", "station_both_connected", "plug1_active", "plug2_active"}
    if used / steps < .99 or active.keys() != active_names:
        status = "inconclusive"
    else:
        errors = list(totals.values()) + [item["rmse_kw"] for item in active.values()]
        status = "passed" if max(errors) <= limit_kw else "failed"
    return {"status": status, "source_sha256": HASH, "study_start": start.date().isoformat(),
            "study_stop": stop.date().isoformat(), "startup_seconds": delay, "minutes_expected": steps, "minutes_compared": used,
            "operating_periods": active, "rmse_limit_kw": limit_kw, "rmse_kw": totals, "windows": summaries}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("out/charging-site"))
    parser.add_argument("--limit-kw", type=float, default=10)
    parser.add_argument("--calibrated", action="store_true", help="fit April startup timing and evaluate June")
    parser.add_argument("--month", type=int, choices=(5, 6), help="evaluation month in 2023")
    args = parser.parse_args()
    report = study(args.output, args.limit_kw, calibrated=args.calibrated, month=args.month)
    print(json.dumps(report, indent=2, allow_nan=False))
    raise SystemExit(0 if report["status"] == "passed" else 1)
