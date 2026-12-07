import json
import subprocess
import sys
import unittest
from pathlib import Path

from engine.figure import render
from engine.workflow import run


ROOT = Path(__file__).resolve().parents[1]


class InspectorChecks(unittest.TestCase):
    def test_vector_and_raster_export(self):
        spec = {
            "width": "single", "times": ["2026-01-15T00:00:00Z", "2026-01-15T00:15:00Z"],
            "outages": [False, True],
            "panels": [{"unit":"kW", "lines":[
                {"label":"EMS", "color":"#087759", "style":0, "values":[0, -2]},
                {"label":"Reference", "color":"#264e86", "style":1, "values":[0, None]},
            ]}],
        }
        for kind, marker in (("png", b"\x89PNG"), ("svg", b"<?xml"), ("pdf", b"%PDF-")):
            with self.subTest(format=kind):
                _, content = render(spec | {"format":kind})
                self.assertTrue(content.startswith(marker))
                if kind == "png":
                    self.assertEqual(int.from_bytes(content[16:20], "big"), 1050)
                if kind == "pdf":
                    self.assertIn(b"/FontFile2", content)

    def test_independent_ems_accepts_repeated_run_lifecycles(self):
        with subprocess.Popen([sys.executable, "-m", "ems", "--port", "0"], cwd=ROOT,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
            try:
                line = process.stdout.readline()
                self.assertIn("EMS listening", line)
                config = json.loads((ROOT / "examples/ems.json").read_text())
                config["controller"]["url"] = "http://" + line.split()[-1] + "/ems"
                first = run(config, ROOT / "examples")
                second = run(config, ROOT / "examples")
                self.assertEqual(first["status"], "completed")
                self.assertNotEqual(first["run"], second["run"])
                self.assertEqual(first["rows"], second["rows"])
                self.assertEqual([row["signals"]["battery.power"] for row in first["rows"]], [0, -2, 0, -2])
            finally:
                process.terminate()
                process.communicate(timeout=5)
