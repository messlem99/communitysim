import json
import unittest
from pathlib import Path

from engine.registry import selected
from engine.workflow import compare, run, validate
from ui.server import browser_config, demo

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


class ControllerRegistry(unittest.TestCase):
    def config(self):
        return json.loads((EXAMPLES / "registered.json").read_text())

    def test_registered_comparison_keeps_equivalent_experiment_identity(self):
        config = self.config()
        base = run(config, EXAMPLES)
        candidate = run(config | {"controller": {"type": "registered", "id": "PeakControl"}}, EXAMPLES)
        self.assertEqual(candidate["status"], "completed")
        self.assertEqual(candidate["controller"]["driver"]["version"], "1.0")
        self.assertEqual([row["signals"]["battery/cell.power"] for row in candidate["rows"]], [0, -1, 0, -2])
        self.assertEqual(compare(base, candidate)["candidate"], candidate["run"])

    def test_registered_adapter_sees_only_bound_names_and_receives_cleanup(self):
        config = self.config()
        events = []

        def adapter(manifest, driver, steps, run_id):
            self.assertEqual(set(manifest["ems"]), {"flow", "target"})
            self.assertEqual(manifest["forecasts"], {})
            if run_id is None:
                return None

            def decide(frame):
                self.assertEqual(set(frame["measurements"]), {"flow"})
                self.assertEqual(frame["forecasts"], {})
                return {"target": -2}

            decide.finish = lambda status, intervals: events.append((status, intervals))
            return decide

        config["controllers"]["Scheduled"] = {
            "driver": {"type": "local", "version": "1"}, "observations": {"flow": "grid"},
            "actions": {"target": "dispatch"},
        }
        report = run(config, EXAMPLES, adapters={"local": adapter})
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["rows"][0]["requests"], {"dispatch": -2})
        self.assertEqual(events, [("completed", 4)])

    def test_direction_and_allowlist_are_enforced(self):
        config = self.config()
        config["controllers"]["Scheduled"]["observations"]["energy"] = "dispatch"
        with self.assertRaisesRegex(ValueError, "must expose read"):
            validate(config, EXAMPLES)
        config = demo()
        config["controllers"]["Scheduled"]["driver"] = {
            "type": "http", "url": "http://127.0.0.1:3040/ems", "version": "1",
        }
        with self.assertRaisesRegex(ValueError, "approved EMS"):
            browser_config(config)
        allowed = ("http://127.0.0.1:3040/ems",)
        self.assertIs(browser_config(config, allowed), config)
        self.assertEqual(selected(config)["driver"]["url"], allowed[0])
        config["controllers"]["Scheduled"]["driver"]["url"] += "/other"
        with self.assertRaisesRegex(ValueError, "approved EMS"):
            browser_config(config, allowed)
