"""Repeatable fault detection against a reference supervisory controller."""

from dataclasses import dataclass
from datetime import datetime
from math import fsum, isclose
from pathlib import Path

from .workflow import compare, run


@dataclass(frozen=True)
class Case:
    config: dict
    intent: str
    expected: float


def fleet(size, steps=4):
    return {
        "installation": {
            "meters": {f"m{i}": f"owner{i}" for i in range(size)},
            "components": {
                f"b{i}": {"type": "battery", "meter": f"m{i}", "parameters": {
                    "capacity": 10, "initial": 5, "charge": 4, "discharge": 4,
                }}
                for i in range(size)
            },
            "expose": {
                f"dispatch{i}": {"access": "write", "source": f"b{i}.request"}
                for i in range(size)
            } | {"meter": {"access": "read", "source": "meter/m0.power"}},
        },
        "experiment": {"start": "2026-01-15T00:00:00Z", "steps": steps, "seconds": 900},
    }


def settlement(prices, **extra):
    return {"interval_steps": 1, "import": prices, "export": 0, "eligible": [], **extra}


def cases():
    targets = {}
    config = fleet(1)
    config["installation"]["gateway"] = {"telemetry_delay": 1}
    targets["stale_telemetry"] = Case(config, "No request on stale telemetry", 0)

    config = fleet(1)
    targets["power_sign"] = Case(config, "Discharge at the first requested interval (kW)", -2)

    config = fleet(100)
    config["experiment"]["inputs"] = {f"b{i}.discharge_limit": 0 for i in range(50)}
    config["experiment"]["settlement"] = settlement(0, flexibility={
        "meters": list(config["installation"]["meters"]), "baseline": 0,
        "request": [100, 0, 0, 0], "payment": .1,
    })
    targets["derating"] = Case(config, "Deliver the requested flexibility in interval one (kWh)", 25)

    config = fleet(1)
    config["experiment"]["gateway"] = [1, 0, 1, 1]
    targets["outage_recovery"] = Case(config, "Resume dispatch when the gateway recovers (kW)", -2)

    config = fleet(1)
    config["installation"]["components"]["ev"] = {
        "type": "charger", "meter": "m0", "parameters": {"capacity": 20, "power": 4},
    }
    config["installation"]["expose"]["charge"] = {"access": "write", "source": "ev.request"}
    config["experiment"]["inputs"] = {"ev.connected": [1, 1, 0, 0], "ev.arrival": 1}
    targets["ev_departure"] = Case(config, "Reach the requested charge before departure (kWh)", 3)

    config = fleet(1)
    config["experiment"].update(recovery_steps=2, settlement=settlement([.4, .4, .1, .6]))
    targets["rebound_cost"] = Case(config, "Recovery restores one kWh at the cheaper rate", .10)

    config = fleet(1)
    config["experiment"]["settlement"] = settlement(.4, terminal={"b0.energy": .5})
    targets["terminal_depletion"] = Case(config, "Finish with the starting stored energy (kWh)", 5)
    return targets


def adapter(manifest, config, steps, run_id):
    case, mutated = config["case"], config["mutated"]
    if run_id is None:
        return None

    def controller(frame):
        index = frame["index"]
        if case == "stale_telemetry":
            reading = frame["measurements"]["meter"]
            if reading["value"] is None:
                return {}
            age = (datetime.fromisoformat(frame["time"]) - datetime.fromisoformat(reading["time"])).total_seconds()
            return {"dispatch0": -2} if mutated or age < 900 else {}
        if case == "power_sign":
            return {"dispatch0": 2 if mutated else -2} if index == 0 else {}
        if case == "derating":
            members = range(50) if mutated else range(50, 100)
            return {f"dispatch{i}": -2 for i in members} if index == 0 else {}
        if case == "outage_recovery":
            return {"dispatch0": -2} if frame["gateway"] and (not mutated or index < 2) else {}
        if case == "ev_departure":
            return {"charge": 4} if index in ([2, 3] if mutated else [0, 1]) else {}
        if case == "rebound_cost":
            return {"dispatch0": -4} if index == 0 else (
                {"dispatch0": 4} if index == (3 if mutated else 2) else {})
        if case == "terminal_depletion":
            return {"dispatch0": -4} if mutated else {}
        raise ValueError(f"unknown campaign case {case}")

    return controller


def measure(name, report):
    rows = report["rows"]
    if name == "stale_telemetry":
        return sum("dispatch0" in row["requests"] for row in rows)
    if name in ("power_sign", "outage_recovery"):
        return rows[0 if name == "power_sign" else 2]["signals"]["b0.power"]
    if name == "derating":
        return fsum(event["delivered_energy"] for event in report["settlement"]["flexibility"])
    if name == "ev_departure":
        return rows[2]["signals"]["ev.departure_energy"]
    if name == "rebound_cost":
        return report["settlement"]["recovery_cash_flow_cost"]
    return report["terminal_state"]["b0.energy"]


def campaign():
    reports = {}
    for name, case in cases().items():
        baseline, mutant = (
            run(case.config | {"controller": {"type": "reference", "case": name, "mutated": mutated}},
                Path("."), adapters={"reference": adapter})
            for mutated in (False, True)
        )
        expected = case.expected
        before, after = (measure(name, report) for report in (baseline, mutant))
        valid = isclose(before, expected, abs_tol=1e-9)
        detected = valid and not isclose(after, expected, abs_tol=1e-9)
        delta = compare(baseline, mutant)
        reports[name] = {
            "status": "detected" if detected else "missed",
            "requirement": case.intent, "expected": expected,
            "baseline": before, "mutated": after, "sites": len(case.config["installation"]["meters"]),
            "cash_flow_change": delta["net_cost_change"], "adjusted_cost_change": delta["adjusted_cost_change"],
            "traces": {"baseline": baseline, "mutant": mutant},
        }
    return {"passed": all(item["status"] == "detected" for item in reports.values()), "cases": reports}
