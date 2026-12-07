"""Compare published EPFL setpoints with AC power reconstructed from waveforms."""

import csv
from io import BytesIO

from .cases import source


UPSTREAM = "https://github.com/DESL-EPFL/Point-on-wave-Data-of-EPFL-campus-Distribution-Network/tree/048fe92d4a58fd728d7b41c8a084f52a7b09b96e"
RAW = UPSTREAM.replace("github.com", "raw.githubusercontent.com").replace("/tree/", "/") + "/"
CAPTURES = {
    "idle": (0, 0, "244aded8968ef840e39b058197a3121843481bf99968eac333545bd51fc8dc49"),
    "0_to_p200": (0, 200, "781f97a53a37ddefc64abd0e7b7625ca8bd88d4aab3f02c4d5a4e0de9ba42924"),
    "0_to_m200": (0, -200, "3e3306d0e4c35895a317b89076f8fe23f5a8a5217620386898177cf024c440b7"),
    "0_to_p500": (0, 500, "3365b9dc0b671c7d3260a2830ca4de1a0fd5901dc283f96278f285c8a7779d2e"),
    "0_to_m500": (0, -500, "2dc779aba916ba2bd66301ec7abdfdfd5ee189bbdb61f1bfe7c9909698a36764"),
    "m500_to_p500": (-500, 500, "462ffebbeeb2405517db6cfed2c2ac371322e44f7b6d2acfcc7e0b7629fde44d"),
}
SOURCES = {f"BESS_{name}.mat": (RAW + f"BESS_{name}.mat", digest)
           for name, (_, _, digest) in CAPTURES.items()}
SAMPLE_HZ = 50_000
CYCLE_HZ = 50
DURATION_SECONDS = 2
LIMIT_KW = 25.0
WINDOWS = {"early": slice(5, 15), "late": slice(90, 100)}


def cycle_power(raw, capture):
    try:
        import numpy as np
        from scipy.io import loadmat
    except ImportError as exc:
        raise ValueError("the EPFL case requires the validation extra (pip install '.[validation]')") from exc

    record = loadmat(BytesIO(raw), variable_names=[capture], simplify_cells=True)[capture]
    count = SAMPLE_HZ * DURATION_SECONDS

    def phase(name):
        values = np.asarray(record[name], dtype=float)
        if values.shape != (count,) or not np.isfinite(values).all():
            raise ValueError(f"{capture}: expected {count} finite samples in {name}")
        return values

    # Transducers use the published gains. Change export-positive watts to import-positive kW.
    power = sum(phase(f"V{i}") * phase(f"ic{i}") for i in range(1, 4))
    return (-power * (3500 * 3.1 / 1000)).reshape(-1, SAMPLE_HZ // CYCLE_HZ).mean(axis=1)


def epfl(cache):
    windows, traces = {}, {}
    for name, (initial, final, _) in CAPTURES.items():
        capture = f"BESS_{name}"
        filename = capture + ".mat"
        cycles = cycle_power(source(cache, filename, SOURCES), capture)
        traces[name] = cycles
        for (window, indices), setpoint in zip(WINDOWS.items(), (initial, final), strict=True):
            view = cycles[indices]
            key = f"{name}_{window}"
            windows[key] = {
                "capture": name, "phase": window,
                "time_range_s": [indices.start / CYCLE_HZ, indices.stop / CYCLE_HZ],
                "setpoint_kw": -setpoint, "measured_mean_kw": float(view.mean()),
                "cycle_min_kw": float(view.min()), "cycle_max_kw": float(view.max()),
            }
    requests = [item["setpoint_kw"] for item in windows.values()]
    # Trace references are stored outside the inputs that determine battery behavior.
    expected = [item["measured_mean_kw"] for item in windows.values()]
    tests = {
        key: {"metric": "trace", "statistic": "absolute_max", "signal": "battery.power",
              "window": [index, index + 1], "expected": expected, "max": LIMIT_KW}
        for index, key in enumerate(windows)
    }
    benchmark = {
        "installation": {
            "meters": {"connection": "storage"},
            "components": {"battery": {
                "type": "battery", "meter": "connection",
                "parameters": {"capacity": 560, "initial": 280, "charge": 500, "discharge": 500},
            }},
            "expose": {"dispatch": {"access": "write", "source": "battery.request"}},
        },
        "experiment": {"start": "2001-01-01T00:00:00Z", "steps": len(requests), "seconds": 1,
                       "tests": tests},
        "controller": {"type": "schedule", "commands": {"dispatch": requests}},
    }
    cache.parent.mkdir(parents=True, exist_ok=True)
    with (cache.parent / "epfl-cycle-power.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(["capture", "start_s", "stop_s", "measured_kw"])
        for name, cycles in traces.items():
            for n, value in enumerate(cycles):
                writer.writerow([name, n / CYCLE_HZ, (n + 1) / CYCLE_HZ, float(value)])
    return benchmark, {
        "window_count": len(windows), "absolute_limit_kw": LIMIT_KW, "windows": windows,
        "waveform_sample_hz": SAMPLE_HZ, "averaging_cycle_hz": CYCLE_HZ,
        "cycle_power_csv": str(cache.parent / "epfl-cycle-power.csv"),
    }
