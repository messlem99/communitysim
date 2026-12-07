import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from engine.runtime import Simulation
from engine.workflow import run, validate


class Workbench(unittest.TestCase):
    def config(self):
        return {
            "installation": {
                "meters": {"a": "ownerA", "b": "ownerB"},
                "components": {name: {"type": "inverter", "meter": name,
                                      "parameters": {"apparent_power": 5}} for name in ("a", "b")},
                "gateways": {"a": {"ordering": "latest"}, "b": {"ordering": "fifo"}},
                "expose": {
                    "first": {"source": "a.request", "access": "write", "gateway": "a"},
                    "second": {"source": "b.request", "access": "write", "gateway": "b"},
                    "view": {"source": "b.power", "access": "read", "gateway": "a", "telemetry_delay": 1},
                },
            },
            "experiment": {"start": "2025-01-01T00:00:00+00:00", "seconds": 900, "steps": 4,
                           "channels": {"first": {"command_delay": [2, 0, 0, 0]},
                                        "second": {"command_delay": [2, 0, 0, 0]}},
                           "gateways": {"a": {"online": [1, 1, 1, 0]}}},
        }

    def test_gateway_outages_and_ordering(self):
        _, experiment = validate(self.config(), Path("."))
        simulation = Simulation(experiment, retain_rows=False)
        simulation.step({"first": 1, "second": 1})
        row = simulation.step({"first": 2, "second": 2})
        self.assertEqual(row["delivered"], {"a.request": 2})
        checkpoint = simulation.checkpoint()
        row = simulation.step({})
        self.assertEqual(row["delivered"], {"b.request": 2})
        self.assertEqual([x["status"] for x in row["command_events"]],
                         ["superseded", "delivered", "delivered"])
        self.assertEqual(row["observation"]["measurements"]["view"]["time"],
                         "2025-01-01T00:15:00+00:00")
        simulation.restore(checkpoint)
        self.assertEqual(row, simulation.step({}))
        last = simulation.step({"first": 3, "second": 3})
        self.assertEqual(last["delivered"], {"b.request": 3})
        self.assertEqual(last["observation"]["measurements"]["view"]["quality"], "unavailable")

    def test_voltage_coupling_matches_closed_form(self):
        cfg = {
            "installation": {"meters": {"m": "owner"},
                "components": {"zip": {"type": "voltage_load", "meter": "m",
                                       "parameters": {"impedance_fraction": 1}}},
                "voltage_inputs": {"zip.voltage": "b"},
                "feeder": {"base_kva": 100, "branches": {"b": {"parent": "slack", "resistance": .1, "reactance": 0}},
                           "meters": {"m": {"bus": "b"}}, "coupling_tolerance": 1e-10}},
            "experiment": {"start": "2025-01-01T00:00:00Z", "steps": 1, "seconds": 900,
                           "inputs": {"zip.demand": 50}},
        }
        report = run(cfg, Path("."))
        values = report["rows"][0]["signals"]
        expected = 1 / 1.05
        self.assertAlmostEqual(values["grid/b.voltage"], expected, places=9)
        self.assertAlmostEqual(values["zip.power"], 50 * expected**2, delta=2e-8)
        cfg["installation"]["feeder"]["coupling_iterations"] = 1
        self.assertEqual(run(cfg, Path("."))["status"], "execution_error")

    def test_reactive_power_and_archived_settlement_parity(self):
        cfg = self.config()
        cfg["experiment"]["inputs"] = {"b.reactive_request": 4}
        cfg["experiment"]["settlement"] = {"eligible": ["a", "b"], "interval_steps": 1,
                                            "import": .2, "export": .1}
        cfg["installation"]["feeder"] = {
            "base_kva": 100, "branches": {"bus": {"parent": "slack", "resistance": 0, "reactance": .01}},
            "meters": {"a": {"bus": "bus"}, "b": {"bus": "bus", "reactive_ratio": 1}},
        }
        cfg["controller"] = {"type": "schedule", "commands": {"second": 3}}
        standard = run(cfg, Path("."))
        with TemporaryDirectory() as temp:
            archived = run(cfg, Path("."), archive=Path(temp))
            saved = Path(temp) / archived["run"]
            rows = [json.loads(line) for line in (saved / "intervals.jsonl").read_text().splitlines()]
            self.assertEqual(rows, standard["rows"])
            self.assertEqual(archived["interval_count"], 4)
            self.assertEqual(archived["settlement"]["net_cost"], standard["settlement"]["net_cost"])
            self.assertEqual(archived["tests"], standard["tests"])
            self.assertEqual(len((saved / "settlement.jsonl").read_text().splitlines()), 4)
        self.assertEqual(rows[-1]["signals"]["meter/b.reactive"], 4)
        self.assertGreater(rows[-1]["signals"]["grid/slack.reactive"], 4)

    def test_blocks_compound_rules_and_portable_policy(self):
        cfg = self.config()
        cfg["experiment"]["gateways"] = {}
        cfg["experiment"]["channels"] = {}
        for driver, expected in (
            ({"type": "graph", "blocks": [{"id": "setpoint", "op": "parameter", "source": "target"}],
              "outputs": {"command": "setpoint"}, "parameters": {"target": -2}}, -2),
            ({"type": "rules", "rules": [{
                "match": "all", "conditions": [{"input": "sense", "operator": "ge", "threshold": 0},
                                                {"input": "sense", "operator": "le", "threshold": 1}],
                "commands": {"command": 1}}]}, 1),
            ({"type": "rl", "inputs": ["sense"], "outputs": {"command": [-4, 4]}, "missing": 0,
              "layers": [{"weights": [[0]], "bias": [.5], "activation": "linear"}]}, 2),
        ):
            with self.subTest(driver=driver["type"]):
                cfg["controllers"] = {"custom": {"driver": driver, "observations": {"sense": "view"},
                                                  "actions": {"command": "first"}}}
                cfg["controller"] = {"type": "registered", "id": "custom"}
                report = run(cfg, Path("."))
                self.assertEqual(report["status"], "completed", report.get("errors"))
                row = report["rows"][-1]
                self.assertEqual(row["signals"]["a.power"], expected)
                self.assertIn("controller_debug", row)
