"""The frozen J02 baseline predates the storage admission window (J06 failure analysis, class 6)."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_j03  # noqa: E402

REFUSAL = '{"message":"Storage metadata is read-only: RETENTION_ADMISSION_DENIED"}\n'


class BaselineAdmissionTest(unittest.TestCase):
    def collect(self, mode, outcomes):
        root = Path(tempfile.mkdtemp())
        calls = []

        def client(attempt_root, log):
            event, failed = outcomes[len(calls)]
            calls.append(attempt_root)
            (attempt_root / "clients/PlayerA").mkdir(parents=True)
            (attempt_root / "clients/PlayerA/events.jsonl").write_text(event)
            log.write_text("client log")
            return failed

        return run_j03.collect(root, mode, client), calls, root

    def test_a_baseline_admission_refusal_is_retried_once(self):
        failed, calls, root = self.collect("baseline", [(REFUSAL, True), ("{}\n", False)])
        self.assertFalse(failed)
        self.assertEqual(2, len(calls))
        self.assertIn("RETENTION_ADMISSION_DENIED",
                      (root / "client-baseline-admission-refused/clients/PlayerA/events.jsonl").read_text())
        self.assertTrue((root / "client-baseline-admission-refused.log").is_file())

    def test_a_second_refusal_is_final(self):
        failed, calls, _ = self.collect("baseline", [(REFUSAL, True), (REFUSAL, True)])
        self.assertTrue(failed)
        self.assertEqual(2, len(calls))

    def test_any_other_baseline_failure_is_final(self):
        failed, calls, _ = self.collect("baseline", [("{}\n", True)])
        self.assertTrue(failed)
        self.assertEqual(1, len(calls))

    def test_the_candidate_is_never_retried(self):
        failed, calls, _ = self.collect("candidate", [(REFUSAL, True)])
        self.assertTrue(failed)
        self.assertEqual(1, len(calls))


if __name__ == "__main__":
    unittest.main()
