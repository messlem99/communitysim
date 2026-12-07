"""Calibrate and independently check a cell against measured pulse responses."""

from itertools import groupby
from math import expm1, fsum

from .cases import table


def pulses(cache):
    baseline, results = None, []
    for (step, mode), trace in groupby(table(cache, "leaf.csv"), lambda r: (r["Step"], r["Mode"])):
        rows = list(trace)
        if mode == "REST":
            baseline = float(rows[-1]["Voltage(V)"])
        if step != "6" or mode != "DCHG":
            continue
        sampled = [
            (float(row["StepTime(s)"]), float(row["Current(A)"]), float(row["Voltage(V)"]))
            for row in rows if float(row["StepTime(s)"]).is_integer()
        ]
        if baseline is None or [t for t, _, _ in sampled] != list(range(1, 31)):
            raise ValueError("unexpected Nissan Leaf pulse or rest schedule")
        results.append((baseline, sampled, float(rows[0]["Time(s)"]) - float(rows[0]["StepTime(s)"])))
    if len(results) != 10:
        raise ValueError("expected ten 25 °C discharge pulses")
    return results


def features(pulse, tau):
    baseline, rows, _ = pulse
    change = -expm1(-1 / tau)
    state = 0
    for _, current, measured in rows:
        state += change * (current - state)
        yield current, state, measured - baseline


def fit(calibration):
    candidates = []
    for tau in range(1, 61):
        vectors = [row for pulse in calibration for row in features(pulse, tau)]
        xx = fsum(x*x for x, _, _ in vectors)
        zz = fsum(z*z for _, z, _ in vectors)
        xz = fsum(x*z for x, z, _ in vectors)
        xy = fsum(x*y for x, _, y in vectors)
        zy = fsum(z*y for _, z, y in vectors)
        det = xx*zz - xz*xz
        resistance = (zz*xy - xz*zy) / det
        polarization = (xx*zy - xz*xy) / det
        if resistance >= 0 and polarization >= 0:
            sse = fsum((x*resistance + z*polarization - y)**2 for x, z, y in vectors)
            candidates.append((sse, tau, resistance, polarization))
    _, tau, resistance, polarization = min(candidates)
    return {"tau": tau, "resistance": resistance, "polarization": polarization}


def leaf(cache):
    runs = pulses(cache)
    coefficients = fit(runs[::2])
    heldout = runs[1::2]
    measured, current, baseline, resets = [], [], [], []
    tests = {}
    for pulse, (open_voltage, rows, _) in enumerate(heldout):
        start = len(measured)
        baseline.extend([open_voltage] * len(rows))
        resets.extend([1] + [0] * (len(rows) - 1))
        current.extend(amps for _, amps, _ in rows)
        measured.extend(volts for _, _, volts in rows)
        tests[f"pulse_{2*pulse+2}"] = {
            "metric": "trace", "statistic": "rmse", "signal": "cell.voltage",
            "expected": measured, "window": [start, len(measured)], "max": .02,
        }
    config = {
        "installation": {"components": {"cell": {"type": "cell", "parameters": coefficients}}},
        "experiment": {
            "start": "2001-01-01T00:00:00Z", "steps": len(measured), "seconds": 1,
            "inputs": {"cell.current": current, "cell.open_voltage": baseline, "cell.reset": resets},
            "tests": tests,
        },
    }
    tests["heldout_voltage"] = {
        "metric": "trace", "statistic": "rmse", "signal": "cell.voltage",
        "expected": measured, "max": .02,
    }
    return config, {
        "ambient_c": 25, "parameters": coefficients,
        "calibration_pulses": [1, 3, 5, 7, 9], "validation_pulses": [2, 4, 6, 8, 10],
        "validation_samples": len(measured),
        "validation_pulse_starts_in_source_seconds": [start for _, _, start in heldout],
    }
