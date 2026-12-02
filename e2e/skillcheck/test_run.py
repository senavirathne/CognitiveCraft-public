"""The live runner's bookkeeping, with a stand-in for the harness."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import run  # noqa: E402


class FakeHarness:
    def __init__(self, root: Path):
        self.root, self.family, self.screenshots, self.booted, self.events = root, "startup", [], set(), []
        self.finished = False

    def event(self, kind, data):
        self.events.append((kind, data))

    def finish(self):
        self.finished = True


class Runner(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.h = FakeHarness(Path(self._tmp.name))

    def tearDown(self):
        self._tmp.cleanup()

    def results(self):
        return json.loads((self.h.root / "results.json").read_text())

    def test_checks_are_kept_when_a_family_stops_part_way(self):
        def partial(h, checks):
            checks.expect("unit/RG-001", True, "first")
            checks.expect("unit/RG-002", False, "second")
            raise RuntimeError("world broke")

        def clean(h, checks):
            checks.expect("other/RG-001", True, "fine")

        ok = run.run_families(self.h, {"SKILL-A": partial, "SKILL-B": clean})
        rows = {r["id"]: r for r in self.results()["results"]}
        self.assertFalse(ok)
        self.assertEqual("skillcheck", self.results()["profile"])
        self.assertEqual("FAIL", rows["SKILL-A"]["status"])
        self.assertIn("world broke", rows["SKILL-A"]["reason"])
        self.assertEqual({"unit/RG-001": {"status": "PASS", "observed": "first"},
                          "unit/RG-002": {"status": "FAIL", "observed": "second"}}, rows["SKILL-A"]["evidence"]["checks"])
        self.assertEqual("PASS", rows["SKILL-B"]["status"])
        self.assertTrue(self.h.finished)
        self.assertTrue((self.h.root / "junit.xml").exists())

    def test_a_family_the_harness_could_not_set_up_is_blocked_not_failed(self):
        class Blocked(RuntimeError):
            pass

        def needs_world(h, checks):
            raise Blocked("no certified world")

        self.assertFalse(run.run_families(self.h, {"SKILL-A": needs_world}, blocked=(Blocked,)))
        row = self.results()["results"][0]
        self.assertEqual(("BLOCKED_BY_TEST_INFRASTRUCTURE", "no certified world"), (row["status"], row["reason"]))

    def test_a_failed_check_fails_its_family_without_stopping_it(self):
        def soft(h, checks):
            checks.expect("unit/RG-001", False, "no")
            checks.expect("unit/RG-002", True, "yes")

        self.assertFalse(run.run_families(self.h, {"SKILL-A": soft}))
        row = self.results()["results"][0]
        self.assertEqual(("FAIL", "failed checks: unit/RG-001"), (row["status"], row["reason"]))
        self.assertEqual("PASS", row["evidence"]["checks"]["unit/RG-002"]["status"])


if __name__ == "__main__":
    unittest.main()
