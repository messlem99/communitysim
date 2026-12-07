import json
import random
import unittest
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from engine.assistant import draft
from engine.compiler import compile_installation
from engine.models import Battery
from engine.runtime import Simulation
from engine.workflow import compare, run, validate


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def example(name="site"):
    return json.loads((EXAMPLES / (name + ".json")).read_text())


class Verification(unittest.TestCase):
    def test_trace_distinguishes_interval_and_measurement_timestamps(self):
        config = example()
        config["installation"]["gateway"]["telemetry_delay"] = 1
        config["experiment"]["gateway"] = 1
        config["experiment"]["tests"] = {
            role: {"metric": "trace", "signal": signal, "max": 10,
                   "expected": [0] * 4, "window": [2, 3]}
            for role, signal in [("meter", "meter/home.power"), ("controller", "ems/grid")]
        }
        result = run(config, EXAMPLES)
        row = result["rows"][2]
        meter = result["tests"]["meter"]["evidence"]
        telemetry = result["tests"]["controller"]["evidence"]
        self.assertEqual(meter["worst_sample"], row["start"])
        self.assertEqual(meter["observed_at"], row["end"])
        self.assertEqual(telemetry["worst_sample"], row["start"])
        self.assertEqual(telemetry["observed_at"], result["rows"][0]["end"])

    def test_battery_balance_over_operating_envelope(self):
        randomizer = random.Random(21)
        model = Battery(dict(capacity=12, initial=6, charge=5, discharge=4,
                             charge_efficiency=0.93, discharge_efficiency=0.87))
        for _ in range(500):
            energy = randomizer.uniform(0, 12)
            hours = randomizer.uniform(0.01, 2)
            limit = randomizer.uniform(0, 5)
            request = randomizer.uniform(-8, 8)
            end, output = model.step(energy, {"available": 1, "request": request,
                                     "charge_limit": limit, "discharge_limit": limit}, hours)
            power = output["power"]
            change = power * 0.93 if power >= 0 else power / 0.87
            self.assertAlmostEqual(end - energy, hours * change, places=12)
            self.assertTrue(0 <= end <= 12)
            self.assertTrue(-min(limit, 4) <= power <= min(limit, 5))

    def test_feedback_and_checkpoint(self):
        config = example("feedback")
        _, experiment = validate(config, EXAMPLES)
        simulator = Simulation(experiment)
        simulator.step({})
        snapshot = simulator.checkpoint()
        for _ in range(3):
            simulator.step({})
        original = simulator.result()
        simulator.restore(snapshot)
        for _ in range(3):
            simulator.step({})
        self.assertEqual(original, simulator.result())
        self.assertEqual([row["signals"]["meter/site.power"] for row in original["rows"]],
                         [3, 1.5, 2.25, 1.875])

    def test_forecast_does_not_leak_future_revision(self):
        _, experiment = validate(example("heating"), EXAMPLES)
        simulator = Simulation(experiment)
        self.assertEqual(simulator.frame()["forecasts"]["outside"][0]["value"], 10)
        simulator.step({})
        self.assertEqual(simulator.frame()["forecasts"]["outside"][0]["value"], 8)

    def test_timing_and_command_expiration(self):
        config = example()
        config["experiment"].update(controller_period=2, command_delay=[1, 0, 1, 0],
                                    gateway=[1, 1, 1, 1])
        config["experiment"]["tests"].pop("telemetry_recovery")
        result = run(config, EXAMPLES)
        rows = result["rows"]
        self.assertEqual([row["controller_due"] for row in rows], [True, False, True, False])
        self.assertEqual([row["signals"]["battery/cell.power"] for row in rows], [0, -1, 0, -2])

    def test_phase_tariffs_wear_and_terminal_accounting(self):
        config = example()
        experiment = config["experiment"]
        experiment.update(warmup_steps=1, recovery_steps=1)
        rules = experiment["settlement"]
        rules.update(interval_steps=1, sharing=0, tariffs={"home": {"import": .4}, "roof": {"export": .1}},
                     wear={"battery/cell.power": .03}, terminal={"battery/cell.energy": .2})
        report = run(config, EXAMPLES)
        cash = report["settlement"]
        self.assertEqual([row["phase"] for row in report["rows"]], ["warmup", "operation", "operation", "recovery"])
        self.assertAlmostEqual(cash["operating_cash_flow_cost"], .4)
        self.assertAlmostEqual(cash["recovery_cash_flow_cost"], .05)
        self.assertAlmostEqual(cash["wear_cost"]["battery/cell.power"], .0225)
        self.assertAlmostEqual(cash["adjusted_cost"], .45 + .0225 - .2*(4 - 1.25/.9))
        reference = run(config | {"controller": {}}, EXAMPLES)
        self.assertNotEqual(compare(reference, report)["net_cost_change"],
                            compare(reference, report)["adjusted_cost_change"])

    def test_radial_voltage_matches_closed_form(self):
        model = compile_installation({"meters": {"site": "owner"}, "feeder": {
            "base_kva": 100, "branches": {"end": {"parent": "slack", "resistance": .08, "reactance": 0}},
            "meters": {"site": {"bus": "end"}},
        }})
        calculated = model.feeder.solve({"site": 20})
        expected = (1 + (1 - 4 * .08 * .2) ** .5) / 2
        self.assertAlmostEqual(calculated["grid/end.voltage"], expected, places=7)
        self.assertAlmostEqual(calculated["grid/slack.power"], 20 / expected, places=5)
        self.assertGreater(calculated["grid/slack.power"], 20)

    def test_seconds_clock_charges_full_interval_for_end_state(self):
        config = example("heating")
        config["experiment"]["tests"] = {
            "instant": {"metric":"response", "trigger":"gateway", "response":"heat.heating",
                        "time_unit":"seconds", "max": 0},
        }
        # A cold initial zone starts heating immediately. Its first output is sampled at interval end.
        config["installation"]["components"]["heat"]["parameters"]["initial"] = 18
        report = run(config, EXAMPLES)
        self.assertEqual(report["tests"]["instant"]["status"], "failed")
        config["experiment"]["tests"]["instant"]["max"] = 900
        report = run(config, EXAMPLES)
        self.assertEqual(report["tests"]["instant"]["evidence"][0]["seconds"], 900)

    def test_assistant_cannot_replace_approved_requirement(self):
        config = example()
        original = deepcopy(config)
        response = {"choices": [{"message": {"content": '{"tests":{"import":{"max":9999}}}'}}]}
        with patch.dict("os.environ", {"AI_API_KEY": "mock"}), patch("engine.assistant.post", return_value=response):
            with self.assertRaisesRegex(ValueError, "cannot replace"):
                draft(config, EXAMPLES, "Make the test pass", "https://example.test/chat", "mock")
        self.assertEqual(config, original)

    def test_http_lifecycle_preserves_partial_failure(self):
        messages = []

        class EMS(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                messages.append(message)
                event = message["event"]
                if event == "step" and message["index"] == 3:
                    self.send_error(503)
                    return
                reply = {"ready": True} if event == "start" else {"commands": {"dispatch": -2}}
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(reply).encode())

        with ThreadingHTTPServer(("127.0.0.1", 0), EMS) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            config = example()
            config["controller"] = {
                "type":"http", "url":f"http://127.0.0.1:{server.server_port}",
                "protocol":"1", "version":"test", "transport":"gateway", "timeout":2,
            }
            try:
                result = run(config, EXAMPLES)
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(result["status"], "execution_error")
        self.assertEqual(len(result["rows"]), 3)
        self.assertEqual(result["errors"][0]["stage"], "step")
        self.assertEqual([event["index"] for event in messages if event["event"] == "step"], [0, 1, 3])
        self.assertEqual(messages[-1]["event"], "end")
        self.assertEqual(messages[-1]["completed_intervals"], 3)
        self.assertEqual({event["run"] for event in messages}, {result["run"]})

    def test_registered_contract_is_explicit_and_versioned(self):
        config = example()
        config["experiment"]["settlement"].update(contract="operator", version="2026-01",
                                                  terms={"fixed": 2})
        with self.assertRaisesRegex(ValueError, "unregistered"):
            run(config, EXAMPLES)

        def charge(summary, rows, terms):
            self.assertEqual(len(rows), 4)
            return summary | {"net_cost": summary["net_cost"] + terms["fixed"]}

        result = run(config, EXAMPLES, contracts={("operator", "2026-01"): charge})
        self.assertAlmostEqual(result["settlement"]["net_cost"], 2.1025)
        self.assertEqual(result["settlement"]["version"], "2026-01")

    def test_ev_charge_and_departure_with_efficiency_and_capacity(self):
        from engine.models import Charger

        model = Charger({"capacity": 10, "power": 8, "efficiency": .8})
        state = model.initial()
        state, first = model.step(state, {"connected": 1, "arrival": 5, "request": 9}, .5)
        self.assertAlmostEqual(first["energy"], 8.2)
        state, second = model.step(state, {"connected": 1, "request": 8}, .5)
        self.assertAlmostEqual(second["power"], 4.5)
        self.assertAlmostEqual(second["energy"], 10)
        _, departure = model.step(state, {"connected": 0, "request": 8}, .5)
        self.assertEqual(departure["departure"], 1)
        self.assertAlmostEqual(departure["departure_energy"], 10)
        self.assertEqual(departure["power"], 0)

    def test_thermal_model_matches_equilibrium_and_free_cooling(self):
        from math import exp

        config = example("heating")
        _, experiment = validate(config, EXAMPLES)
        simulator = Simulation(experiment)
        step = simulator.step({"permit": 0})
        expected = 8 + (20 - 8) * exp(-.6 * .25 / 5)
        self.assertAlmostEqual(step["signals"]["heat.temperature"], expected, places=12)
        _, pump = experiment.model.models["heat"]
        equilibrium = 8 + 7.2 / .6
        _, stable = pump.step((equilibrium, True, 0), {"outside": 8, "gain": 7.2,
                                                     "request": 0, "available": 1}, .25)
        self.assertAlmostEqual(stable["temperature"], equilibrium, places=12)

    def test_external_adapter_validation_and_lifecycle(self):
        calls = []

        def adapter(manifest, config, steps, run_id):
            self.assertIn("dispatch", manifest["ems"])
            self.assertEqual(config["version"], "1")
            if run_id is None:
                calls.append("validate")
                return None

            def step(observation):
                calls.append(observation["index"])
                return {"dispatch": -2}

            step.finish = lambda status, intervals: calls.append((status, intervals))
            return step

        config = example()
        config["controller"] = {"type": "plant", "version": "1"}
        result = run(config, EXAMPLES, adapters={"plant": adapter})
        self.assertEqual(result["status"], "completed")
        self.assertEqual(calls, ["validate", 0, 1, 2, 3, ("completed", 4)])
