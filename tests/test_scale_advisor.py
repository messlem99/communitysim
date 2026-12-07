import json
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from engine.runtime import Simulation
from engine.workflow import validate
from field.scale import analytical
from ui.advisor import response


class AdditionalVerification(unittest.TestCase):
    def test_analytical_branch_currents_and_losses(self):
        for size in (3, 1000):
            with self.subTest(buses=size):
                self.assertTrue(analytical(size)["passed"])

    def test_streaming_matches_full_history_with_delayed_telemetry(self):
        directory = Path(__file__).resolve().parents[1] / "examples"
        config = json.loads((directory / "site.json").read_text())
        config["installation"].setdefault("gateway", {})["telemetry_delay"] = 2
        _, experiment = validate(config, directory)
        retained = Simulation(experiment)
        streamed = Simulation(experiment, retain_rows=False)
        self.assertEqual(streamed.step({}), retained.step({}))
        self.assertEqual(streamed.step({}), retained.step({}))
        checkpoint = streamed.checkpoint()
        expected = [retained.step({}), retained.step({})]
        self.assertEqual([streamed.step({}), streamed.step({})], expected)
        streamed.restore(checkpoint)
        self.assertEqual([streamed.step({}), streamed.step({})], expected)
        self.assertEqual(streamed.rows, [])

    @patch("ui.advisor.post")
    def test_assistant_routing_and_error_redaction(self, post):
        request = {"provider": "nvidia", "model": "chosen-model", "key": "fixture-key"}
        post.return_value = {"choices": [{"message": {"content": "Explanation with fixture-key"}}]}
        self.assertEqual(response(request, test=True)["model"], "chosen-model")
        url, data, headers = post.call_args.args
        self.assertEqual(url, "https://integrate.api.nvidia.com/v1/chat/completions")
        self.assertEqual(headers, {"Authorization": "Bearer fixture-key"})
        self.assertNotIn("fixture-key", json.dumps(data))
        chat = request | {"messages": [{"role": "user", "content": "What does this assessment mean?"}]}
        self.assertEqual(response(chat)["message"], "Explanation with [credential removed]")
        post.side_effect = HTTPError(url, 401, "fixture-key", None, None)
        with self.assertRaisesRegex(ValueError, "Check the API key"):
            response(request, test=True)
        with self.assertRaisesRegex(ValueError, "Select a provider"):
            response(request | {"provider": "https://unknown.example"}, test=True)
