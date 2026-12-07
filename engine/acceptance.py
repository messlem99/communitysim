"""Measure controller defect detection against a matched aggregate-KPI workflow."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from math import fsum, isclose
from pathlib import Path
from threading import Thread
from time import perf_counter

from .workflow import digest, run

VERSION = "1"
DEFECTS = {
    "misrouted_dispatch": "route dispatch to the wrong participant",
    "closed_gateway": "send an extra command on a known offline gateway",
    "missed_departure": "charge the battery in place of the departing EV",
}


def installation():
    return {
        "meters": {"west": "participantWest", "east": "participantEast", "pv": "producer"},
        "components": {
            "west_load": {"type": "load", "meter": "west"},
            "east_load": {"type": "load", "meter": "east"},
            "pv": {"type": "solar", "meter": "pv"},
            **{name + "_battery": {"type": "protected_battery", "meter": name,
                                   "parameters": {"capacity": 10, "initial": 5, "minimum_energy": 3,
                                                  "charge": 4, "discharge": 4, "apparent_power": 4}}
               for name in ("west", "east")},
            "ev": {"type": "charger", "meter": "east", "parameters": {"capacity": 15, "power": 2}},
        },
        "feeder": {"base_kva": 10,
                   "branches": {"west": {"parent": "slack", "resistance": .1, "reactance": 0},
                                "east": {"parent": "slack", "resistance": .01, "reactance": 0}},
                   "meters": {"west": {"bus": "west"}, "east": {"bus": "east"}, "pv": {"bus": "slack"}}},
        "gateways": {"west": {"ordering": "latest"}, "east": {"ordering": "latest"}},
        "expose": {
            "west": {"source": "west_battery.request", "access": "write", "gateway": "west"},
            "east": {"source": "east_battery.request", "access": "write", "gateway": "east"},
            "ev": {"source": "ev.request", "access": "write", "gateway": "east"},
            "departure": {"source": "ev.departure", "access": "read", "gateway": "east"},
            "voltage": {"source": "grid/west.voltage", "access": "read", "gateway": "west"},
        },
        "signals": {"west_battery.protection_voltage": "grid/west.voltage",
                    "east_battery.protection_voltage": "grid/east.voltage"},
    }


def experiment():
    return {
        "installation": installation(),
        "experiment": {
            "start": "2025-01-01T00:00:00Z", "steps": 4, "seconds": 900,
            "inputs": {
                "west_load.demand": [3, 5, 3, 3], "east_load.demand": 3,
                "pv.generation": 2, "ev.connected": [1, 0, 0, 0], "ev.arrival": 1,
                "west_battery.interlock": [1, 1, 1, 0],
            },
            "gateways": {"east": {"online": [1, 1, 0, 1]}},
            "settlement": {"eligible": ["west", "east", "pv"], "interval_steps": 1,
                           "sharing": .05, "import": .1, "export": .02,
                           "tariffs": {"west": {"import": .4}}},
        },
    }


def decisions(frame, variant):
    index = frame["index"]
    if index == 0:
        return {"east": 2} if variant == "missed_departure" else {"ev": 2}
    if index == 1:
        return {"east" if variant == "misrouted_dispatch" else "west": -2}
    if index == 2 and variant == "closed_gateway":
        return {"east": -2}
    return {}


@contextmanager
def reference_ems():
    sessions = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            kind, identifier = message["event"], message["run"]
            if message["protocol"] != "1":
                self.send_error(400)
                return
            if kind == "start":
                if identifier in sessions or set(message["gateways"]) != {"default", "west", "east"}:
                    self.send_error(400)
                    return
                sessions[identifier] = -1
                reply = {"ready": True}
            elif kind == "step" and identifier in sessions and message["index"] > sessions[identifier]:
                sessions[identifier] = message["index"]
                reply = {"commands": decisions(message, self.path.removeprefix("/"))}
            elif kind == "end" and identifier in sessions:
                sessions.pop(identifier)
                reply = {"closed": True}
            else:
                self.send_error(400)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(reply).encode())

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .025})
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


def observations(report):
    """Use only outputs at the independently defined time and metering boundaries."""
    rows = report["rows"]
    lines = [{name: row["signals"][f"meter/{name}.power"] for name in ("west", "east", "pv")} for row in rows]
    totals = [fsum(line.values()) for line in lines]
    aggregate = {"net_energy_kwh": fsum(totals) / 4, "peak_net_kw": max(totals)}
    detailed = {
        "minimum_west_voltage": min(row["signals"]["grid/west.voltage"] for row in rows),
        "departure_energy_kwh": rows[1]["signals"]["ev.departure_energy"],
        "offline_issues": sum(event["status"] == "offline_at_issue" for row in rows for event in row["command_events"]),
        "operating_cost": report["settlement"]["net_cost"],
    }
    return aggregate, detailed


def evaluate(report):
    if report["status"] != "completed":
        return {"status": "execution_error", "errors": report["errors"]}
    aggregate, detailed = observations(report)
    # 3 kW west load, 3 kW east load, 2 kW export, 2 kW charge in interval 0.
    # Net meter loads by interval: 6, 4, 4, 4 kW. Costs are (3*.4 + 3.5*.1
    # - 2*.02 - 2*.05). Departure requires 1 + .25*2 kWh.
    expected = {"net_energy_kwh": 4.5, "peak_net_kw": 6, "departure_energy_kwh": 1.5,
                "offline_issues": 0, "operating_cost": 1.41}
    tests = {key: isclose((aggregate | detailed)[key], value, rel_tol=0, abs_tol=1e-10)
             for key, value in expected.items()}
    tests["minimum_west_voltage"] = detailed["minimum_west_voltage"] >= .95
    return {"status": "passed" if all(tests.values()) else "failed",
            "aggregate": aggregate, "detailed": detailed, "checks": tests}


def acceptance(url=None, version=VERSION):
    config = experiment()

    def execute(endpoint, output_version):
        return run(config | {"controller": {"type": "http", "protocol": "1", "version": output_version,
                                            "url": endpoint}}, Path("."))

    if url is not None:
        report = execute(url, version)
        return evaluate(report) | {"experiment": report["experiment"], "controller_version": version}
    with reference_ems() as endpoint:
        start = perf_counter()
        reports = {name: execute(endpoint + "/" + ("reference" if name == "repeat" else name), VERSION)
                   for name in ("reference", "repeat", *DEFECTS)}
        elapsed = perf_counter() - start
    checks = {name: evaluate(report) for name, report in reports.items()}
    reference, repeat = reports["reference"], reports["repeat"]
    fields = ("experiment", "status", "rows", "settlement", "terminal_state")
    fingerprints = {name: digest({key: report[key] for key in fields if key in report})
                    for name, report in reports.items()}
    repeat_equal = fingerprints["reference"] == fingerprints["repeat"]
    aggregate_keys = checks["reference"].get("aggregate", {})
    defects = {}
    for name in DEFECTS:
        checks_pass = checks[name].get("checks", {})
        defects[name] = {
            "defect": DEFECTS[name],
            "aggregate_detected": any(not checks_pass.get(key, True) for key in aggregate_keys),
            "detailed_detected": bool(checks_pass) and not all(checks_pass.values()),
            "failed_checks": [key for key, passed in checks_pass.items() if not passed],
        }
    valid = (checks["reference"]["status"] == checks["repeat"]["status"] == "passed" and repeat_equal
             and all(item["detailed_detected"] for item in defects.values()))
    return {
        "status": "passed" if valid else "failed", "version": VERSION, "experiment": reference["experiment"],
        "reproducible": repeat_equal, "outcome_sha256": fingerprints,
        "detections": {name: sum(item[key] for item in defects.values()) for name, key in
                       (("aggregate", "aggregate_detected"), ("detailed", "detailed_detected"))},
        "defects": defects, "runs": checks, "http_run_seconds": elapsed,
    }
