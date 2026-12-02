"""Artifact, binary and harness-record checks on fabricated evidence."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import checks_artifacts  # noqa: E402
import evidence  # noqa: E402
from evidence import canonical  # noqa: E402

TABLE = {row["id"]: row["fingerprint"] for row in json.loads((Path(__file__).parent / "primitives.json").read_text())}
PRIMITIVE = next(iter(TABLE))


def call(ident=PRIMITIVE, fingerprint=None):
    return {"args": {"actor": {"param": "actor"}}, "fingerprint": fingerprint or TABLE.get(ident, "0" * 64),
            "id": ident, "into": "", "kind": "primitive", "op": "call", "version": 1}


class Evidence(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        self.root = self.repo / "build/e2e/deterministic"
        self.world = self.root / "server/game/world"
        (self.world / "level.dat").parent.mkdir(parents=True)
        (self.world / "level.dat").write_bytes(b"x")
        (self.repo / "build/skillcheck").mkdir(parents=True)
        (self.repo / "build/skillcheck/ledger.jsonl").write_text(json.dumps(
            {"pass": "p", "id": "deterministic", "status": "PASS", "root": "build/e2e/deterministic"}) + "\n")
        self.body(call())

    def tearDown(self):
        self._tmp.cleanup()

    def body(self, *statements):
        ir = {"body": [*statements, {"op": "result", "value": {"bool": True}}], "capability": "c:x",
              "capabilityVersion": 1, "dependencies": [], "schema": 1}
        path = self.world / "data/cognitivecraft/skills/v1/bodies" / ("a" * 64 + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(canonical({"descriptor": {}, "ir": ir, "schema": 1, "spec": {}}))

    def outcome(self, route):
        return evidence.evaluate_route(evidence.Pass.load(self.repo, "p"), "u", "RG-001", route).outcome

    def test_ir_grammar(self):
        self.assertEqual("PASS", self.outcome("evidence ir-grammar"))
        self.body({"op": "repeat", "count": {"int": 2}, "body": [dict(call(), extra=1)]})
        self.assertEqual("FAIL", self.outcome("evidence ir-grammar"))
        self.body({"op": "result", "value": {"param": "a", "local": "b"}})
        self.assertEqual("FAIL", self.outcome("evidence ir-grammar"))

    def test_primitive_fingerprints(self):
        self.assertEqual("PASS", self.outcome("evidence primitive-fingerprints"))
        self.body(call(fingerprint="f" * 64))
        self.assertEqual("FAIL", self.outcome("evidence primitive-fingerprints"))
        self.body(call(ident="cognitivecraft:no_such_primitive"))
        self.assertEqual("FAIL", self.outcome("evidence primitive-fingerprints"))

    def test_jar_metadata(self):
        jar = self.repo / checks_artifacts.JAR
        jar.parent.mkdir(parents=True)
        with zipfile.ZipFile(jar, "w") as archive:
            archive.writestr("fabric.mod.json", json.dumps({"id": "ai_villages", "schemaVersion": 1}))
            archive.writestr("ai-villages.mixins.json", json.dumps({"required": True, "mixins": ["A", "B"]}))
        self.assertEqual("PASS", self.outcome('evidence jar-mod-json id="ai_villages",schemaVersion=1'))
        self.assertEqual("FAIL", self.outcome('evidence jar-mod-json id="other",schemaVersion=1'))
        self.assertEqual("PASS", self.outcome("evidence jar-mixins mixins,required=true B,A"))
        self.assertEqual("FAIL", self.outcome("evidence jar-mixins mixins,required=true A"))

    def test_client_events_and_supervisor_lines(self):
        events = self.root / "clients/PlayerA/events.jsonl"
        events.parent.mkdir(parents=True)
        events.write_text(json.dumps({"time": 1, "kind": "feedback", "player": "PlayerA", "data": {}}) + "\n")
        (self.root / "supervisor.jsonl").write_text("".join(json.dumps({"time": 1, "kind": k, "data": {}}) + "\n"
            for k in ("start", "stop", "container-runtime", "docker-images", "command", "family-start",
                      "family-result", "journey-own-kind")))
        self.assertEqual("PASS", self.outcome("evidence harness-events"))
        self.assertEqual("PASS", self.outcome("evidence harness-supervisor"))
        events.write_text(json.dumps({"time": 1, "kind": "invented", "player": "PlayerA", "data": {}}) + "\n")
        self.assertEqual("FAIL", self.outcome("evidence harness-events"))

    def test_certified_seed_is_checked_with_the_checkers_own_harness(self):
        """The evaluated tree may be a download holding build/ only, without the harness sources."""
        jar = self.repo / checks_artifacts.JAR
        jar.parent.mkdir(parents=True)
        with zipfile.ZipFile(jar, "w") as archive:
            archive.writestr("fabric.mod.json", "{}")
        digest = evidence.sha256(b"fabric.mod.json\0{}")  # runtime.semantic_jar of this archive
        seed = self.repo / "build/e2e-certified-seed"
        (seed / "game/world").mkdir(parents=True)
        (seed / "game/world/level.dat").write_bytes(b"w")
        (seed / "certificate.json").write_text(json.dumps(
            {"semanticJarSha256": digest, "files": [{"path": "world/level.dat", "sha256": evidence.sha256(b"w")}]}))
        harness = str(Path(checks_artifacts.__file__).resolve().parents[1])
        cached, sys.path[:] = sys.modules.pop("runtime", None), [p for p in sys.path if p != harness]
        try:
            self.assertEqual("PASS", self.outcome("evidence certified-seed"))
            (seed / "game/world/level.dat").write_bytes(b"changed")
            self.assertEqual("FAIL", self.outcome("evidence certified-seed"))
        finally:
            if cached is not None:
                sys.modules["runtime"] = cached

    def test_offline_uuid_matches_the_java_derivation(self):
        self.assertEqual("19cd25e7-f2a9-37b4-a3d6-8fffdb8aa5d1", checks_artifacts.offline_uuid("PlayerA"))

    def test_reason_constants_and_allowances(self):
        jobs = self.world / "data/cognitivecraft/jobs/v1"
        jobs.mkdir(parents=True)
        record = {"allowance": {"maxima": {"CALLS": 2, "REPAIRS": 0}}, "id": "j", "kind": "job", "reason": "CANCELLED"}
        payload = canonical(record) + "\n"
        header = {"records": 1, "revision": 1, "schema": 1, "sha256": evidence.sha256(payload.encode()), "world": "w"}
        (jobs / "state.jsonl").write_text(canonical(header) + "\n" + payload)
        self.assertEqual("PASS", self.outcome("evidence reason-constants CANCELLED,INTERRUPTED"))
        self.assertEqual("FAIL", self.outcome("evidence reason-constants INTERRUPTED"))
        self.assertEqual("PASS", self.outcome("evidence job-allowance small=CALLS:2 large=CALLS:9"))
        self.assertEqual("FAIL", self.outcome("evidence job-allowance large=CALLS:9"))

    def test_allowances_can_be_limited_to_one_capability(self):
        jobs = self.world / "data/cognitivecraft/jobs/v1"
        jobs.mkdir(parents=True)
        records = [{"allowance": {"maxima": {"CALLS": calls}}, "id": ident, "kind": "job",
                    "request": {"request": {"capability": capability}}}
                   for ident, capability, calls in (("a", "c:wheat", 2), ("b", "c:logs", 5))]
        payload = "".join(canonical(r) + "\n" for r in records)
        header = {"records": 2, "revision": 1, "schema": 1, "sha256": evidence.sha256(payload.encode()), "world": "w"}
        (jobs / "state.jsonl").write_text(canonical(header) + "\n" + payload)
        self.assertEqual("PASS", self.outcome("evidence job-allowance capability=c:wheat default=CALLS:2"))
        self.assertEqual("FAIL", self.outcome("evidence job-allowance default=CALLS:2"))
        self.assertEqual("NOT_RUN", self.outcome("evidence job-allowance capability=c:none default=CALLS:2"))


if __name__ == "__main__":
    unittest.main()
