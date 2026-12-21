import subprocess
import unittest
from unittest.mock import Mock, call, patch

from suite import Harness


class ModelPullTest(unittest.TestCase):
    MODEL = "qwen3:4b-instruct-2507-q4_K_M"

    def setUp(self):
        self.harness = Mock(spec=Harness)
        self.harness.env = {"COGNITIVECRAFT_OLLAMA_MODEL": self.MODEL}
        self.pull = call("exec", "-T", "ollama", "ollama", "pull", self.MODEL)

    @patch("suite.time.sleep")
    def test_retries_the_real_pull_with_the_original_model_on_registry_unavailability(self, sleep):
        self.harness.compose.side_effect = [
            RuntimeError("Error: pull model manifest: 503: upstream connect error"),
            RuntimeError("Error: 503:"),
            "native docker pull completed",
        ]
        result = Harness.pull_generation_model(self.harness)
        self.assertEqual("native docker pull completed", result)
        self.assertEqual([self.pull] * 3, self.harness.compose.call_args_list)
        self.assertEqual([call(12), call(30)], sleep.call_args_list)
        self.assertEqual(2, self.harness.event.call_count)

    @patch("suite.time.sleep")
    def test_reports_storage_or_permanent_registry_failure(self, sleep):
        self.harness.compose.side_effect = RuntimeError("Error: 503: registry unavailable")
        with self.assertRaisesRegex(RuntimeError, "503: registry unavailable"):
            Harness.pull_generation_model(self.harness)
        self.assertEqual([self.pull] * 4, self.harness.compose.call_args_list)
        self.assertEqual([call(12), call(30), call(60)], sleep.call_args_list)

        self.harness.compose.reset_mock()
        sleep.reset_mock()
        self.harness.compose.side_effect = RuntimeError("Error: no space left on device")
        with self.assertRaisesRegex(RuntimeError, "no space left on device"):
            Harness.pull_generation_model(self.harness)
        self.harness.compose.assert_called_once_with(*self.pull.args)
        sleep.assert_not_called()

    @patch("suite.time.sleep")
    def test_resumes_a_pull_that_outlived_the_compose_timeout(self, sleep):
        # J06 attempt 4: about twenty parallel jobs pulled at once and several hit the 400 s compose timeout.
        self.harness.compose.side_effect = [
            subprocess.TimeoutExpired(["docker", "compose", "exec", "ollama", "pull"], 400),
            "native docker pull completed",
        ]
        self.assertEqual("native docker pull completed", Harness.pull_generation_model(self.harness))
        self.assertEqual([self.pull] * 2, self.harness.compose.call_args_list)
        self.assertEqual([call(12)], sleep.call_args_list)

    @patch("suite.time.sleep")
    def test_new_container_without_a_listener_uses_the_same_pull_budget(self, sleep):
        unavailable = RuntimeError("Native I00 Compose command failed: exec -T ollama: "
                                   "Error: ollama server not responding - could not connect to ollama server, "
                                   "run 'ollama serve' to start it\n")
        self.harness.compose.side_effect = [unavailable, "downloaded"]
        self.assertEqual("downloaded", Harness.pull_generation_model(self.harness))
        self.assertEqual([self.pull] * 2, self.harness.compose.call_args_list)
        sleep.assert_called_once_with(12)
        self.assertEqual("not-listening", self.harness.event.call_args.args[1]["status"])

        self.harness.compose.reset_mock()
        sleep.reset_mock()
        self.harness.compose.side_effect = [unavailable, RuntimeError("Error: 503:"),
                                            subprocess.TimeoutExpired(["docker"], 400), unavailable]
        with self.assertRaisesRegex(RuntimeError, "ollama server not responding"):
            Harness.pull_generation_model(self.harness)
        self.assertEqual([self.pull] * 4, self.harness.compose.call_args_list)
        self.assertEqual([call(12), call(30), call(60)], sleep.call_args_list)
