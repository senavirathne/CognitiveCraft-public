"""Behaviour of the phase runner, with harmless commands instead of Minecraft."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import phases  # noqa: E402
from phases import Step  # noqa: E402

PY = sys.executable


def ok(*args: str) -> tuple[str, ...]:
    return (PY, "-c", "import sys; sys.exit(0)", *args)


def fails() -> tuple[str, ...]:
    return (PY, "-c", "import sys; sys.exit(3)")


class Runner(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.ledger = self.dir / "ledger.jsonl"
        self.cleanups = 0
        self.now = 0.0
        self.cleanup_advances = 0.0

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def cleanup(self) -> None:
        self.cleanups += 1
        self.now += self.cleanup_advances

    def run_steps(self, steps, budget=600.0, resume=False, fake_clock=False):
        return phases.run_steps(steps, ledger=self.ledger, logs=self.dir / "logs", pass_id="t",
                                budget_minutes=budget, resume=resume, cwd=self.dir, cleanup=self.cleanup,
                                clock=(lambda: self.now) if fake_clock else None)

    def entries(self) -> list[dict]:
        return [json.loads(line) for line in self.ledger.read_text().splitlines()]

    def test_select_keeps_priority_order_and_filters(self):
        steps = [Step("P1", "a", 1, 1, (ok(),)), Step("P2", "b", 1, 1, (ok(),)), Step("P1", "c", 1, 1, (ok(),))]
        self.assertEqual(["a", "c"], [s.id for s in phases.select(steps, phases=["P1"])])
        self.assertEqual(["b", "c"], [s.id for s in phases.select(steps, only=["c", "b"])])

    def test_exit_codes_become_pass_or_fail(self):
        self.run_steps([Step("P1", "good", 1, 1, (ok(), ok())), Step("P1", "bad", 1, 1, (ok(), fails(), ok()))])
        rows = {row["id"]: row for row in self.entries()}
        self.assertEqual("PASS", rows["good"]["status"])
        self.assertEqual(("FAIL", 3), (rows["bad"]["status"], rows["bad"]["exit"]))
        self.assertEqual("t", rows["bad"]["pass"])

    def test_every_command_runs_even_after_a_failure(self):
        marker = self.dir / "ran"
        self.run_steps([Step("P1", "s", 1, 1, (fails(), (PY, "-c", f"open({str(marker)!r}, 'w')")))])
        self.assertTrue(marker.exists())

    def test_time_guard_skips_a_step_that_no_longer_fits(self):
        marker = self.dir / "ran"
        steps = [Step("P1", "first", 5, 10, (ok(),)),
                 Step("P1", "long", 30, 60, ((PY, "-c", f"open({str(marker)!r}, 'w')"),))]
        self.cleanup_advances = 25 * 60  # 25 minutes pass while 'first' is prepared
        self.run_steps(steps, budget=40.0, fake_clock=True)
        rows = {row["id"]: row for row in self.entries()}
        self.assertEqual("PASS", rows["first"]["status"])
        self.assertEqual("NOT_RUN", rows["long"]["status"])
        self.assertIn("time guard", rows["long"]["reason"])
        self.assertFalse(marker.exists())

    def test_condition_can_skip_a_step(self):
        self.run_steps([Step("P1", "replay", 1, 1, (ok(),), when=lambda: False)])
        self.assertEqual(("NOT_RUN", "condition not met"), (self.entries()[0]["status"], self.entries()[0]["reason"]))

    def test_timeout_is_recorded(self):
        self.run_steps([Step("P1", "slow", 1, 0.02, ((PY, "-c", "import time; time.sleep(30)"),))])
        self.assertEqual("TIMEOUT", self.entries()[0]["status"])

    def test_resume_skips_recorded_steps_but_retries_not_run(self):
        self.run_steps([Step("P1", "done", 1, 1, (ok(),)), Step("P1", "later", 1, 1, (ok(),), when=lambda: False)])
        self.run_steps([Step("P1", "done", 1, 1, (fails(),)), Step("P1", "later", 1, 1, (ok(),))], resume=True)
        rows = [(row["id"], row["status"]) for row in self.entries()]
        self.assertEqual([("done", "PASS"), ("later", "NOT_RUN"), ("later", "PASS")], rows)

    def test_evidence_root_is_cleared_and_leftovers_removed_before_a_step(self):
        root = self.dir / "build/e2e/x"
        root.mkdir(parents=True)
        (root / "stale.txt").write_text("old")
        self.run_steps([Step("P1", "x", 1, 1, (ok(),), root="build/e2e/x")])
        self.assertFalse((root / "stale.txt").exists())
        self.assertEqual(1, self.cleanups)

    def test_each_step_sees_the_pass_it_belongs_to(self):
        marker = self.dir / "pass.txt"
        write = f"import os; open({str(marker)!r}, 'w').write(os.environ['SKILLCHECK_PASS'])"
        self.run_steps([Step("P7", "evidence", 1, 1, ((PY, "-c", write),))])
        self.assertEqual("t", marker.read_text())

    def test_output_goes_to_one_log_per_step(self):
        self.run_steps([Step("P1", "talk", 1, 1, ((PY, "-c", "print('hello from step')"),))])
        self.assertIn("hello from step", (self.dir / "logs/talk.log").read_text())


class Catalog(unittest.TestCase):
    def test_step_ids_are_unique_and_phases_ordered(self):
        ids = [step.id for step in phases.STEPS]
        self.assertEqual(len(ids), len(set(ids)))
        order = [step.phase for step in phases.STEPS]
        self.assertEqual(order, sorted(order))

    def test_every_rb_unit_runs_its_verifiers_around_the_scenario(self):
        ids = [step.id for step in phases.STEPS]
        for unit in ("rb001", "rb002", "rb003", "rb004", "rb005", "rb006a", "rb006b", "rb007", "rb008"):
            self.assertLess(ids.index(unit + "-identity"), ids.index(unit))
            self.assertLess(ids.index(unit), ids.index(unit + "-client"))


if __name__ == "__main__":
    unittest.main()
