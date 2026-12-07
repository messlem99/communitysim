import csv
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engine.acceptance import acceptance, experiment, reference_ems
from engine.evidence import qualification
from engine.models import DualChargerAllocation
from engine.workflow import run


class Acceptance(unittest.TestCase):
    def test_matched_comparison_and_exact_verdicts(self):
        report = acceptance()
        self.assertEqual(report["status"], "passed")
        self.assertTrue(report["reproducible"])
        self.assertEqual(report["detections"], {"aggregate": 0, "detailed": 3})
        self.assertEqual(report["defects"]["misrouted_dispatch"]["failed_checks"],
                         ["operating_cost", "minimum_west_voltage"])
        self.assertEqual(report["defects"]["closed_gateway"]["failed_checks"], ["offline_issues"])
        self.assertEqual(report["defects"]["missed_departure"]["failed_checks"], ["departure_energy_kwh"])

    def test_battery_limits_and_sampled_protection(self):
        cfg = experiment()
        installation = cfg["installation"]
        installation["components"]["west_battery"]["parameters"].update(
            minimum_energy=4.75, minimum_voltage=.96, maximum_voltage=1.1, voltage_reset_margin=.005,
            reconnect_seconds=1800)
        installation["components"]["east_battery"]["parameters"]["reconnect_seconds"] = 1800
        ex = cfg["experiment"]
        ex["steps"] = 8
        ex.pop("settlement")
        ex.pop("gateways")
        ex["inputs"].update({"west_load.demand": [3, 5, 3, 3, 3, 3, 3, 3],
                             "ev.connected": 0, "west_battery.interlock": 1,
                             "east_battery.temperature": [25, 50, 55, 45, 35, 35, 25, 25]})
        cfg["controller"] = {"commands": {"west": [-4, 0, 0, 0, 0, 0, 2, 0], "east": 4}}
        rows = [row["signals"] for row in run(cfg, Path("."))["rows"]]
        self.assertEqual(rows[0]["west_battery.power"], -1)
        self.assertEqual(rows[0]["west_battery.energy"], 4.75)
        self.assertLess(rows[1]["grid/west.voltage"], .96)
        self.assertEqual([row["west_battery.tripped"] for row in rows], [0, 0, 1, 1, 1, 0, 0, 1])
        self.assertAlmostEqual(rows[1]["east_battery.power"], 4/3)
        self.assertEqual([row["east_battery.tripped"] for row in rows], [0, 0, 1, 1, 1, 1, 0, 0])

    def test_outage_policy_rejects_missed_samples_after_recovery(self):
        cfg = experiment()
        cfg["installation"]["expose"]["departure"]["telemetry_availability"] = "acquisition_and_delivery"
        report = run(cfg, Path("."))
        self.assertEqual(report["rows"][3]["observation"]["measurements"]["departure"]["quality"], "unavailable")
        cfg["installation"]["expose"]["departure"].pop("telemetry_availability")
        report = run(cfg, Path("."))
        self.assertEqual(report["rows"][3]["observation"]["measurements"]["departure"]["quality"], "available")

    def test_named_http_transport_disconnects_and_resumes(self):
        cfg = experiment()
        with reference_ems() as endpoint:
            cfg["controller"] = {"type": "http", "url": endpoint + "/closed_gateway",
                                 "protocol": "1", "version": "1", "transport": "gateway",
                                 "transport_gateway": "east"}
            report = run(cfg, Path("."))
        self.assertEqual(report["status"], "completed")
        row = report["rows"][2]
        self.assertTrue(row["gateway"])
        self.assertFalse(row["observation"]["gateways"]["east"])
        self.assertEqual(row["requests"], {})

    def test_station_allocation(self):
        model = DualChargerAllocation({"station_power": 172.5})
        for demand, limit in [((100, 100), (86.25, 86.25)), ((10, 200), (10, 162.5)),
                              ((200, 0), (172.5, 0)), ((25, 35), (25, 35))]:
            inputs = {key: value for key, (_, value) in model.inputs.items()} | {
                "plug1_request": demand[0], "plug2_request": demand[1],
            }
            _, allocation = model.step(model.initial(), inputs, 1)
            self.assertEqual(tuple(allocation.values()), limit)

    def test_station_redistributes_power_while_second_plug_starts(self):
        model = DualChargerAllocation({"station_power": 100, "startup_seconds": 30})
        inputs = {key: value for key, (_, value) in model.inputs.items()} | {
            "plug1_request": 100, "plug2_request": 100, "plug2_new_session": 1,
        }
        _, values = model.step((30, 30), inputs, 1 / 60)
        self.assertEqual(values, {"plug1_limit": 75, "plug2_limit": 25})

    def test_measurement_provenance_sample_coverage_and_units(self):
        cfg = experiment()
        with TemporaryDirectory() as output:
            path = Path(output)
            (path / "config.json").write_text(json.dumps(cfg))
            observations = path / "observations.csv"

            def assets(file):
                return {"file": file, "sha256": sha256((path / file).read_bytes()).hexdigest()}

            def readings(values):
                with observations.open("w", newline="") as file:
                    out = csv.writer(file)
                    out.writerow(["time", "load"])
                    for hour, load in zip((15, 30, 45), values):
                        out.writerow([f"2025-01-01T00:{hour}:00+00:00", load])

            readings([2, 4, 2])
            spec = {"case": "installation", "source": "Analytic fixture", "conditions": "Test timestamps and metrics.",
                    "experiment": assets("config.json"), "observations": assets("observations.csv"),
                    "window": [0, 3], "comparisons": {"meter_power": {
                        "signal": "meter/west.power", "unit": "kW", "column": "load", "statistic": "rmse", "max_error": 1}}}
            result = qualification(spec, path)
            self.assertEqual(result["status"], "passed")
            self.assertEqual(result["comparisons"]["meter_power"]["bias"], 1)
            readings([2, "", 2])
            spec["observations"] = assets("observations.csv")
            result = qualification(spec, path)
            self.assertEqual(result["status"], "inconclusive")
            self.assertEqual(result["comparisons"]["meter_power"]["samples"], 2)
            spec["comparisons"]["meter_power"]["unit"] = "W"
            with self.assertRaisesRegex(ValueError, "specify the signal unit kW"):
                qualification(spec, path)

    def test_trial_counts_failures_and_uses_only_counterbalanced_correct_pairs(self):
        from engine.workflow_trial import trial

        with TemporaryDirectory() as output:
            file = Path(output) / "trial.csv"
            file.write_text("operator,task,order,workflow,active_seconds,wall_seconds,passed,assisted\n"
                            "a,run,1,reference,40,50,1,0\na,run,2,workspace,30,35,1,0\n"
                            "b,run,2,reference,50,65,1,0\nb,run,1,workspace,30,40,1,0\n"
                            "c,run,1,reference,60,70,1,0\nc,run,2,workspace,10,30,0,0\n")
            result = trial(file)["tasks"]["run"]
            self.assertEqual(result["unaided_correct"], {"reference": 3, "workspace": 2})
            self.assertEqual(result["median_seconds_saved"], {"active_seconds": 15, "wall_seconds": 20})
