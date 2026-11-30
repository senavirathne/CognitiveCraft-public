"""Run D's untouched native assertions against the J01 replay and both baseline measurements."""
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "parallel_d"))
from adapters_oracle import verify as verify_adapters
from acl_oracle import verify as verify_acl
from common import no_duplicates, read, require, sha
from native_nbt import saved_entities
from native_oracle import EVENTS, performance, physical, xml
from resolution_oracle import verify as verify_order


def review(root, fixture, plan, identity, predecessor):
    native = root / "native"
    collected = read(native / "identity.json")
    phases = collected["phases"]
    require([row["phase"] for row in phases] == plan["native_regression_phases"], "D native schedule differs")
    require(collected["identity"] == identity and collected["release_sha256"] == identity["jar_sha256"]
            and collected["connected_clients"] == 0 and collected["seed"] == plan["seeds"]["regression"]
            and collected["fixture_sha256"] == sha(fixture) and read(root / "exit.json")["status"] == 0,
            "Wrong D storage replay identity")
    for dependency in collected["runtime"]:
        require(len(dependency["sha256"]) == 64 and dependency["path"].startswith("build/server-sdk/"), "Missing D runtime identity")
    frames = {}
    for phase in phases:
        kind = phase["phase"]
        selected = native / kind / "selected-fixture.jar"
        require(phase["exit"] == 0 and sha(selected) == phase["selected_fixture_sha256"]
                and phase["release_sha256"] == (predecessor["jar_sha256"] if kind == "baseline" else identity["jar_sha256"]),
                "Wrong D replay process, fixture or production JAR")
        xml(native / kind / "native-results.xml", kind)
        with ZipFile(fixture) as original, ZipFile(selected) as observed:
            require(original.namelist() == observed.namelist(), "D fixture inventory changed")
            for member in original.namelist():
                if member != "fabric.mod.json":
                    require(original.read(member) == observed.read(member), "D fixture class or resource changed")
            desc = json.loads(original.read("fabric.mod.json"))
            desc["entrypoints"]["fabric-gametest"] = [phase["entrypoint"]]
            desc["mixins"] = [] if kind == "baseline" else ["parallel-d-save-fixture.mixins.json"]
            require(json.loads(observed.read("fabric.mod.json")) == desc, "Unexpected D fixture wiring")
        if kind not in EVENTS:
            continue
        rows = [json.loads(line, object_pairs_hook=no_duplicates) for line in (
            native / kind / "evidence/observations.jsonl").read_text().splitlines()]
        require([row["event"] for row in rows] == EVENTS[kind] and all(row["case"] == phase["case"] for row in rows),
                "D native frames are missing or duplicated")
        frames[kind] = {row["event"]: row for row in rows}
    physical(frames)
    for phase in ("reload-write", "reload-read"):
        saved = {(b["x"], b["y"], b["z"]): b["cognitivecraft_storage_v1"]
                 for b in saved_entities(native / phase / "saved-chunk.json") if "cognitivecraft_storage_v1" in b}
        for observation in frames[phase].values():
            block = observation["native"][0]
            require(saved[(block["x"], block["y"], block["z"])] == {"version": 1,
                    "incarnation": block["incarnation"], "generation": block["marker_generation"]}, "D saved marker mismatch")
    candidate = read(native / "performance/evidence/performance.json")
    frozen = performance(read(root.parent / "d01-frozen-perf-baseline.json"), candidate)
    paired = performance(read(native / "baseline/evidence/performance.json"), candidate)
    paired["baseline_source"] = predecessor["source_sha"]
    storage = root.parent
    python_log = (storage / "d-storage-policy-regressions.log").read_text()
    require(python_log.count(" ... ok\n") == 8 and "Ran 8 tests" in python_log and python_log.rstrip().endswith("\nOK"),
            "Missing or failed affected storage policy checks")
    acl, order = verify_acl(storage / "d03-acl"), verify_order(storage / "d04-resolution")
    return {"cases": plan["native_regressions"], "native_processes": len(phases),
            "frozen_performance": frozen, "paired_performance": paired, "adapters": verify_adapters(native / "adapters"),
            "policy_python_tests": 8, "acl": acl, "resolution": order}


if __name__ == "__main__":
    root, fixture, plan = map(Path, sys.argv[1:4])
    print(json.dumps(review(root, fixture, read(plan), json.loads(sys.argv[4]), json.loads(sys.argv[5]))))
