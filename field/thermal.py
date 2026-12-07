"""Fit and independently replay a zone under measured Ecodan hydronic forcing."""

import argparse
import json
from collections import defaultdict
from datetime import datetime, timezone
from math import exp, fsum
from pathlib import Path

from engine.workflow import run

from .cases import source


URL = "https://raw.githubusercontent.com/i-HEATPUMP/ecodan-data-explorer-demo/2fcc1f62cf2e4f241f5c256e566a77df74abb189/index.html"
SHA = "dece4d11f5592cc2a7edf56915a1d81804626e7666a743e89eb709845cad9189"
SECONDS = 900
FIT = 192
HOLDOUT = 96


def observations(cache):
    payload = source(cache, "ecodan.html", {"ecodan.html": (URL, SHA)}).decode()
    array = payload.partition("const RAW=")[2]
    data, _ = json.JSONDecoder().raw_decode(array)
    bins = defaultdict(list)
    for row in data:
        if any(type(row[key]) not in (int, float) for key in (0, 1, 2, 3, 6, 7, 9)):
            continue
        seconds = row[0] / 1000
        gain = 4.186 * row[9] * (row[6] - row[7]) / 60 if row[1] == 2 and row[9] > 0 else 0
        bins[int(seconds) // SECONDS].append((seconds, row[2], row[3], gain))
    bins = {key: items for key, items in bins.items() if len(items) >= 13}
    for first in sorted(bins):
        if not all(first + j in bins for j in range(FIT + HOLDOUT + 1)):
            continue
        series = []
        for j in range(FIT + HOLDOUT + 1):
            items = bins[first + j]
            _, outside, room, gain = zip(*items, strict=True)
            series.append((fsum(outside) / len(items), room[0], fsum(gain) / len(items)))
        return datetime.fromtimestamp(first * SECONDS, tz=timezone.utc), series
    raise ValueError("No complete Ecodan calibration and holdout windows were found.")


def assess(cache):
    from scipy.optimize import least_squares

    start, values = observations(cache)
    initial = values[0][1]

    def error(theta):
        conductance, capacitance, background = theta
        temperature = initial
        residuals = []
        a = exp(-conductance * .25 / capacitance)
        for k, (outside, _, heat) in enumerate(values[:FIT]):
            equilibrium = outside + (heat + background) / conductance
            temperature = equilibrium + (temperature - equilibrium) * a
            residuals.append(temperature - values[k + 1][1])
        return residuals

    fitted = least_squares(error, [.2, 8, .2], bounds=([.005, .1, -3], [3, 200, 8]))
    if not fitted.success:
        raise ValueError("Ecodan calibration failed to converge.")
    conductance, capacitance, background = map(float, fitted.x)
    heldout = values[FIT:]
    spec = {
        "installation": {
            "meters": {"thermal": "owner"},
            "components": {"zone": {"type": "heatpump", "meter": "thermal", "parameters": {
                "power": 0, "cop": 1, "conductance": conductance, "thermal_capacity": capacitance,
                "initial": heldout[0][1], "setpoint": 20}}},
        },
        "experiment": {
            "start": datetime.fromtimestamp(start.timestamp() + FIT * SECONDS, tz=timezone.utc).isoformat(),
            "steps": HOLDOUT, "seconds": SECONDS,
            "inputs": {"zone.outside": [r[0] for r in heldout[:-1]], "zone.request": 0,
                       "zone.gain": [r[2] + background for r in heldout[:-1]]},
            "tests": {"temperature_rmse": {"metric": "trace", "statistic": "rmse",
                        "signal": "zone.temperature", "expected": [r[1] for r in heldout[1:]], "max": 1}},
        },
    }
    report = run(spec, cache)
    if report["status"] != "completed":
        raise ValueError(report["errors"][0]["error"])
    return {
        "source": {"url": URL, "sha256": SHA}, "calibration_start": start.isoformat(),
        "heldout_start": spec["experiment"]["start"], "calibration_intervals": FIT, "heldout_intervals": HOLDOUT,
        "conductance_kw_per_k": conductance, "capacitance_kwh_per_k": capacitance,
        "background_gain_kw": background, "tests": report["tests"],
        "intervals_with_heat_input": {
            "calibration": sum(abs(row[2]) > .01 for row in values[:FIT]),
            "holdout": sum(abs(row[2]) > .01 for row in heldout[:-1]),
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path("out/thermal-study/sources"))
    args = parser.parse_args()
    print(json.dumps(assess(args.cache), indent=2, allow_nan=False))
