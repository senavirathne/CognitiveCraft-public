"""Combining the main run (P3-P6) and the follow-up run (P1, P2) into one recorded pass."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import combine  # noqa: E402


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def run_tree(base: Path, rows: list[dict]) -> Path:
    build = base / "build"
    write(build / "skillcheck/ledger.jsonl", "".join(json.dumps(r) + "\n" for r in rows))
    for row in rows:
        write(base / row["root"] / "results.json", json.dumps({"from": base.name}))
        write(build / "skillcheck/logs" / f"{row['id']}.log", base.name)
    return build


def row(phase: str, ident: str, status: str = "PASS", pass_id: str = "final") -> dict:
    return {"pass": pass_id, "phase": phase, "id": ident, "status": status, "root": f"build/e2e/{ident}"}


class Merge(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.main = run_tree(tmp / "main", [row("P1", "acquire", "FAIL"), row("P3", "rb001"), row("P6", "oak", "NOT_RUN")])
        self.follow_up = run_tree(tmp / "follow", [row("P1", "acquire"), row("P2", "skill-live"),
                                                   row("P3", "rb001", pass_id="other")])
        write(self.follow_up / "e2e-certified-seed/certificate.json", "{}")
        self.out = tmp / "out/build"

    def tearDown(self):
        self._tmp.cleanup()

    def test_follow_up_supplies_p1_and_p2_and_the_main_run_the_later_phases(self):
        rows = combine.merge(self.main, 1, self.follow_up, 2, self.out, "final")
        self.assertEqual([(2, "acquire", "PASS"), (2, "skill-live", "PASS"), (1, "rb001", "PASS"), (1, "oak", "NOT_RUN")],
                         [(r["run"], r["id"], r["status"]) for r in rows])
        self.assertEqual(rows, [json.loads(l) for l in (self.out / "skillcheck/ledger.jsonl").read_text().splitlines()])
        self.assertEqual({"from": "follow"}, json.loads((self.out / "e2e/acquire/results.json").read_text()))
        self.assertEqual({"from": "main"}, json.loads((self.out / "e2e/rb001/results.json").read_text()))
        self.assertFalse((self.out / "e2e/oak").exists())
        self.assertTrue((self.out / "e2e-certified-seed/certificate.json").is_file())
        self.assertEqual(("main", "follow"), ((self.out / "skillcheck/logs/rb001.log").read_text(),
                                              (self.out / "skillcheck/logs/acquire.log").read_text()))
        for run in (1, 2):
            self.assertTrue((self.out / f"skillcheck/ledger-{run}.jsonl").is_file())


class RunnerOutcomes(unittest.TestCase):
    @staticmethod
    def report(*checks):
        return {"checks": [{"unit": "u", "id": ident, "route": route, "outcome": outcome, "observed": "seen",
                            "evidence": "e2e/x"} for ident, route, outcome in checks]}

    def test_checks_that_read_empty_directories_or_modes_take_the_runner_outcome(self):
        runner = self.report(("RG-001", "evidence staging-dirs skills/v1", "PASS"), ("RG-002", "family F", "FAIL"))
        local = self.report(("RG-001", "evidence staging-dirs skills/v1", "FAIL"), ("RG-002", "family F", "NOT_RUN"))
        combine.take_runner(local, runner, 7, "skillcheck/skill-verification-7.json")
        first, second = local["checks"]
        self.assertEqual(("PASS", "skillcheck/skill-verification-7.json"), (first["outcome"], first["evidence"]))
        self.assertIn("run 7", first["observed"])
        self.assertEqual("NOT_RUN", second["outcome"])

    def test_without_a_runner_report_those_checks_did_not_run(self):
        local = self.report(("RG-001", "evidence diagnostics-dir", "FAIL"), ("RG-002", "evidence store-dirs", "PASS"))
        combine.take_runner(local, None, 7, "skillcheck/skill-verification-7.json")
        self.assertEqual(["NOT_RUN", "PASS"], [c["outcome"] for c in local["checks"]])
        self.assertIn("run 7 has no runner evaluation", local["checks"][0]["observed"])

    def test_other_differences_between_runner_and_download_are_listed(self):
        runner = self.report(("RG-001", "evidence staging-dirs skills/v1", "PASS"), ("RG-002", "evidence store-dirs", "PASS"),
                             ("RG-003", "family F", "FAIL"))
        local = self.report(("RG-001", "evidence staging-dirs skills/v1", "FAIL"), ("RG-002", "evidence store-dirs", "FAIL"),
                            ("RG-003", "family F", "NOT_RUN"))
        self.assertEqual(["u/RG-002: runner PASS, downloaded FAIL"], combine.unexplained(runner, local))


if __name__ == "__main__":
    unittest.main()
