"""Rule-based, predictive, learned and externally hosted control on matched scenarios."""

import argparse
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import version
import json
from itertools import product
from math import fsum
from pathlib import Path
from random import Random
from threading import Thread

from engine.runtime import Simulation
from engine.workflow import digest, run, validate

from .emhass_study import optimizer_adapter
from .supervisory_fixture import HOURS, OPERATING_POINTS, STEPS, TOPOLOGIES, commands, fixture


ACTIONS = (0, -2, 2)
EVALUATION_PRICES = [.16, .43, .22, .45, .35, .11, .33, .28, .10, .42, .30, .32]
SEEDS = (11, 31, 53)


def comparison(topology, operating_point, *, training=None):
    base = fixture(topology, operating_point)
    install, exp = base["installation"], base["experiment"]
    scale, *_ = OPERATING_POINTS[operating_point]
    plan = commands("reference", operating_point)
    for endpoint, name in (("east_battery.request", "east"), ("ev.request", "ev"), ("east_battery.reactive_request", "east_var")):
        exp["inputs"][endpoint] = [value if value is not None else 0 for value in plan[name]]
    install["expose"] = {
        "dispatch": {"source": "west_battery.request", "access": "write", "gateway": "west"},
        "energy": {"source": "west_battery.energy", "access": "read", "gateway": "west"},
        "grid": {"source": "meter/west.power", "access": "read", "gateway": "west"},
    }
    exp.pop("channels")
    if training is None:
        prices = EVALUATION_PRICES
    else:
        rng = Random(training)
        prices = [rng.uniform(.08, .5) for _ in range(STEPS)]
        exp["inputs"]["west_load.demand"] = [rng.uniform(2.4, 5.2) * scale for _ in range(STEPS)]
    start = datetime.fromisoformat(exp["start"])
    install["forecasts"] = {"demand": {"unit": "kW", "horizon": STEPS},
                            "price": {"unit": "currency/kWh", "horizon": STEPS}}
    exp["forecasts"] = {name: [
        {"issued": start.isoformat(), "target": (start + i * timedelta(minutes=15)).isoformat(), "value": value}
        for i, value in enumerate(values)] for name, values in
        {"demand": exp["inputs"]["west_load.demand"], "price": prices}.items()}
    exp["settlement"]["import"] = prices
    return base


def features(frame, scale):
    energy = frame["measurements"]["energy"]["value"]
    if energy is None:
        return None
    load, price = (frame["forecasts"][name][0]["value"] for name in ("demand", "price"))
    return (min(9, max(0, int(energy / scale))), int(load / scale >= 4), int(price >= .26))


def train(seed, episodes=360):
    """Seeded tabular Q-learning from separate synthetic feeder and tariff episodes."""
    rng = Random(seed)
    q = defaultdict(lambda: [0.0] * len(ACTIONS))
    scale = OPERATING_POINTS["shoulder"][0]
    for episode in range(episodes):
        spec = comparison("radial_star", "shoulder", training=rng.randrange(1 << 30))
        _, experiment = validate(spec, Path("."))
        simulation = Simulation(experiment, retain_rows=False)
        epsilon = max(.08, .8 * (1 - episode / episodes))
        for index in range(STEPS):
            state = features(simulation.frame(), scale)
            action = 0 if state is None else (
                rng.randrange(len(ACTIONS)) if rng.random() < epsilon else max(range(len(ACTIONS)), key=q[state].__getitem__))
            row = simulation.step({"dispatch": ACTIONS[action] * scale})
            signals = row["signals"]
            price = spec["experiment"]["settlement"]["import"][index]
            power = signals["meter/west.power"]
            reward = -HOURS * (max(power, 0) * price + min(power, 0) * .06)
            reward -= 12 * max(0, .95 - signals["grid/west.voltage"])
            if index + 1 == STEPS:
                reward -= .8 * abs(signals["west_battery.energy"] / scale - 5)
                future = 0
            else:
                future = max(q[features(simulation.frame(), scale)])
            if state is not None:
                q[state][action] += .2 * (reward + .96 * future - q[state][action])
    return {"|".join(map(str, key)): value for key, value in sorted(q.items())}


def learned_adapter(manifest, config, steps, run_id):
    if run_id is None:
        return None

    def control(frame):
        state = features(frame, config["scale"])
        if state is None:
            return {}
        values = config["q"].get("|".join(map(str, state)), [0.0] * len(ACTIONS))
        action = max(range(len(ACTIONS)), key=values.__getitem__)
        return {"dispatch": ACTIONS[action] * config["scale"]}

    return control


@contextmanager
def emhass_server(output, scale):
    """Expose the actual EMHASS optimizer through the documented EMS HTTP lifecycle."""
    timings = []
    bind = optimizer_adapter(output, timings)
    sessions = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            try:
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                event, session = payload["event"], payload["run"]
                if payload["protocol"] != "1":
                    raise ValueError("Unexpected protocol.")
                if event == "start" and session not in sessions:
                    sessions[session] = bind(payload, {"capacity": 10 * scale, "power": 2 * scale,
                                                       "minimum": .3, "efficiency": 1, "export_price": .06},
                                             payload["steps"], session)
                    reply = {"ready": True}
                elif event == "step":
                    reply = {"commands": sessions[session](payload)}
                elif event == "end":
                    sessions.pop(session)
                    reply = {"closed": True}
                else:
                    raise ValueError("Unexpected lifecycle event.")
                body = json.dumps(reply, allow_nan=False).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
            except (ValueError, KeyError, TypeError, ImportError) as exc:
                self.send_error(422, str(exc))

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .025})
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/controller", timings
        finally:
            server.shutdown()
            thread.join()


def results(report):
    if report["status"] != "completed":
        raise ValueError(report["errors"])
    rows = report["rows"]
    slack = [row["signals"]["grid/slack.power"] for row in rows]
    return {
        "net_energy_kwh": fsum(slack) * HOURS, "peak_kw": max(slack),
        "operating_cost": report["settlement"]["net_cost"],
        "voltage_min_pu": min(row["signals"]["grid/west.voltage"] for row in rows),
        "voltage_intervals_below_095": sum(row["signals"]["grid/west.voltage"] < .95 for row in rows),
        "east_current_max_pu": max(row["signals"]["branch/east.current"] for row in rows),
        "departure_kwh": rows[1]["signals"]["ev.departure_energy"],
        "terminal_west_kwh": report["terminal_state"]["west_battery.energy"],
        "west_voltage_pu": [row["signals"]["grid/west.voltage"] for row in rows],
        "east_current_pu": [row["signals"]["branch/east.current"] for row in rows],
        "requests_kw": [row["requests"].get("dispatch") for row in rows],
        "applied_kw": [row["signals"]["west_battery.power"] for row in rows],
    }


def study(output, *, external=True):
    output.mkdir(parents=True, exist_ok=True)
    external_version = version("emhass") if external else None
    if external and external_version != "0.20.0":
        raise ValueError(f"Install emhass==0.20.0 to reproduce the external-controller runs (found {external_version}).")
    policies = {seed: train(seed) for seed in SEEDS}
    (output / "q-policies.json").write_text(json.dumps(policies, indent=2) + "\n")
    groups = {}
    for topology, point in product(TOPOLOGIES, OPERATING_POINTS):
        scale, *_ = OPERATING_POINTS[point]
        experiment = comparison(topology, point)
        drivers = {
            "rules": {"type": "rules", "version": "1", "fallback": {"dispatch": 0}, "rules": [
                {"conditions": [{"input": "grid", "operator": "gt", "threshold": 3.7 * scale},
                                {"input": "energy", "operator": "gt", "threshold": 4 * scale}],
                 "commands": {"dispatch": -2 * scale}},
                {"conditions": [{"input": "grid", "operator": "lt", "threshold": 3.5 * scale},
                                {"input": "energy", "operator": "lt", "threshold": 4.99 * scale}],
                 "commands": {"dispatch": 2 * scale}},
            ]},
            "mpc": {"type": "mpc", "version": "1", "energy": "energy", "dispatch": "dispatch",
                    "load": "demand", "price": "price", "parameters": {"capacity": 10 * scale, "power": 2 * scale,
                                                                    "target": 5 * scale, "resolution": 40, "export_price": .06}},
            **{f"rl_{seed}": {"type": "q_learning", "version": "1", "q": q, "scale": scale}
               for seed, q in policies.items()},
        }
        def execute(driver):
            return run(experiment | {"controller": driver}, output, adapters={"q_learning": learned_adapter})
        reports = {name: execute(driver) for name, driver in drivers.items()}
        timings = []
        if external:
            with emhass_server(output, scale) as (endpoint, timings):
                reports["emhass"] = execute({"type": "http", "url": endpoint, "protocol": "1", "version": "0.20.0"})
        hashes = {item["experiment"] for item in reports.values()}
        if len(hashes) != 1:
            raise ValueError("Controller inputs changed within the comparison.")
        groups[f"{topology}/{point}"] = {"experiment": hashes.pop(),
            "controllers": {name: results(report) for name, report in reports.items()},
            "emhass_solver_calls": len(timings)}
    return {"external_ems_version": external_version, "training_seeds": SEEDS, "episodes_per_seed": 360, "policy_sha256": digest(policies), "groups": groups}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("out/controller-methods"))
    parser.add_argument("--local-only", action="store_true", help="run the three local controller methods")
    args = parser.parse_args()
    print(json.dumps(study(args.output, external=not args.local_only), indent=2, allow_nan=False))
