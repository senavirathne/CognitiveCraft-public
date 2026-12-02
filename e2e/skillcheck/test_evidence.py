"""Behaviour of the evidence checker on small recorded passes."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import evidence  # noqa: E402
from evidence import Result  # noqa: E402


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class Recorded(unittest.TestCase):
    """A pass with one suite root and one skill live root under a temporary build directory."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        self.build = self.repo / "build"
        ledger = [
            {"pass": "p", "id": "deterministic", "status": "FAIL", "root": "build/e2e/deterministic"},
            {"pass": "p", "id": "skill-live", "status": "PASS", "root": "build/e2e/skillcheck"},
            {"pass": "p", "id": "rb001", "status": "NOT_RUN", "root": "build/e2e/rb001"},
            {"pass": "other", "id": "smoke", "status": "PASS", "root": "build/e2e/acceptance-smoke"},
        ]
        write(self.build / "skillcheck/ledger.jsonl", "".join(json.dumps(r) + "\n" for r in ledger))
        write(self.build / "e2e/deterministic/results.json", json.dumps({"profile": "deterministic", "results": [
            {"id": "E2E-CMD-001", "status": "PASS", "evidence": {"normalNodes": ["ask", "name"], "flag": True}},
            {"id": "E2E-LEASE-001", "status": "FAIL", "reason": "lease lost"},
            {"id": "E2E-AI-001", "status": "NOT_EXECUTED"}]}))
        write(self.build / "e2e/skillcheck/results.json", json.dumps({"profile": "skillcheck", "results": [
            {"id": "SKILL-COMMANDS", "status": "FAIL", "evidence": {"checks": {
                "kernel-commands/RG-001": {"status": "PASS", "observed": "catalog=[]"},
                "kernel-commands/RG-002": {"status": "FAIL", "observed": "Name: AUTHORITY_DENIED"}}}}]}))
        self.view = evidence.Pass.load(self.repo, "p")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def route(self, route: str, unit: str = "kernel-commands", check: str = "RG-001") -> Result:
        return evidence.evaluate_route(self.view, unit, check, route)

    def test_pass_view_uses_only_roots_that_ran_in_the_pass(self):
        self.assertEqual(["e2e/deterministic", "e2e/skillcheck"], [self.view.rel(r) for r in self.view.roots()])

    def test_family_route_follows_the_family_status(self):
        self.assertEqual("PASS", self.route("family E2E-CMD-001").outcome)
        failed = self.route("family E2E-LEASE-001")
        self.assertEqual(("FAIL", "e2e/deterministic/results.json"), (failed.outcome, failed.evidence))
        self.assertIn("lease lost", failed.observed)
        self.assertEqual("NOT_RUN", self.route("family E2E-AI-001").outcome)
        self.assertEqual("NOT_RUN", self.route("family GP-RB-01").outcome)

    def test_a_family_blocked_by_test_infrastructure_did_not_run(self):
        write(self.build / "e2e/deterministic/blocked/results.json", json.dumps({"profile": "nlu", "results": [
            {"id": "E2E-NLU-001", "status": "BLOCKED_BY_TEST_INFRASTRUCTURE", "reason": "no certified world"},
            {"id": "E2E-CMD-001", "status": "BLOCKED_BY_TEST_INFRASTRUCTURE", "reason": "no certified world"}]}))
        self.view = evidence.Pass.load(self.repo, "p")
        blocked = self.route("family E2E-NLU-001")
        self.assertEqual(("NOT_RUN", "e2e/deterministic/blocked/results.json"), (blocked.outcome, blocked.evidence))
        self.assertIn("no certified world", blocked.observed)
        executed = self.route("family E2E-CMD-001")
        self.assertEqual(("PASS", "e2e/deterministic/results.json"), (executed.outcome, executed.evidence))

    def test_family_route_can_require_an_evidence_member(self):
        self.assertEqual("PASS", self.route("family E2E-CMD-001 flag").outcome)
        self.assertEqual("PASS", self.route("family E2E-CMD-001 normalNodes").outcome)
        missing = self.route("family E2E-CMD-001 absent.member")
        self.assertEqual("FAIL", missing.outcome)

    def test_live_route_reads_the_check_inside_the_live_family(self):
        self.assertEqual(("PASS", "catalog=[]"), (self.route("live SKILL-COMMANDS").outcome,
                                                   self.route("live SKILL-COMMANDS").observed))
        self.assertEqual("FAIL", self.route("live SKILL-COMMANDS", check="RG-002").outcome)
        self.assertEqual("NOT_RUN", self.route("live SKILL-COMMANDS", check="RG-003").outcome)
        self.assertEqual("NOT_RUN", self.route("live SKILL-OTHER").outcome)

    def test_evidence_route_calls_the_registered_check(self):
        evidence.REGISTRY["always"] = lambda view, *args: Result("PASS", " ".join(args))
        self.assertEqual(("PASS", "a b"), (self.route("evidence always a b").outcome,
                                           self.route("evidence always a b").observed))
        self.assertEqual("ERROR", self.route("evidence nonexistent").outcome)

    def test_a_check_that_raises_is_an_error_not_a_failure(self):
        def broken(view):
            raise KeyError("x")
        evidence.REGISTRY["broken"] = broken
        result = self.route("evidence broken")
        self.assertEqual("ERROR", result.outcome)
        self.assertIn("KeyError", result.observed)

    def test_verification_lists_every_catalog_check(self):
        catalog = {"units": [{"unit": "kernel-commands", "checks": [
            {"id": "RG-001", "verifies": ["R-001"], "route": "live SKILL-COMMANDS"},
            {"id": "RG-002", "verifies": ["R-002"], "route": "family E2E-LEASE-001"}]}]}
        report = evidence.verify(catalog, self.view)
        self.assertEqual([("kernel-commands", "RG-001", "PASS"), ("kernel-commands", "RG-002", "FAIL")],
                         [(c["unit"], c["id"], c["outcome"]) for c in report["checks"]])
        self.assertEqual("p", report["pass"])
        self.assertEqual({"commit": None, "binarySha256": None}, report["reference"])


class CanonicalJson(unittest.TestCase):
    def test_spec_vector(self):
        value = {"schema": 1, "items": [1, 2], "revision": 3}
        self.assertEqual('{"items":[1,2],"revision":3,"schema":1}', evidence.canonical(value))

    def test_strict_parse_rejects_what_the_value_model_excludes(self):
        for text in ('{"a":null}', '{"a":1.5}', '{"a":1,"a":2}', '{"a":1e3}'):
            with self.assertRaises(ValueError, msg=text):
                evidence.strict(text)
        self.assertEqual({"a": [True, -3]}, evidence.strict('{"a":[true,-3]}'))

    def test_members_sort_by_utf16_code_units(self):
        self.assertEqual('{"\U0001f600":1,"｡":2}', evidence.canonical({"｡": 2, "\U0001f600": 1}))


if __name__ == "__main__":
    unittest.main()
