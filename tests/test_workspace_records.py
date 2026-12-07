import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engine.archive import read_window, settlement_at
from engine.workflow import digest, run
from ui.server import Jobs


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "community.json"


class WorkspaceRecords(unittest.TestCase):
    def config(self):
        return json.loads(EXAMPLE.read_text())

    def test_exact_configuration_and_settlement_lookup(self):
        config = self.config()
        with TemporaryDirectory() as output:
            archived = run(config, EXAMPLE.parent, archive=Path(output),
                           metadata={"project": "demo", "revision": "test", "label": "West"})
            directory = Path(output) / archived["run"]
            self.assertEqual(archived["configuration_sha256"], digest(config))
            self.assertEqual(json.loads((directory / "configuration.json").read_text()), config)
            self.assertEqual(json.loads((directory / "archive.json").read_text())["workspace"]["revision"], "test")
            window = read_window(directory, 1, 1)
            self.assertEqual(window["interval_indices"], [1])
            row = window["rows"][0]
            self.assertEqual(row["delivered"]["west_battery/inverter.request"], -2)
            self.assertEqual(row["equipment_inputs"]["west_battery/inverter"]["request"], -2)
            self.assertEqual(row["equipment_inputs"]["west_battery/inverter"]["interlock"], 1)
            period = settlement_at(directory, 1, row["start"])["period"]
            self.assertEqual(period["start"], row["start"])
            self.assertAlmostEqual(period["meters"]["west"]["import"], .75)

    def test_archived_file_series_replays_without_source_files(self):
        path = EXAMPLE.with_name("site.json")
        config = json.loads(path.read_text())
        with TemporaryDirectory() as output:
            archived = run(config, path.parent, archive=Path(output))
            folder = Path(output) / archived["run"]
            portable = json.loads((folder / "replay.json").read_text())
            self.assertIsInstance(portable["experiment"]["inputs"]["house.demand"], list)
            replayed = run(portable, folder)
            self.assertEqual(replayed["experiment"], archived["experiment"])
            self.assertEqual(replayed["rows"], archived["rows"])
            self.assertEqual(replayed["settlement"]["net_cost"], archived["settlement"]["net_cost"])

    def test_cancelled_run_retains_completed_intervals(self):
        config = self.config()
        # A progress callback requests cancellation at the end of the simulation, before billing.
        cancellation = []
        with TemporaryDirectory() as output:
            archived = run(config, EXAMPLE.parent, archive=Path(output), cancelled=lambda: bool(cancellation),
                           progress=lambda *_: cancellation.append(True))
            self.assertEqual(archived["status"], "cancelled")
            self.assertEqual(archived["interval_count"], 4)
            self.assertIsNone(archived["settlement"])
            self.assertFalse(archived["tests"])
            directory = Path(output) / archived["run"]
            self.assertEqual(len(read_window(directory, 0, 4)["rows"]), 4)
            self.assertEqual(settlement_at(directory, 1, archived["rows"][1]["start"]), {})

    def test_queued_cancel_is_reported_as_an_archive(self):
        jobs = None
        with TemporaryDirectory() as output:
            try:
                jobs = Jobs(Path(output), None)
                from threading import Event

                blocker = Event()
                first = jobs.pool.submit(blocker.wait, 2)
                second = jobs.pool.submit(blocker.wait, 2)
                token = jobs.launch(self.config(), {"label": "Queued simulation"})
                self.assertEqual(jobs.status(token)["status"], "queued")
                self.assertTrue(jobs.cancel(token))
                blocker.set()
                first.result()
                second.result()
                archived = jobs.pending[token]["future"].result(timeout=2)
                self.assertEqual(jobs.status(token)["run"], archived)
                meta = json.loads((Path(output) / archived / "archive.json").read_text())
                self.assertEqual((meta["status"], meta["interval_count"]), ("cancelled", 0))
            finally:
                if jobs:
                    jobs.pool.shutdown()
