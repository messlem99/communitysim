import unittest

from field.cases import HERE, packaged_eigg
from engine.workflow import run


class FieldVerification(unittest.TestCase):
    def test_eigg_published_balance_and_input_disagreement(self):
        packaged = packaged_eigg()
        result = run(packaged["config"], HERE)
        self.assertEqual(len(result["rows"]), 8760)
        self.assertEqual(result["tests"]["published_balance"]["status"], "passed")
        self.assertEqual(result["tests"]["planning_input_match"]["status"], "failed")
        self.assertAlmostEqual(packaged["metrics"]["published_minus_profile_weighted_kwh"],
                               40544.2957669, places=5)
