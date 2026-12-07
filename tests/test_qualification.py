import json
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from engine.campaign import campaign
from engine.evidence import qualification


ROOT = Path(__file__).resolve().parents[1]


class QualificationChecks(unittest.TestCase):
    def test_seeded_mutations_and_reference(self):
        report = campaign()
        self.assertTrue(report["passed"])
        self.assertEqual(len(report["cases"]), 7)
        self.assertEqual(report["cases"]["derating"]["sites"], 100)
        terminal = report["cases"]["terminal_depletion"]
        self.assertEqual(terminal["cash_flow_change"], 0)
        self.assertEqual(terminal["adjusted_cost_change"], 2)

    def test_outcomes_are_held_out_and_missing_samples_are_inconclusive(self):
        config = json.loads((ROOT / "examples/gateway.json").read_text())
        config["controller"] = {"commands": {"ess_dispatch": [-2, 0, 0, 0]}}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def asset(name, content):
                value = content.encode()
                (root / name).write_bytes(value)
                return {"file": name, "sha256": sha256(value).hexdigest()}

            data = "time,power,energy\n2026-01-15T00:15:00Z,-2,4.5\n"
            spec = {
                "case": "stream", "source": "Analytical fixture",
                "conditions": "Two kW dispatch over one 15-minute interval with unit efficiency",
                "experiment": asset("run.json", json.dumps(config)),
                "observations": asset("reference.csv", data), "window": [0, 1],
                "comparisons": {
                    "battery_power": {"signal": "battery.power", "column": "power", "max_error": 0},
                    "stored_energy": {"signal": "battery.energy", "column": "energy", "max_error": 0},
                },
            }
            report = qualification(spec, root)
            self.assertEqual(report["status"], "passed")
            self.assertNotIn("reference.csv", json.dumps(report["run"]["resolved"]))
            self.assertEqual(qualification(spec | {"window": [0, 2]}, root)["status"], "inconclusive")
            config["experiment"]["inputs"] = {"battery.discharge_limit": {
                "file": "reference.csv", "column": "power",
            }}
            spec["experiment"] = asset("run.json", json.dumps(config))
            with self.assertRaisesRegex(ValueError, "cannot also be"):
                qualification(spec, root)

    def test_openems_sign_scale_and_outage_over_http(self):
        cmd = [sys.executable, "main.py", "openems", "examples/gateway.json",
               "examples/devices.json", "--port", "0"]
        with subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as process:
            try:
                line = process.stdout.readline()
                self.assertIn("REST gateway listening", line)
                url = "http://" + line.split()[-1]

                def read(path):
                    with urlopen(url + path, timeout=3) as response:
                        return json.load(response)

                def post(path, value):
                    request = Request(url + path, json.dumps(value).encode(),
                                      headers={"Content-Type": "application/json"})
                    with urlopen(request, timeout=3) as response:
                        return response.read()

                self.assertIsNone(read("/rest/channel/ess0/Soc")["value"])
                self.assertEqual(post("/rest/channel/ess0/SetActivePowerEquals", {"value": 2000}), b"")
                self.assertEqual(json.loads(post("/simulation/step", {}))["signals"]["battery.power"], -2)
                self.assertEqual(read("/rest/channel/ess0/ActivePower")["value"], 2000)
                self.assertEqual(read("/rest/channel/ess0/Soc")["value"], 45)
                post("/simulation/step", {})
                with self.assertRaises(HTTPError) as error:
                    read("/rest/channel/ess0/Soc")
                self.assertEqual(error.exception.code, 503)
                post("/simulation/step", {})
                self.assertEqual(read("/rest/channel/ess0/Soc")["value"], 45)
            finally:
                process.terminate()
                process.communicate(timeout=5)
