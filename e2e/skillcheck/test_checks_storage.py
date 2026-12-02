"""Storage checks on a small fabricated world save."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import checks_storage  # noqa: E402,F401  (registers the checks)
import evidence  # noqa: E402
from evidence import canonical  # noqa: E402


def jsonl(header: dict, records: list[dict]) -> bytes:
    payload = "".join(canonical(r) + "\n" for r in records).encode()
    head = dict(header, sha256=hashlib.sha256(payload).hexdigest())
    return (canonical(head) + "\n").encode() + payload


def with_checksum(value: dict) -> bytes:
    return canonical(dict(value, checksum=hashlib.sha256(canonical(value).encode()).hexdigest())).encode()


class World(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        root = self.repo / "build/e2e/deterministic"
        self.world = root / "server/game/world"
        (self.world / "level.dat").parent.mkdir(parents=True)
        (self.world / "level.dat").write_bytes(b"x")
        self.data = self.world / "data/cognitivecraft"
        self.put("jobs/v1/writer.lock", b"")
        self.put("jobs/v1/state.jsonl", jsonl({"records": 1, "revision": 2, "schema": 1, "world": "w"}, [{"a": 1}]))
        self.put("jobs/v1/state.prev.jsonl", jsonl({"records": 0, "revision": 1, "schema": 1, "world": "w"}, []))
        self.put("citizens/v1/writer.lock", b"")
        self.put("citizens/v1/state.json", canonical({"citizens": [], "schema": 1}).encode())
        self.put("evidence/v1/writer.lock", b"")
        self.put("evidence/v1/state.json", with_checksum({"recent": [], "schema": 1}))
        body = canonical({"body": 1}).encode()
        self.identity = "ab" * 32  # the artifact's identity digest names the body file
        self.put("skills/v1/.writer.lock", b"")
        self.put(f"skills/v1/bodies/{self.identity}.json", body)
        self.put("skills/v1/manifest.json", with_checksum({"entries": [
            {"bodyBytes": len(body), "bodySha256": hashlib.sha256(body).hexdigest(),
             "ref": {"capability": "c", "sha256": self.identity, "version": 1}}], "schema": 1}))
        (self.data / "skills/v1/staging").mkdir()
        (self.data / "skills/v1/quarantine").mkdir()
        self.put("cache/retrieval/v1/metadata.bin", b"\x00\x01")
        self.put("bootstrap/v1/writer.lock", b"")
        self.put("bootstrap/v1/state.json", canonical({"revision": 3, "runs": []}).encode())
        self.put("bootstrap/v1/state.prev.json", canonical({"revision": 2, "runs": []}).encode())
        self.put("bootstrap/v1/state.legacy-v1.json", b'{"legacy": true}')
        ledger = {"pass": "p", "id": "deterministic", "status": "PASS", "root": "build/e2e/deterministic"}
        (self.repo / "build/skillcheck").mkdir(parents=True)
        (self.repo / "build/skillcheck/ledger.jsonl").write_text(json.dumps(ledger) + "\n")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def put(self, rel: str, data: bytes) -> None:
        path = self.data / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def run_check(self, route: str) -> evidence.Result:
        return evidence.evaluate_route(evidence.Pass.load(self.repo, "p"), "u", "RG-001", route)

    def outcome(self, route: str) -> str:
        return self.run_check(route).outcome

    def test_script_run_uses_the_registered_checks(self):
        import subprocess
        catalog = self.repo / "catalog.json"
        catalog.write_text(json.dumps({"units": [{"unit": "durable-store", "checks": [
            {"id": "RG-001", "verifies": ["R-021"], "route": "evidence store-dirs"}]}]}))
        out = self.repo / "verification.json"
        subprocess.run([sys.executable, str(Path(evidence.__file__)), "--repo", str(self.repo), "--pass-id", "p",
                        "--catalog", str(catalog), "--out", str(out)], check=True, capture_output=True)
        self.assertEqual("PASS", json.loads(out.read_text())["checks"][0]["outcome"])

    def test_script_takes_the_pass_from_the_phase_runner(self):
        import os
        import subprocess
        catalog = self.repo / "catalog.json"
        catalog.write_text(json.dumps({"units": [{"unit": "durable-store", "checks": [
            {"id": "RG-001", "verifies": ["R-021"], "route": "evidence store-dirs"}]}]}))
        out = self.repo / "verification.json"
        subprocess.run([sys.executable, str(Path(evidence.__file__)), "--repo", str(self.repo),
                        "--catalog", str(catalog), "--out", str(out)], check=True, capture_output=True,
                       env={**os.environ, "SKILLCHECK_PASS": "p"})
        self.assertEqual(("p", "PASS"), (json.loads(out.read_text())["pass"],
                                         json.loads(out.read_text())["checks"][0]["outcome"]))

    def test_registered_directories_only(self):
        self.assertEqual("PASS", self.outcome("evidence store-dirs"))
        self.put("surprise/v1/x.json", b"{}")
        self.assertEqual("FAIL", self.outcome("evidence store-dirs"))

    def test_store_files_follow_the_registry_row(self):
        for directory in ("jobs/v1", "citizens/v1", "skills/v1", "cache/retrieval/v1", "bootstrap/v1"):
            self.assertEqual("PASS", self.outcome(f"evidence store-files {directory}"), directory)
        self.put("jobs/v1/notes.txt", b"hello")
        self.assertEqual("FAIL", self.outcome("evidence store-files jobs/v1"))

    def test_all_registered_directories_at_once(self):
        self.assertEqual("PASS", self.outcome("evidence store-files all"))
        self.put("jobs/v1/notes.txt", b"hello")
        self.assertEqual("FAIL", self.outcome("evidence store-files all"))

    def test_lock_must_exist_and_stay_empty(self):
        self.put("citizens/v1/writer.lock", b"pid")
        self.assertEqual("FAIL", self.outcome("evidence store-files citizens/v1"))

    def test_store_absent_from_every_save_is_not_run(self):
        self.assertEqual("NOT_RUN", self.outcome("evidence store-files mandates/v1"))

    def test_staging_layout_directories(self):
        self.assertEqual("PASS", self.outcome("evidence staging-dirs skills/v1"))
        (self.data / "skills/v1/quarantine").rmdir()
        self.assertEqual("FAIL", self.outcome("evidence staging-dirs skills/v1"))

    def test_jsonl_envelope_digest_members_and_canonical_lines(self):
        self.assertEqual("PASS", self.outcome("evidence jsonl-envelope jobs/v1 records,revision,schema,sha256,world"))
        self.assertEqual("FAIL", self.outcome("evidence jsonl-envelope jobs/v1 records,revision,schema,sha256"))
        text = (self.data / "jobs/v1/state.jsonl").read_text().replace('{"a":1}', '{"a":2}')
        (self.data / "jobs/v1/state.jsonl").write_text(text)
        self.assertEqual("FAIL", self.outcome("evidence jsonl-envelope jobs/v1 records,revision,schema,sha256,world"))

    def test_record_members_with_optional_ones(self):
        self.assertEqual("PASS", self.outcome("evidence record-members jobs/v1 a"))
        self.assertEqual("PASS", self.outcome("evidence record-members jobs/v1 a,b?"))
        self.assertEqual("FAIL", self.outcome("evidence record-members jobs/v1 a,b"))
        self.assertEqual("FAIL", self.outcome("evidence record-members jobs/v1 b?"))

    def test_item_members_inside_a_json_file(self):
        self.put("evidence/v1/state.json", with_checksum({"recent": [{"at": 1, "key": {}}], "schema": 1}))
        self.assertEqual("PASS", self.outcome("evidence item-members evidence/v1/state.json recent at,key"))
        self.assertEqual("FAIL", self.outcome("evidence item-members evidence/v1/state.json recent at"))
        self.assertEqual("NOT_RUN", self.outcome("evidence item-members citizens/v1/state.json citizens id"))

    def test_leases_from_an_earlier_epoch_are_never_active(self):
        self.assertEqual("NOT_RUN", self.outcome("evidence lease-epochs"))
        header = {"epoch": "e2", "generation": 2, "records": 2, "revision": 4, "schema": 1, "world": "w"}
        old = {"epoch": "e1", "id": "a", "state": "INTERRUPTED"}
        self.put("leases/v1/writer.lock", b"")
        self.put("leases/v1/state.jsonl", jsonl(header, [old, {"epoch": "e2", "id": "b", "state": "ACTIVE"}]))
        self.assertEqual("PASS", self.outcome("evidence lease-epochs"))
        self.put("leases/v1/state.jsonl", jsonl(header, [dict(old, state="ACTIVE")]))
        self.assertEqual("FAIL", self.outcome("evidence lease-epochs"))

    def test_member_value_tokens(self):
        self.assertEqual("PASS", self.outcome("evidence canonical-object citizens/v1/state.json citizens,schema=1"))
        self.assertEqual("FAIL", self.outcome("evidence canonical-object citizens/v1/state.json citizens,schema=2"))

    def test_item_members_on_a_nested_object(self):
        self.put("citizens/v1/state.json", canonical({"citizens": [], "receipt": {"n": 1}, "schema": 1}).encode())
        self.assertEqual("PASS", self.outcome("evidence item-members citizens/v1/state.json receipt n"))

    def test_kind_values(self):
        self.put("jobs/v1/state.jsonl", jsonl({"records": 2, "revision": 2, "schema": 1, "world": "w"},
                 [{"kind": "grant", "value": {"a": 1}}, {"kind": "other", "value": {"z": 1}}]))
        self.assertEqual("PASS", self.outcome("evidence kind-values jobs/v1 grant a"))
        self.assertEqual("FAIL", self.outcome("evidence kind-values jobs/v1 grant b"))
        self.assertEqual("NOT_RUN", self.outcome("evidence kind-values jobs/v1 practice a"))

    def test_record_items(self):
        self.put("jobs/v1/state.jsonl", jsonl({"records": 1, "revision": 2, "schema": 1, "world": "w"},
                 [{"attempts": [{"id": 1}, {"id": 2, "terminal": "x"}], "kind": "job"}]))
        self.assertEqual("PASS", self.outcome("evidence record-items jobs/v1 attempts id,terminal?"))
        self.assertEqual("FAIL", self.outcome("evidence record-items jobs/v1 attempts id"))

    def test_body_files(self):
        self.assertEqual("PASS", self.outcome("evidence body-files skills/v1/bodies body"))
        self.assertEqual("FAIL", self.outcome("evidence body-files skills/v1/bodies schema"))

    def test_canonical_stores(self):
        self.assertEqual("PASS", self.outcome("evidence canonical-stores"))
        self.put("citizens/v1/state.json", b'{"schema": 1}')
        self.assertEqual("FAIL", self.outcome("evidence canonical-stores"))

    def test_retrieval_cache_format(self):
        import struct, uuid as uuidlib
        world = uuidlib.UUID("2cd115d6-b349-49b1-bfff-e2722f285c88")
        body = b"CCRI" + struct.pack(">i", 1) + world.bytes + b"rest"
        self.put("cache/retrieval/v1/metadata.bin", body + hashlib.sha256(body).digest())
        self.put("jobs/v1/state.jsonl", jsonl({"records": 0, "revision": 1, "schema": 1, "world": str(world)}, []))
        self.assertEqual("PASS", self.outcome("evidence retrieval-cache"))
        self.put("cache/retrieval/v1/metadata.bin", body + b"\0" * 32)
        self.assertEqual("FAIL", self.outcome("evidence retrieval-cache"))

    def test_private_diagnostics_directory(self):
        self.assertEqual("NOT_RUN", self.outcome("evidence diagnostics-dir"))
        base = self.data / "diagnostics/primitive/v1"
        base.mkdir(parents=True)
        for path in (self.data / "diagnostics", self.data / "diagnostics/primitive", base):
            path.chmod(0o700)
        (base / "writer.lock").write_bytes(b""); (base / "salt.bin").write_bytes(b"s" * 32)
        for f in base.iterdir():
            f.chmod(0o600)
        self.assertEqual("PASS", self.outcome("evidence diagnostics-dir"))
        (base / "salt.bin").write_bytes(b"s" * 31)
        self.assertEqual("FAIL", self.outcome("evidence diagnostics-dir"))
        (base / "salt.bin").write_bytes(b"s" * 32); base.chmod(0o755)
        self.assertEqual("FAIL", self.outcome("evidence diagnostics-dir"))

    def test_blueprint_bodies_hash_to_their_names(self):
        body = canonical({"schema": 1}).encode()
        name = hashlib.sha256(body).hexdigest()
        self.put("blueprints/v1/writer.lock", b"")
        self.put(f"blueprints/v1/{name}.body.json", body)
        self.put("blueprints/v1/manifest.jsonl", jsonl({"records": 1, "revision": 1, "schema": 1, "world": "w"},
                                                       [{"ref": name}]))
        self.assertEqual("PASS", self.outcome("evidence blueprint-bodies"))
        self.put(f"blueprints/v1/{name}.body.json", b'{"schema":2}')
        self.assertEqual("FAIL", self.outcome("evidence blueprint-bodies"))

    def test_legacy_state_file(self):
        self.assertEqual("NOT_RUN", self.outcome("evidence legacy-state"))
        legacy = self.world / "data/ai-villages"
        legacy.mkdir(parents=True)
        value = {"schemaVersion": 1, "agents": {}, "skills": {}, "usage": {}, "villageMemory": []}
        (legacy / "state.json").write_text(json.dumps(value, indent=2))
        self.assertEqual("PASS", self.outcome("evidence legacy-state"))
        (legacy / "state.json.tmp").write_text("{}")
        self.assertEqual("FAIL", self.outcome("evidence legacy-state"))
        (legacy / "state.json.tmp").unlink()
        (legacy / "state.json").write_text(json.dumps(value, separators=(",", ":")))
        self.assertEqual("FAIL", self.outcome("evidence legacy-state"))

    def test_checksum_envelope(self):
        self.assertEqual("PASS", self.outcome("evidence checksum-envelope evidence/v1/state.json checksum,recent,schema"))
        self.put("evidence/v1/state.json", canonical({"checksum": "0" * 64, "recent": [], "schema": 1}).encode())
        self.assertEqual("FAIL", self.outcome("evidence checksum-envelope evidence/v1/state.json checksum,recent,schema"))

    def test_canonical_object_members(self):
        self.assertEqual("PASS", self.outcome("evidence canonical-object citizens/v1/state.json citizens,schema"))
        self.put("citizens/v1/state.json", b'{"schema": 1, "citizens": []}')
        self.assertEqual("FAIL", self.outcome("evidence canonical-object citizens/v1/state.json citizens,schema"))

    def test_backup_is_an_earlier_snapshot(self):
        self.assertEqual("PASS", self.outcome("evidence backup-earlier jobs/v1/state.jsonl header.revision"))
        self.assertEqual("PASS", self.outcome("evidence backup-earlier bootstrap/v1/state.json revision"))
        self.put("bootstrap/v1/state.prev.json", canonical({"revision": 9, "runs": []}).encode())
        self.assertEqual("FAIL", self.outcome("evidence backup-earlier bootstrap/v1/state.json revision"))

    def test_backup_pairs_can_be_listed(self):
        route = "evidence backup-earlier jobs/v1/state.jsonl:header.revision,bootstrap/v1/state.json:revision"
        self.assertEqual("PASS", self.outcome(route))

    def test_manifest_entries_name_their_body_and_its_digest(self):
        self.assertEqual("PASS", self.outcome("evidence skill-bodies"))
        self.put(f"skills/v1/bodies/{self.identity}.json", b'{"body":2}')
        self.assertEqual("FAIL", self.outcome("evidence skill-bodies"))
        (self.data / f"skills/v1/bodies/{self.identity}.json").unlink()
        self.assertEqual("FAIL", self.outcome("evidence skill-bodies"))

    def test_archive_present_after_a_migration(self):
        self.assertEqual("PASS", self.outcome("evidence archive bootstrap/v1/state.legacy-v1.json"))
        self.assertEqual("NOT_RUN", self.outcome("evidence archive citizens/v1/state.legacy-v1.json"))


if __name__ == "__main__":
    unittest.main()
