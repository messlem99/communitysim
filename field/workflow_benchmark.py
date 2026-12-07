"""Archived full-year feeder, supervisory controller and settlement workload."""

import argparse
import json
from math import cos, pi, sin
from pathlib import Path
from time import perf_counter

from engine.workflow import run

from .scale import ANNUAL, build, peak_rss_mib


def experiment(size, steps):
    feeder = build(size)
    meters = {name: "owner" + str(i % 12) for i, name in enumerate(feeder["meters"])}
    components, profiles, links = {}, {}, {}
    for i in range(12):
        name = f"profile{i}"
        components[name] = {"type": "gain", "parameters": {"gain": 1}}
        profiles[name + ".power"] = [
            8 + i / 3 + 2.8 * sin(2 * pi * (k % 96 - 16 + i) / 96)
            + 1.6 * cos(2 * pi * k / ANNUAL) for k in range(steps)
        ]
    for i, meter in enumerate(meters):
        components["load_" + meter] = {"type": "load", "meter": meter}
        links[f"load_{meter}.demand"] = f"profile{i % 12}.power"
    gateways, exposed, actions = {}, {}, {}
    for i, meter in enumerate(list(meters)[::max(1, size // 6)][:6]):
        zone, battery = f"zone{i}", f"battery{i}"
        gateways[zone] = {"expiry": 2, "delay": i % 2, "ordering": "latest"}
        components[battery] = {
            "type": "battery_inverter", "meter": meter,
            "parameters": {"capacity": 40, "initial": 20, "charge": 10, "discharge": 10,
                           "apparent_power": 11, "charge_efficiency": .94, "discharge_efficiency": .94},
        }
        exposed["dispatch" + str(i)] = {"source": battery + ".request", "access": "write", "gateway": zone}
        exposed["reactive" + str(i)] = {"source": battery + ".reactive_request", "access": "write", "gateway": zone}
        actions["dispatch" + str(i)] = -8
        actions["reactive" + str(i)] = -3
    exposed["grid"] = {"source": "grid/slack.power", "access": "read"}
    return {
        "installation": {"meters": meters, "components": components, "feeder": feeder,
                         "gateways": gateways, "expose": exposed, "signals": links},
        "experiment": {
            "start": "2025-01-01T00:00:00Z", "seconds": 900, "steps": steps, "inputs": profiles,
            "gateways": {name: {"online": [int((k + i) % 4321 != 0) for k in range(steps)]}
                         for i, name in enumerate(gateways)},
            "settlement": {"eligible": list(meters), "interval_steps": 4,
                           "import": [.18 if i % 24 < 17 else .32 for i in range(steps // 4)],
                           "export": .06, "sharing": .05,
                           "terminal": {name + ".energy": .18 for name in components if name.startswith("battery")}},
            "tests": {
                "minimum_voltage": {"signal": "grid/b1.voltage", "metric": "min", "min": .97},
                "slack_peak": {"signal": "grid/slack.power", "metric": "max", "max": 17 * size},
                "cash_flow": {"signal": "net_cost", "metric": "settlement", "min": 0},
            },
        },
        "controller": {"type": "rules", "version": "1.0", "max_age": 900,
                       "fallback": {name: 4 if name.startswith("dispatch") else 0 for name in actions},
                       "rules": [{"input": "grid", "operator": "gt", "threshold": 10.5 * size,
                                  "commands": actions}]},
    }


def mixed_experiment(size, steps):
    """Add recurring EV arrivals, thermal loads and PV to the feeder workload."""
    config = experiment(size, steps)
    model, settings = config["installation"], config["experiment"]
    meters = list(model["meters"])
    profile = [max(0, 7 * sin(pi * ((k % 96) - 24) / 48)) if 24 <= k % 96 <= 72 else 0
               for k in range(steps)]
    outside = [7 + 4 * sin(2 * pi * (k % 96 - 24) / 96) + 10 * sin(2 * pi * k / ANNUAL)
               for k in range(steps)]
    connected = [int(k % 96 < 28 or k % 96 >= 68) for k in range(steps)]
    model["components"]["sun"] = {"type": "gain"}
    settings["inputs"]["sun.power"] = profile
    for i, meter in enumerate(meters[::max(1, size // 12)]):
        name = f"site{i}"
        model["components"].update({
            name + "_pv": {"type": "solar", "meter": meter},
            name + "_ev": {"type": "charger", "meter": meter, "parameters": {"capacity": 40, "power": 3.6}},
            name + "_heat": {"type": "heatpump", "meter": meter, "parameters": {
                "power": 2, "cop": 3, "conductance": .2, "thermal_capacity": 6, "initial": 21, "setpoint": 21,
            }},
        })
        model["signals"][name + "_pv.generation"] = "sun.power"
        settings["inputs"].update({name + "_ev.arrival": 10, name + "_ev.request": 2.4,
                                   name + "_ev.connected": connected, name + "_heat.outside": outside})
    settings["tests"].update({
        "first_departure": {"signal": "site0_ev.departure_energy", "trigger": "site0_ev.departure",
                            "metric": "min", "min": 20, "required": True},
        "first_room": {"signal": "site0_heat.temperature", "metric": "min", "min": 19},
    })
    return config


def benchmark(size, steps, archive, *, mixed=False):
    started = perf_counter()
    config = (mixed_experiment if mixed else experiment)(size, steps)
    report = run(config, Path("."), archive=archive)
    elapsed = perf_counter() - started
    return {
        "buses": size, "mix": "mixed" if mixed else "battery_and_load",
        "equipment": len(config["installation"]["components"]), "intervals": report["interval_count"], "status": report["status"],
        "tests": report["tests"], "errors": report.get("errors", []),
        "wall_seconds": elapsed, "peak_rss_mib": peak_rss_mib(),
        "archive": report["archive"],
        "archive_bytes": sum(file.stat().st_size for file in (archive / report["archive"]).iterdir()),
        "net_cost": report["settlement"]["net_cost"] if report["settlement"] else None,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--buses", type=int, default=500)
    parser.add_argument("--intervals", type=int, default=ANNUAL)
    parser.add_argument("--archive", type=Path, default=Path("out/workflow-benchmark"))
    parser.add_argument("--mixed", action="store_true")
    args = parser.parse_args()
    if args.buses < 3 or args.intervals < 4 or args.intervals % 4:
        parser.error("Use at least three buses and a positive multiple of four intervals.")
    report = benchmark(args.buses, args.intervals, args.archive, mixed=args.mixed)
    print(json.dumps(report, indent=2, allow_nan=False))
    raise SystemExit(0 if report["status"] == "completed" and
                     all(test["status"] == "passed" for test in report["tests"].values()) else 1)
