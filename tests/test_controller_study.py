import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from field.controller_methods import train
from field.controller_verification import study


class ControllerStudy(unittest.TestCase):
    def test_matched_comparison_counts_and_masked_defects(self):
        with TemporaryDirectory() as output:
            result = study(Path(output))
            self.assertEqual(result["installations"], 9)
            self.assertEqual(result["operational_failures"], 144)
            self.assertEqual(result["witnesses_observed"], 144)
            self.assertEqual(result["masked_defects"], 9)
            self.assertEqual(result["valid_runs"], 45)
            self.assertTrue(result["network_oracle"]["passed"])
            self.assertEqual(result["aggregate"]["detected"], 69)
            self.assertEqual(result["detailed"]["detected"], 132)
            self.assertEqual(result["aggregate"]["false_positives"], 27)
            self.assertEqual(result["detailed"]["false_positives"], 0)
            self.assertEqual(result["delivery_aware_replay"]["detected"], 144)
            reports = json.loads((Path(output) / "campaign.json").read_text())["runs"]
            self.assertTrue(all(row["masked_outcome_equivalent"] for row in reports if row["label"] == "masked"))

    def test_training_is_repeatable(self):
        first = train(11, episodes=4)
        self.assertTrue(first)
        self.assertEqual(first, train(11, episodes=4))
        self.assertNotEqual(first, train(31, episodes=4))
