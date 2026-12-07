"""Balanced feeder analytical checks and streaming time-series measurements."""

import argparse
import json
import platform
import sys
from math import cos, pi, sin, sqrt
from pathlib import Path
from time import perf_counter

from engine.network import compile_feeder
from engine.runtime import Simulation
from engine.workflow import validate


BASE = 10_000
ANNUAL = 35_040


def build(size, star=False):
    return {
        "base_kva": BASE,
        "tolerance": 1e-12,
        "branches": {
            f"b{i}": {"parent": "slack" if star or i < 3 else f"b{(i - 1) // 2}",
                      "resistance": .01 if star else .0001, "reactance": .02 if star else .00015}
            for i in range(1, size)
        },
        "meters": {f"m{i}": {"bus": f"b{i}", "reactive_ratio": .4} for i in range(1, size)},
    }


def analytical(size):
    spec = build(size, star=True)
    spec["branch_outputs"] = True
    powers = {meter: 500.0 if i % 2 else -200.0 for i, meter in enumerate(spec["meters"], 1)}
    feeder = compile_feeder(spec, spec["meters"])
    expected = {}
    slack = 0j
    for meter, p_kw in powers.items():
        name = spec["meters"][meter]["bus"]
        branch = spec["branches"][name]
        r, x = branch["resistance"], branch["reactance"]
        p = p_kw / BASE
        q = p * spec["meters"][meter]["reactive_ratio"]
        # For a terminal PQ load, |Vs|² = u + 2(RP + XQ) + |Z|² |S|² / u, u = |V|².
        a = 1 - 2 * (r * p + x * q)
        u = (a + sqrt(a**2 - 4 * (r*r + x*x) * (p*p + q*q))) / 2
        i2 = (p*p + q*q) / u
        expected.update({f"grid/{name}.voltage": sqrt(u), f"branch/{name}.current": sqrt(i2),
                         f"branch/{name}.loss": BASE * r * i2,
                         f"branch/{name}.reactive_loss": BASE * x * i2})
        slack += BASE * complex(p + r * i2, q + x * i2)
    expected.update({"grid/slack.power": slack.real, "grid/slack.reactive": slack.imag})
    diagnostics = {}
    actual = feeder.solve(powers, diagnostics=diagnostics)
    errors = {key: abs(value - actual[key]) for key, value in expected.items()}
    pu = max(error for key, error in errors.items() if key.endswith((".voltage", ".current")))
    power = max(error for key, error in errors.items() if not key.endswith((".voltage", ".current")))
    return {"buses": size, "max_per_unit_error": pu, "max_power_error_kw_or_kvar": power,
            "sweep": diagnostics, "passed": pu <= 1e-8 and power <= 1e-4}


def peak_rss_mib():
    try:
        from resource import getrusage, RUSAGE_SELF
    except ImportError:
        return None
    return getrusage(RUSAGE_SELF).ru_maxrss / (1024**2 if sys.platform == "darwin" else 1024)


def annual(size, intervals=ANNUAL):
    spec = build(size)
    # This profile represents the shared external forcing. One link per load
    # avoids duplicating the same input time series in every meter configuration.
    profile = [10 + 3 * sin(2 * pi * (i % 96) / 96) + 2 * cos(2 * pi * i / ANNUAL)
               for i in range(intervals)]
    meters = dict.fromkeys(spec["meters"], "operator")
    cfg = {
        "installation": {
            "meters": meters, "feeder": spec,
            "components": {"forcing": {"type": "gain", "parameters": {"gain": 1}}} |
                          {m: {"type": "load", "meter": m} for m in meters},
            "signals": {m + ".demand": "forcing.power" for m in meters},
        },
        "experiment": {"start": "2025-01-01T00:00:00Z", "steps": intervals, "seconds": 900,
                       "inputs": {"forcing.power": profile}},
    }
    started = perf_counter()
    _, experiment = validate(cfg, Path("."))
    sim = Simulation(experiment, retain_rows=False)
    compiled = perf_counter()
    energy = 0.0
    voltage_min = 1.0
    grid_names = [f"grid/{bus}.voltage" for bus in experiment.model.feeder.order]
    for _ in range(intervals):
        signals = sim.advance(lambda frame: {})["signals"]
        energy += signals["grid/slack.power"] * .25
        voltage_min = min(voltage_min, min(signals[name] for name in grid_names))
    seconds = perf_counter() - compiled
    return {
        "buses": size, "intervals": intervals, "bus_interval_evaluations": size * intervals,
        "compile_wall_seconds": compiled - started, "simulation_wall_seconds": seconds,
        "intervals_per_second": intervals / seconds, "process_peak_rss_mib": peak_rss_mib(),
        "minimum_voltage_pu": voltage_min, "slack_import_kwh": energy,
        "python": platform.python_version(), "system": platform.system(), "machine": platform.machine(),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--buses", type=int, choices=[3, 500, 1000], default=1000)
    parser.add_argument("--annual", action="store_true", help="run the complete 15-minute time series")
    parser.add_argument("--intervals", type=int, default=ANNUAL)
    args = parser.parse_args()
    if args.intervals < 1:
        parser.error("--intervals must be positive")
    result = annual(args.buses, args.intervals) if args.annual else analytical(args.buses)
    print(json.dumps(result, indent=2, allow_nan=False))
    raise SystemExit(0 if result.get("passed", True) else 1)
