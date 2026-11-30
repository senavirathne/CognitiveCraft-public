"""Independent J01 oracle. Read actual module, native, connected-client and saved-world evidence."""
from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess
import uuid
from xml.etree import ElementTree

from docs_check import audit as docs_audit
from ownership import audit as ownership_audit
from prerequisites import CONTRACT, HERE, ROOT, digest, read, require, text, validate, validate_j01
from verify import (MODULES, gradle_identities, invocation_label, json_lines, path_hash,
                    percentiles, python_cases, xml_cases)

PREFIX = "/aivillage kernel storage "
MARKER = "cognitivecraft_storage_v1"
JAR = "ai-villages-0.1.0.jar"
HOST_FIXTURE = ROOT / "build/joint-cd-native/joint-cd-fixtures.jar"
D_FIXTURE = ROOT / "build/parallel-d-native/parallel-d-fixtures.jar"


def canonical(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def metadata(path):
    envelope = read(path)
    p = envelope["payload"]
    require(path.read_bytes() == canonical(envelope) and envelope["checksum_sha256"] == digest(canonical(p))
            and p["schema"] == "cc.storage-metadata/1", "Invalid actual storage metadata bytes")
    require(len({row["storage_id"] for row in p["records"]}) == len(p["records"])
            and len({row["storage_id"] for row in p["bindings"]}) == len(p["bindings"]), "Duplicate storage metadata")
    return p, {row["storage_id"]: row for row in p["records"]}, {b["storage_id"]: b for b in p["bindings"]}


def binding_members(binding):
    shape = {key: binding[key] for key in ("adapter_id", "world_id", "dimension", "facing", "members")}
    require(binding["topology_sha256"] == digest(canonical(shape)) and binding["status"] == "VERIFIED_LIVE",
            "Native binding invalid or topology changed")
    return binding["members"]


def check_xml(path, case):
    rows = list(ElementTree.parse(path).getroot().iter("testcase"))
    require(Counter(row.attrib["name"] for row in rows) == Counter((case, "minecraft:always_pass"))
            and all(not any(row.find(k) is not None for k in ("error", "failure", "skipped")) for row in rows),
            "Missing, repeated or failed J01 native XML invocation")


def native(root, identity, plan, image):
    observed = read(root / "identity.json")
    require(all(observed[k] == v for k, v in identity.items()) and observed["seed"] == plan["seeds"]["host"]
            and observed["installed"][JAR] == identity["jar_sha256"]
            and observed["installed"][HOST_FIXTURE.name] == path_hash(HOST_FIXTURE)
            and observed["runtime_image"] == image and len(observed["runtime"]) > 5
            and read(root / "exit.json")["status"] == 0, "Mismatched native GameTest identity")
    require("level-seed=" + str(plan["seeds"]["host"]) + "\n" in (root / "world.properties").read_text()
            and "Fabric" in (root / "stdout.log").read_text(errors="replace"), "Native test launch is missing")
    check_xml(root / "native-results.xml", plan["native_case"])
    rows = json_lines(root / "native.jsonl")
    require([r["step"] for r in rows] == plan["native_frames"], "Missing or duplicate native J01 observations")
    frames = {row["step"]: row["data"] for row in rows}
    preview, refresh = frames["preview"], frames["refresh"]
    require(uuid.UUID(preview["a"]) != uuid.UUID(preview["b"]) and refresh["tick"] - preview["tick"] >= 40
            and preview["distant_refused"] is True and preview["companion_refused"] is True
            and preview["companion_loot_retained"] == "minecraft:chests/simple_dungeon"
            and all(MARKER not in f["native"]["tag"] and f["native"]["marker"] == "" for f in (preview, refresh))
            and refresh["summary"].startswith("Storage selection expired.")
            and re.search(r"selection=([a-f0-9-]+)", preview["summary"])[1] !=
                re.search(r"selection=([a-f0-9-]+)", refresh["summary"])[1], "Stale or foreign preview was usable")
    current, records, bindings = metadata(root / "metadata.current.json")
    previous, _, _ = metadata(root / "metadata.previous.json")
    require(current["revision"] == 11 and previous["revision"] == 10 and not (root / "metadata.pending.json").exists()
            and len(records) == 3 and len(bindings) == 3, "Native registry lineage is missing")
    for step, adapter, keys in (("single", "chest_single", ("native",)), ("barrel", "barrel", ("native",)),
                                ("double", "chest_double", ("left", "right"))):
        frame = frames[step]
        key = frame["id"]
        record, binding = records[key], bindings[key]
        require(record["world_id"] == current["world_id"] == binding["world_id"]
                and record["owner"] == {"kind": "PLAYER", "id": preview["a"]}
                and record["stamp"]["generation"] == binding["binding_generation"] == 1
                and binding["adapter_id"] == "minecraft:" + adapter + "/v1"
                and len(binding_members(binding)) == len(keys)
                and "state=VERIFIED_LIVE" in frame["reply"], "Native registration changed ownership or identity")
        for member, name in zip(binding["members"], keys):
            actual = frame[name]
            require([member[k] for k in ("x", "y", "z")] == actual["at"]
                    and member["incarnation_id"] == actual["marker"] and actual["marker"] in actual["tag"]
                    and MARKER in actual["tag"], "Metadata disagrees with Minecraft's actual marker")
    double = frames["double"]
    require(double["left"]["marker"] != double["right"]["marker"]
            and "type=left" in double["left"]["state"] and "type=right" in double["right"]["state"],
            "Missing native double-chest topology or per-member identity")
    rename = frames["rename"]
    require(rename["native"] == frames["single"]["native"] and "revision=3 generation=1" in rename["inspected"]
            and records[frames["single"]["id"]]["label"] == "Renamed", "Metadata rename changed the native member")
    replacement = frames["replacement"]
    require(replacement["same_entity"] is False and "state=VERIFIED_LIVE" in replacement["allowed"]
            and replacement["foreign"] == "Storage unavailable" and "state=UNVERIFIED" in replacement["owner"]
            and double["right"]["at"] == replacement["native"]["at"]
            and replacement["native"]["marker"] == "" and MARKER not in replacement["native"]["tag"],
            "Replacement inherited old ACL or marker evidence")
    unknown = frames["unknown-marker"]
    require(unknown["refused"] is True and unknown["before"] == unknown["after"]
            and "version:777" in unknown["before"] and "opaque:" in unknown["before"], "Unknown native bytes were lost or promoted")
    require(frames["inventory"]["single"]["count"] == 3 and frames["inventory"]["barrel"]["count"] == 4,
            "Registration changed native contents")
    return {"xml": plan["native_case"], "frames": len(frames), "storage_registered": 3,
            "expected_refusals": ["distant", "protected_companion", "foreign", "expired", "replaced", "unrecognized_marker"]}


def phase(root, expected, identity, plan, image):
    meta = read(root / "metadata.json")
    require((meta["sourceCommit"], meta["sourceTree"], meta["releaseSha256"])
            == tuple(expected[k] for k in ("source_sha", "tree_sha", "jar_sha256"))
            and meta["dirty"] is False and meta["topology"] == "compose", "Client evidence is from another source, JAR or runtime")
    if identity["workflow_run"] is not None:
        require(meta["ci"]["GITHUB_RUN_ID"] == str(identity["workflow_run"])
                and meta["ci"]["GITHUB_RUN_ATTEMPT"] == str(identity["attempt"]), "Run and attempt differ")
    properties = (root / "server/game/server.properties").read_text()
    require(f"level-seed={plan['seeds']['client']}\n" in properties, "Client world seed is not the frozen seed")
    events = json_lines(root / "supervisor.jsonl")
    containers = [event["data"] for event in events if event["kind"] == "container-runtime"]
    require(set(row["component"] for row in containers) == {"server", "PlayerA", "PlayerB"}
            and all(row["imageId"] == image and row["hostPid"] > 0 and row["memoryLimit"] == 2 * 1024**3 for row in containers),
            "Client phase lacks actual expected Docker JVM identities")
    for relative in ("server", "clients/PlayerA", "clients/PlayerB"):
        installed = root / relative / "game/mods" / JAR
        require(path_hash(installed) == expected["jar_sha256"], "Different release installed in a tested JVM")
    ticks = read(root / "common-ticks.json")
    require(len(ticks) == plan["client_regression"]["samples_per_phase"]
            and all(row["players"] == plan["client_regression"]["clients"] for row in ticks)
            and len({row["pid"] for row in ticks}) == 1
            and all(a["tick"] < b["tick"] and a["gameTick"] < b["gameTick"] and a["time"] < b["time"]
                    for a, b in zip(ticks, ticks[1:])), "Missing concurrent native runtime samples")
    intervals = [(b["time"] - a["time"]) / (b["tick"] - a["tick"]) for a, b in zip(ticks, ticks[1:])]
    resource_frames = json_lines(root / "resources.jsonl")
    require(resource_frames and any(row.get("containers") for row in resource_frames), "No runtime memory observations")
    return meta, events, percentiles(intervals)


def connected(root, metadata_identity, events, plan):
    ids = read(root / "client-identities.json")
    players, storage = ids["players"], ids["storage"]
    require(set(players) == set(storage) == set(plan["client_regression"]["clients"])
            and len(set(players.values()) | set(storage.values()) | {ids["citizen"]}) == 5
            and ids["seed"] == plan["seeds"]["client"], "Swapped or duplicate client/physical identities")
    for player in players:
        raw = json_lines(root / "clients" / player / "events.jsonl")
        expected_feedback = Counter(row["data"]["feedback"] for row in events if row["kind"] == "command"
                                    and row["data"]["player"] == player and row["data"]["text"].startswith(PREFIX))
        actual_feedback = Counter(row["data"]["text"] for row in raw if row["kind"] == "feedback")
        require(expected_feedback <= actual_feedback
                and sum(row["kind"] == "play" and row["data"]["uuid"] == players[player] for row in raw) >= 2,
                "Client feedback or reconnect identity is missing")
        require(len({row["data"]["startedAt"] for row in events if row["kind"] == "container-runtime"
                     and row["data"]["component"] == player}) == 2,
                "Missing fresh connected-client JVM")
    actions = [row["data"] for row in events if row["kind"] == "command" and row["data"]["text"].startswith(PREFIX)]
    a, b = storage["PlayerA"], storage["PlayerB"]
    pa, pb = players["PlayerA"], players["PlayerB"]
    expected = [
        ("PlayerA", "register phrase Register this chest as Ada's materials chest", "access=PRIVATE"),
        ("PlayerA", "confirm ", "Storage registered=" + a),
        ("PlayerB", "register barrel output Bea's private barrel", "access=PRIVATE"),
        ("PlayerB", "confirm ", "Storage registered=" + b),
        ("PlayerB", f"inspect {a}", "Storage unavailable"),
        ("PlayerA", f"inspect {b}", "Storage unavailable"),
        ("PlayerB", "inspect 00000000-0000-4000-8000-000000000001", "Storage unavailable"),
        ("PlayerB", f"rename {a} Forged rename", "Storage unavailable"),
        ("PlayerA", f"rename {a} Ada's renamed materials", "Storage RENAME=" + a),
        ("PlayerB", f"rename {b} Bea's renamed outputs", "Storage RENAME=" + b),
        ("PlayerA", f"assign-default {a} me", "Storage ASSIGN=" + a),
        ("PlayerA", f"share {a} deposit player {pb}", "Storage GRANT=" + a),
        ("PlayerB", f"inspect {a}", "Storage unavailable"),
        ("PlayerA", f"share {a} inspect player {pb}", "Storage GRANT=" + a),
        ("PlayerB", f"inspect {a}", "Storage inspected=" + a),
        ("PlayerB", f"share {b} inspect player {pa}", "Storage GRANT=" + b),
        ("PlayerA", f"inspect {b}", "Storage inspected=" + b),
        ("PlayerA", f"revoke {a} inspect player {pb}", "Storage REVOKE=" + a),
        ("PlayerB", f"inspect {a}", "Storage unavailable"),
        ("PlayerB", f"revoke {b} inspect player {pa}", "Storage REVOKE=" + b),
        ("PlayerA", f"inspect {b}", "Storage unavailable"),
        ("PlayerA", f"inspect {a}", "Storage inspected=" + a),
        ("PlayerB", f"inspect {b}", "Storage inspected=" + b),
        ("PlayerB", f"inspect {a}", "Storage unavailable"),
        ("PlayerA", f"inspect {b}", "Storage unavailable"),
    ]
    require(len(actions) == len(expected), "Client command schedule length differs")
    for index, (row, (player, command, reply)) in enumerate(zip(actions, expected)):
        if command == "confirm ":
            token = re.search(r"selection=([a-f0-9-]+)", actions[index - 1]["feedback"])[1]
            command += str(uuid.UUID(token))
        require(row["player"] == player and row["text"] == PREFIX + command and reply in row["feedback"]
                and (reply != "Storage unavailable" or row["feedback"] == reply), "Client schedule, scope or refusal differs")
    snapshots = [read(root / name) for name in ("initial-server.json", "before-save-server.json", "after-restart-server.json")]
    for seen in snapshots:
        require(all(seen["players"][p]["uuid"] == pid for p, pid in players.items())
                and seen["containers"]["2,201,8"] == {"minecraft:iron_ingot": 3}
                and seen["containers"]["15,201,8"] == {"minecraft:gold_ingot": 4}
                and seen["needleCalls"] == seen["generationCalls"] == 0, "Native stock, principals or provider counters changed")
    before_process, after_process = (read(root / p) for p in ("server-before-restart.json", "server/process.json"))
    require(before_process["start"] < after_process["start"] and len([event for event in events
            if event["kind"] == "container-runtime" and event["data"]["component"] == "server"]) == 2,
            "Missing actual stopped and restarted Minecraft JVM")
    shared, shared_rows, _ = metadata(root / "metadata-shared/metadata.current.json")
    current, records, bindings = metadata(root / "metadata-after-restart/metadata.current.json")
    previous, _, _ = metadata(root / "metadata-after-restart/metadata.previous.json")
    require(current["revision"] == 14 and shared["revision"] == 12 and previous["revision"] == 13
            and (root / "metadata-after-restart/metadata.current.json").read_bytes()
                == (root / "metadata-before-restart/metadata.current.json").read_bytes()
            and not (root / "metadata-after-restart/metadata.pending.json").exists(),
            "Metadata lineage missing or changed on restart")
    require(set(records) == {a, b} and records[a]["owner"] == {"kind": "CITIZEN", "id": ids["citizen"]}
            and records[b]["owner"] == {"kind": "PLAYER", "id": pb}
            and records[a]["label"] == "Ada's renamed materials" and records[b]["label"] == "Bea's renamed outputs"
            and shared_rows[a]["acl"] == [{"subject": {"kind": "PLAYER", "id": pb}, "permissions": ["DEPOSIT", "INSPECT"]}]
            and shared_rows[b]["acl"] == [{"subject": {"kind": "PLAYER", "id": pa}, "permissions": ["INSPECT"]}]
            and records[a]["acl"] == [{"subject": {"kind": "PLAYER", "id": pb}, "permissions": ["DEPOSIT"]}]
            and records[b]["acl"] == [], "Storage ACL, private default or owner changed")
    require({(r["beneficiary"]["kind"], r["beneficiary"]["id"], r["role"], r["storage_id"])
             for r in current["assignments"]} == {("CITIZEN", ids["citizen"], "MATERIALS", a), ("PLAYER", pa, "DEFAULT", a)},
            "Trusted role assignment did not survive restart")
    output = subprocess.check_output(["python3", "-c",
        "import json,sys;from native_nbt import decode;print(json.dumps(decode(sys.argv[1])['block_entities']))",
        str((root / "saved-native-chunk.json").resolve())], cwd=ROOT / "e2e/parallel_d", text=True)
    blocks = {(row["x"], row["y"], row["z"]): row for row in json.loads(output)}
    for key, pos in ((a, (2, 201, 8)), (b, (15, 201, 8))):
        member, = binding_members(bindings[key])
        require(tuple(member[n] for n in ("x", "y", "z")) == pos
                and blocks[pos][MARKER] == {"version": 1, "incarnation": member["incarnation_id"],
                                            "generation": member["marker_generation"]},
                "Actual saved vanilla chunk marker differs from registered storage")
    return {"principal_count": len(players), "commands": len(actions), "restart": True,
            "saved_member_count": 2, "private_refusals": sum(x["feedback"] == "Storage unavailable" for x in actions)}


def verify(root, source, tree, jar, docs_root):
    require(text("rev-parse", "HEAD", "HEAD^{tree}").splitlines() == [source, tree], "Verification checkout changed")
    lock, predecessor = validate(), validate_j01()
    require(path_hash(root / "j00-baseline.jar") == predecessor["jar_sha256"]
            and path_hash(root / "j00-receipt.json") == predecessor["receipt_sha256"], "Qualified J00 binary/receipt changed")
    require(path_hash(root / "d01-frozen-perf-baseline.json") ==
            "1c809cb06a18879b081f96f79d1b6da0f3a1582c7ca5248b6006a2698b6bb2ff",
            "Published D01 baseline bytes changed.")
    ownership = ownership_audit(jar=jar, stage="J01")
    docs = docs_audit(docs_root, stage="J01")
    plan, prior = read(HERE / "j01-plan.json"), read(HERE / "stage-plan.json")
    test_root = root / "module-xml"
    suites = {module: xml_cases(test_root / module) for module in MODULES}
    own = sorted(name for cls, name in suites["fabric"] if cls == plan["unit_class"])
    require(own == sorted(plan["junit_tests"]), "J01-U01 missing or duplicated")
    inherited = sorted((module, cls, invocation_label(name)) for module, cases in suites.items() for cls, name in cases
                       if cls not in {plan["unit_class"], "dev.aivillages.fabric.joint.CombinedCompilationTest"})
    require(digest(json.dumps(inherited, separators=(",", ":")).encode()) == prior["inherited_xml_inventory_sha256"]
            and sorted(name for cls, name in suites["fabric"] if cls == "dev.aivillages.fabric.joint.CombinedCompilationTest")
                 == sorted(prior["junit_tests"]["J00-U01"]), "Inherited exact module cases changed")
    if not (root / "stable-methods").is_dir():
        counts = gradle_identities(test_root, root, suites)
    else:
        counts = {module: len(cases) for module, cases in suites.items()}
        for module, cases in suites.items():
            rows = json_lines(root / "stable-methods" / (module + ".jsonl"))
            parents = {row["parent"] for row in rows}
            leaves = [row for row in rows if row["id"] not in parents]
            require(len({row["id"] for row in leaves}) == len(leaves)
                    and Counter((row["class"], invocation_label(row["display"])) for row in leaves)
                    == Counter((cls, invocation_label(name)) for cls, name in cases),
                    "Stable Gradle invocation identities differ from XML")
    tests = python_cases(root / "python.log", prior)
    production = path_hash(jar)
    run = int(os.environ["GITHUB_RUN_ID"]) if os.getenv("GITHUB_RUN_ID") else None
    attempt = int(os.environ["GITHUB_RUN_ATTEMPT"]) if run else None
    identity = {"source_sha": source, "tree_sha": tree, "jar_sha256": production, "workflow_run": run, "attempt": attempt}
    image = read(root / "runtime-image.json")[0]["Id"]
    image_base = read(root / "base-image.json")[0]
    require(any(prior["frozen_native_image"].split("@")[1] in item for item in image_base["RepoDigests"]),
            "Docker base image drifted")
    gt = native(root / "gametest", identity, plan, image)
    d = json.loads(subprocess.check_output(["python3", str(HERE / "review_d_storage.py"),
        str(root / "d-regression"), str(D_FIXTURE), str(HERE / "j01-plan.json"),
        json.dumps(identity), json.dumps(predecessor)], text=True))
    bc, _, baseline = phase(root / "client-baseline", predecessor, identity, plan, image)
    cc, events, candidate = phase(root / "client-candidate", identity, identity, plan, image)
    require(bc["fixtureInstance"] != cc["fixtureInstance"] and candidate["p99"] <= max(150, baseline["p99"] * 3),
            "Shared native schedule reused a world or exceeded the frozen J01 timing bound")
    clients = connected(root / "client-candidate", cc, events, plan)
    artifacts = {p.relative_to(root).as_posix(): path_hash(p) for p in sorted(root.rglob("*"))
                 if p.is_file() and p.name != "qualified.json" and
                 ("game" not in p.relative_to(root).parts or p.suffix in {".jar", ".log", ".properties"})}
    return {"stage": "J01", "owner": "J", "gate_status": "OWNED_GATES_PASS", **identity, **docs,
            "predecessor": predecessor["source_sha"], "base_sha": lock["integration_base_sha"], "contract_sha256": CONTRACT,
            "ownership": ownership, "required_cases": plan["case_status"], "module_tests": counts, "python_tests": tests,
            "native": gt, "affected_d_regressions": d, "connected": clients, "performance_ms_per_tick": {
                "baseline": baseline, "candidate": candidate}, "production_activation": "SERVER_OPT_IN",
            "runtime_image": image, "raw_digests": artifacts}
