"""Network inputs are fetched with bounded, backed-off retries (J06 failure analysis, class 7)."""
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fetch  # noqa: E402


class Runs:
    def __init__(self, *codes):
        self.codes, self.commands = list(codes), []

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        code = self.codes.pop(0)
        return subprocess.CompletedProcess(command, code, "pulled\n", "" if code == 0 else "connection reset by peer")


class FetchTest(unittest.TestCase):
    def setUp(self):
        self.sleeps = []

    def pull(self, runs):
        return fetch.pull("example/image:1", run=runs, sleep=self.sleeps.append, log=lambda *a, **k: None)

    def test_a_reset_pull_is_retried_with_growing_delays(self):
        runs = Runs(1, 1, 0)
        self.pull(runs)
        self.assertEqual([["docker", "pull", "example/image:1"]] * 3, runs.commands)
        self.assertEqual([fetch.FIRST_DELAY, 2 * fetch.FIRST_DELAY], self.sleeps)

    def test_the_last_failure_is_raised_after_the_bound(self):
        runs = Runs(*[1] * fetch.ATTEMPTS)
        with self.assertRaisesRegex(RuntimeError, "connection reset"):
            self.pull(runs)
        self.assertEqual(fetch.ATTEMPTS, len(runs.commands))

    def test_a_first_success_does_not_wait(self):
        self.pull(Runs(0))
        self.assertEqual([], self.sleeps)


if __name__ == "__main__":
    unittest.main()
