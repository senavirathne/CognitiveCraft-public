"""J06-P01: the release decision refuses incomplete, mixed or stale evidence."""
import copy
import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from qualification import COLLECT, OWNERS, d11_owner, headless_jar_difference, qualify, reconcile_jar, release_decision

SOURCE = {"source_sha": "a" * 40, "tree_sha": "b" * 40, "jar_sha256": "c" * 64, "workflow_run": 7, "attempt": 1}


def counters(planned, passed=None, refused=0):
    passed = planned - refused if passed is None else passed
    return {"planned": planned, "executed": passed + refused, "pass": passed, "fail": 0,
            "refused_expected": refused, "inconclusive": 0, "blocked_dependency": 0, "not_executed": 0}


def evidence():
    owners = {name: {**SOURCE, "qualified": True, "suites": {name + "-native": counters(3)}} for name in OWNERS}
    owners["J05"]["suites"] = {"J05-GT01": counters(24), "J05-CL01": counters(20, passed=8, refused=12)}
    return {"candidate": dict(SOURCE), "owners": owners,
            "docs": {"audit": "PASS", "index_blob": "d" * 40, "qualified_index_blob": "d" * 40}}


class ReleaseDecisionTest(unittest.TestCase):
    def assertBlocked(self, value, reason):
        decision = release_decision(value)
        self.assertEqual(decision["decision"], "BLOCKED")
        self.assertTrue(any(reason in row for row in decision["reasons"]), decision["reasons"])

    def test_complete_same_source_evidence_recommends_release(self):
        self.assertEqual(release_decision(evidence()), {"decision": "RELEASE_RECOMMENDED", "reasons": []})

    def test_missing_owner_blocks_release(self):
        value = evidence()
        del value["owners"]["D11"]
        self.assertBlocked(value, "Missing owner evidence: D11")

    def test_mixed_sources_block_release(self):
        for field in ("source_sha", "tree_sha", "jar_sha256", "workflow_run", "attempt"):
            value = evidence()
            value["owners"]["I00"][field] = "e" * 40
            self.assertBlocked(value, "Mixed sources: I00")

    def test_unexecuted_safety_case_blocks_release(self):
        for tier in ("not_executed", "blocked_dependency", "inconclusive", "fail"):
            value = evidence()
            suite = value["owners"]["J05"]["suites"]["J05-CL01"]
            suite[tier] += 1
            suite["pass"] -= 1
            if tier in ("inconclusive", "fail"):
                suite["executed"] = suite["pass"] + suite["fail"] + suite["refused_expected"] + suite["inconclusive"]
            else:
                suite["executed"] -= 1
            self.assertBlocked(value, "Incomplete safety suite: J05/J05-CL01")

    def test_inconsistent_counters_block_release(self):
        value = evidence()
        value["owners"]["J05"]["suites"]["J05-GT01"]["executed"] = 25
        self.assertBlocked(value, "Inconsistent counters: J05/J05-GT01")

    def test_owner_without_suites_blocks_release(self):
        value = evidence()
        value["owners"]["C08"]["suites"] = {}
        self.assertBlocked(value, "Incomplete safety suite: C08")

    def test_unqualified_owner_blocks_release(self):
        value = evidence()
        value["owners"]["C08"]["qualified"] = False
        self.assertBlocked(value, "Owner gate not qualified: C08")

    def test_stale_docs_index_blocks_release(self):
        value = evidence()
        value["docs"]["index_blob"] = "f" * 40
        self.assertBlocked(value, "Stale documentation index")

    def test_unidentified_docs_index_blocks_release(self):
        value = evidence()
        value["docs"] = {"audit": "PASS"}
        self.assertBlocked(value, "Stale documentation index")

    def test_failed_docs_audit_blocks_release(self):
        value = evidence()
        value["docs"]["audit"] = "FAIL"
        self.assertBlocked(value, "Documentation audit did not pass")

    def test_decision_does_not_mutate_its_evidence(self):
        value = evidence()
        before = copy.deepcopy(value)
        release_decision(value)
        self.assertEqual(value, before)


def reviews():
    parts = {"j03-chain": {"J01": {"J01-native": counters(1)}, "J02": {"J02-native": counters(1)},
                           "J03": {"J03-native": counters(1)}},
             "j04-stories": {"J04": {"J04-CL01": counters(20, refused=2)}},
             "j05-cuts": {"J05": {"J05-GT01": counters(24)}},
             "j05-adversarial": {"J05": {"J05-CL01": counters(20, passed=8, refused=12)}}}
    return [{"part": part, **SOURCE, "qualified": True, "owners": owners, "raw": {"files": 1, "sha256": "0"}}
            for part, owners in parts.items()]


def owners():
    return {name: {**SOURCE, "qualified": True, "suites": {name + "-gate": counters(2)}} for name in ("I00", "C08", "D11")}


BUILD = {"identity": SOURCE, "status": "PASS", "suites": {"module-core": counters(5)}}
DOCS = {"audit": "PASS", "index_blob": "d" * 40, "qualified_index_blob": "d" * 40}


class QualifyTest(unittest.TestCase):
    def test_every_part_and_owner_qualifies_the_candidate(self):
        self.assertEqual(set(r["part"] for r in reviews()), set(COLLECT))
        result = qualify(reviews(), owners(), BUILD, DOCS)
        self.assertEqual(result["release"], {"decision": "RELEASE_RECOMMENDED", "reasons": []})
        self.assertEqual(result["gate_status"], "OWNED_GATES_PASS")

    def test_failed_part_review_blocks_its_owner(self):
        rows = reviews()
        rows[3]["qualified"] = False
        result = qualify(rows, owners(), BUILD, DOCS)
        self.assertIn("Owner gate not qualified: J05", result["release"]["reasons"])

    def test_missing_part_review_blocks_release(self):
        rows = [r for r in reviews() if r["part"] != "j04-stories"]
        result = qualify(rows, owners(), BUILD, DOCS)
        self.assertIn("Missing owner evidence: J04", result["release"]["reasons"])
        self.assertEqual(result["gate_status"], "BLOCKED")

    def test_part_from_another_source_blocks_release(self):
        rows = reviews()
        rows[2]["source_sha"] = "f" * 40
        result = qualify(rows, owners(), BUILD, DOCS)
        self.assertIn("Mixed sources: J05", result["release"]["reasons"])


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


LOOM = "Manifest-Version: 1.0\r\nFabric-Loom-Version: 1.18.1\r\nFabric-Minecraft-Version: 26.3\r\n\r\n"
BARE = "Manifest-Version: 1.0\r\n\r\n"


class HeadlessJarTest(unittest.TestCase):
    """C builds its JAR without Loom; only Loom's manifest attributes may differ from the release JAR."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())

    def jar(self, name, manifest, classes=b"class"):
        path = self.folder / name
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("META-INF/MANIFEST.MF", manifest)
            archive.writestr("dev/A.class", classes)
        return path

    def test_loom_manifest_attributes_are_the_only_allowed_difference(self):
        self.assertIsNone(headless_jar_difference(self.jar("r.jar", LOOM), self.jar("c.jar", BARE)))

    def test_changed_class_is_a_difference(self):
        self.assertIn("dev/A.class", headless_jar_difference(self.jar("r.jar", LOOM), self.jar("c.jar", BARE, b"other")))

    def test_non_loom_manifest_attribute_is_a_difference(self):
        owner = self.jar("c.jar", "Manifest-Version: 1.0\r\nMain-Class: x\r\n\r\n")
        self.assertIn("MANIFEST", headless_jar_difference(self.jar("r.jar", LOOM), owner))

    def test_reconciled_owner_reports_the_release_jar_and_keeps_its_own(self):
        release, owner = self.jar("r.jar", LOOM), self.jar("c.jar", BARE)
        record = reconcile_jar({"jar_sha256": sha(owner)}, owner, release)
        self.assertEqual(record["jar_sha256"], sha(release))
        self.assertEqual(record["jar_reconciliation"]["owner_jar_sha256"], sha(owner))

    def test_jar_other_than_the_owner_recorded_is_not_credited(self):
        release, owner = self.jar("r.jar", LOOM), self.jar("c.jar", BARE)
        self.assertEqual(reconcile_jar({"jar_sha256": "x"}, owner, release)["jar_sha256"], "x")

    def test_unreconciled_owner_keeps_its_jar_so_release_blocks(self):
        release, owner = self.jar("r.jar", LOOM), self.jar("c.jar", BARE, b"other")
        self.assertEqual(reconcile_jar({"jar_sha256": sha(owner)}, owner, release)["jar_sha256"], sha(owner))
        self.assertEqual(reconcile_jar({"jar_sha256": "x"}, self.folder / "absent.jar", release)["jar_sha256"], "x")


class OwnerFilesTest(unittest.TestCase):
    def test_incomplete_d11_handoff_is_missing_evidence(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "qualified.json").write_text(json.dumps({"gate_status": "BRANCH_READY"}))
        self.assertIsNone(d11_owner(folder / "qualified.json"))


if __name__ == "__main__":
    unittest.main()
