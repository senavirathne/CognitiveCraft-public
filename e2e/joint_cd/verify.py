#!/usr/bin/env python3
"""Reconcile raw J00 test results and native observations for an exact candidate."""
import argparse
from collections import Counter
from hashlib import file_digest
import json
from math import ceil
import os
from pathlib import Path
import re
import subprocess
from uuid import UUID
from xml.etree import ElementTree

from docs_check import audit as docs_audit
from ownership import audit as ownership_audit
from prerequisites import CONTRACT, HERE, ROOT, digest, read, require, text, validate

MODULES = ("core", "providers", "fabric")
COMPILATION_TEST = "dev.aivillages.fabric.joint.CombinedCompilationTest"


def path_hash(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def invocation_label(name):
    # Gradle XML renders parameter arguments differently across reporters.
    # The stable Gradle binary separately authenticates method identities.
    match = re.search(r"(?:^|\) )(\[\d+\])(?:\s|$)", name)
    return match.group(1) if match else name


def xml_cases(directory):
    cases = []
    for file in sorted(directory.glob("TEST-*.xml")):
        suite = ElementTree.parse(file).getroot()
        require(suite.tag == "testsuite", "Unexpected checked XML root: " + str(file))
        rows = suite.findall("testcase")
        require(int(suite.attrib["tests"]) == len(rows), "The JUnit suite count differs: " + str(file))
        for case in rows:
            require(not any(case.find(kind) is not None for kind in ("failure", "error", "skipped")),
                    "Failed, skipped or errored module test: " + case.attrib["name"])
            cases.append((case.attrib["classname"], case.attrib["name"]))
    require(cases, "Missing module XML: " + str(directory))
    return cases


def gradle_identities(test_root, evidence_root, suites):
    # C08 already qualifies the read-only Gradle binary reader and XML reconciliation.
    # Execute it separately so the C harness imports its own verify module.
    command = """from pathlib import Path
import sys
from gradle_results import export_binary, prepare_reader
from verify import binary_cases
unit, target = map(Path, sys.argv[1:])
reader = prepare_reader(target / "gradle-reader")
for module in ("core", "providers", "fabric"):
    output = target / "stable-methods" / (module + ".jsonl")
    export_binary(unit / module / "binary", output, reader)
    stable = binary_cases([output])
    if any(case["outcome"] != "PASS" for case in stable.values()):
        raise ValueError("The Gradle binary contains non-passing tests.")
    print(module, len(stable))
"""
    output = subprocess.check_output(["python3", "-c", command, str(test_root.resolve()), str(evidence_root.resolve())],
                                     cwd=ROOT / "e2e/parallel_c", text=True)
    counts = {line.split()[0]: int(line.split()[1]) for line in output.splitlines()}
    for module, cases in suites.items():
        rows = json_lines(evidence_root / "stable-methods" / (module + ".jsonl"))
        parents = {row["parent"] for row in rows}
        actual = Counter((row["class"], invocation_label(row["display"]))
                         for row in rows if row["id"] not in parents)
        expected = Counter((class_name, invocation_label(name)) for class_name, name in cases)
        require(actual == expected, "Gradle binary/underlying XML invocation mismatch: " + module)
    return counts


def python_cases(path, plan):
    log = path.read_text(encoding="utf-8")
    actual = re.findall(r"(?m)^(test_\w+) \(test_(?:integration_lock|merge_ownership)\.[^)]+\) \.\.\. ok$", log)
    expected = [test for group in plan["python_tests"].values() for test in group]
    require(Counter(expected) == Counter(actual) and len(set(actual)) == len(actual)
            and re.search(r"(?m)^Ran " + str(len(expected)) + r" tests? in ", log) and log.rstrip().endswith("\nOK"),
            "Required J00 Python cases are missing, duplicated or failed.")
    return actual


def json_lines(file):
    return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()]


def percentiles(samples):
    samples = sorted(samples)
    require(samples and samples[0] >= 0, "Missing or invalid native timestamp observations.")
    return {**{f"p{p}": samples[ceil(len(samples) * p / 100) - 1] for p in (50, 95, 99)},
            "max": samples[-1], "samples": len(samples)}


def native_smoke(root, pin, profile, run, attempt):
    metadata = read(root / "metadata.json")
    require((metadata["sourceCommit"], metadata["sourceTree"], metadata["releaseSha256"])
            == (pin["source_sha"], pin["tree_sha"], pin["jar_sha256"])
            and metadata["topology"] == "compose" and metadata["dirty"] is False,
            "Foreign native evidence source, tree, JAR or topology.")
    if run is not None:
        require((metadata["ci"]["GITHUB_RUN_ID"], metadata["ci"]["GITHUB_RUN_ATTEMPT"])
                == (str(run), str(attempt)), "Foreign native run or attempt.")
    producer = read(root / "results.json")
    require(producer["profile"] == profile["profile"], "Different native schedule ran.")
    matching = [row for row in producer["results"] if row["id"] == profile["id"]]
    require(len(matching) == 1 and matching[0]["status"] == "PASS", "Required connected regression failed.")
    result = matching[0]
    evidence = result["evidence"]
    require(set(evidence) == {"citizen", "entity", "players", "clientJvmRestart", "modelCalls"},
            "The connectivity case made unsupported authority or settlement claims.")
    require(set(evidence["players"]) == set(profile["required_clients"])
            and evidence["modelCalls"] == profile["expected_model_calls"], "Unexpected principal or model credit.")
    xml = ElementTree.parse(root / "junit.xml").getroot()
    cases = xml.findall("testcase")
    require(len(cases) == 1 and cases[0].get("name") == profile["id"]
            and not list(cases[0]) and xml.get("failures") == "0", "Missing actual gameplay XML.")

    for name, main_class in (("server", "KnotServer"), ("clients/PlayerA", "KnotClient")):
        entry = read(root / name / "process.json")
        require(any(item.endswith("." + main_class) for item in entry["command"])
                and 'version "25' in entry["javaVersion"], "The actual Java 25 Minecraft process is missing.")
        production = [p for p in entry["mods"] if p["name"] == "ai-villages-0.1.0.jar"]
        require(len(production) == 1 and production[0]["sha256"] == pin["jar_sha256"]
                and entry["releaseSha256"] == pin["jar_sha256"], "The installed production JAR differs.")
    server = (root / "server/stdout.log").read_text(encoding="utf-8", errors="replace")
    require("Done (" in server and server.count("PlayerA joined the game") >= 2, "Missing native reconnect.")
    events = json_lines(root / "clients/PlayerA/events.jsonl")
    principal = str(UUID(evidence["players"]["PlayerA"]))
    plays = [e for e in events if e["kind"] == "play"]
    require(len(plays) >= 2 and all(e["player"] == "PlayerA" and e["data"]["uuid"] == principal for e in plays),
            "Native connected-client principal differs.")
    snapshot = read(root / "server/snapshot.json")
    require(snapshot["gameTick"] > 0 and snapshot["knownPlayers"]["PlayerA"]["uuid"] == principal,
            "Missing or mismatched native server snapshot.")
    require(snapshot["needleCalls"] == snapshot["generationCalls"] == 0,
            "The connected regression used inference.")
    for screenshot in result["screenshots"]:
        path = (root / screenshot["path"]).resolve()
        require(path.is_relative_to(root) and path_hash(path) == screenshot["sha256"]
                and path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n", "Missing or foreign native client frame.")
    require(len(result["screenshots"]) >= 2, "Missing required client render frames.")
    raw = json_lines(root / "supervisor.jsonl")
    commands = [row for row in raw if row["kind"] == "command"]
    for expected in ("recentModelCalls=0", "REQUEST_INVALID", "AUTHORITY_DENIED", "Ada"):
        require(any(row["data"]["player"] == "PlayerA" and expected in row["data"]["feedback"] for row in commands),
                "Missing the required connected-client command observation.")
    image = {e["data"]["imageId"] for e in raw if e["kind"] == "container-runtime"}
    require(len(image) == 1 and next(iter(image)).startswith("sha256:"), "Missing isolated Docker image evidence.")
    shared = [e["data"]["imageId"] for e in raw if e["kind"] == "shared-j00-runtime-image"]
    require(len(shared) == 1 and shared[0] in image, "The observed image differs from the prebuilt runtime.")
    require(sum(e["kind"] == "client-disconnect-ready" for e in raw) >= 2,
            "The native reconnect prerequisites were not witnessed.")
    storage = json_lines(root / "resources.jsonl")
    require(storage, "Missing recorded native resource observations.")
    return {"fixture": metadata["fixtureInstance"], "image": next(iter(image)),
            "duration_seconds": result["duration"], "native_commands": len(commands),
            "command_intervals_seconds": percentiles([b["time"] - a["time"] for a, b in zip(commands, commands[1:])]),
            "resource_samples": len(storage), "client_frames": len(result["screenshots"])}


def verify(root, source, tree, jar, docs_root):
    require(text("rev-parse", "HEAD", "HEAD^{tree}").splitlines() == [source, tree],
            "The verifier checkout differs from the source or tree.")
    lock = validate()
    built_ownership = ownership_audit(jar=jar)
    documentation = docs_audit(docs_root)
    plan = read(HERE / "stage-plan.json")
    expected = plan["junit_tests"]["J00-U01"]
    test_root = root / "module-xml"
    suites = {module: xml_cases(test_root / module) for module in MODULES}
    combined = [name for classname, name in suites["fabric"] if classname == COMPILATION_TEST]
    require(sorted(combined) == sorted(expected), "The named CombinedCompilationTest contract is incomplete.")
    inherited = sorted((module, classname, invocation_label(name)) for module, cases in suites.items()
                       for classname, name in cases if classname != COMPILATION_TEST)
    fingerprint = digest(json.dumps(inherited, separators=(",", ":")).encode())
    require(fingerprint == plan["inherited_xml_inventory_sha256"]
            and Counter(item[0] for item in inherited) == plan["inherited_test_counts"],
            "The exact I00 and C/D owned test inventory differs.")
    stable = gradle_identities(test_root, root, suites)
    require(stable == {name: len(cases) for name, cases in suites.items()},
            "Stable Gradle cases and JUnit XML counts differ.")
    pytests = python_cases(root / "python.log", plan)
    production = path_hash(jar)
    workflow_run = int(os.environ["GITHUB_RUN_ID"]) if os.environ.get("GITHUB_RUN_ID") else None
    attempt = int(os.environ["GITHUB_RUN_ATTEMPT"]) if workflow_run is not None else None
    runtime = {"source_sha": source, "tree_sha": tree, "jar_sha256": production}
    baseline = native_smoke((root / "baseline").resolve(), lock["required"]["I00"], plan["regression"], workflow_run, attempt)
    candidate = native_smoke((root / "candidate").resolve(), runtime, plan["regression"], workflow_run, attempt)
    require(baseline["fixture"] != candidate["fixture"] and baseline["image"] == candidate["image"],
            "Measurements must use isolated worlds and the same pinned Docker runtime.")
    return {
        "stage": "J00", "owner": "J", "gate_status": "OWNED_GATES_PASS", **runtime, **documentation,
        "workflow_run": workflow_run, "attempt": attempt, "base_sha": lock["integration_base_sha"],
        "contract_sha256": CONTRACT, "ownership": built_ownership,
        "required_cases": {"J00-P01": "PASS", "J00-P02": "PASS", "J00-U01": "PASS"},
        "module_tests": stable, "inherited_xml_inventory_sha256": fingerprint,
        "combined_compilation_tests": combined,
        "python_tests": pytests, "regression": {"baseline": baseline, "candidate": candidate},
        "new_host_game_tests": 0, "production_activation": False,
        "raw_digests": {path.relative_to(root).as_posix(): path_hash(path)
                        for path in sorted(root.rglob("*")) if path.is_file()
                        and ("game" not in path.relative_to(root).parts or path.suffix in {".jar", ".log"})}
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=("J00", "J01", "J02", "J03", "J04", "J05", "J06"), required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--tree", required=True)
    parser.add_argument("--jar", type=Path, required=True)
    parser.add_argument("--docs-root", type=Path, default=ROOT.parent / "CognitiveCraft-Documentation-J")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.stage == "J06":
        from qualification import qualify_local
        report = qualify_local(args.root.resolve(), args.source, args.tree, args.jar, args.docs_root)
    elif args.stage == "J05":
        from verify_j05 import verify as verify_j05
        report = verify_j05(args.root.resolve(), args.source, args.tree, args.jar, args.docs_root)
    elif args.stage == "J04":
        from verify_j04 import verify as verify_j04
        report = verify_j04(args.root.resolve(), args.source, args.tree, args.jar, args.docs_root)
    elif args.stage == "J03":
        from verify_j03 import verify as verify_j03
        report = verify_j03(args.root.resolve(), args.source, args.tree, args.jar, args.docs_root)
    elif args.stage == "J02":
        from verify_j02 import verify as verify_j02
        report = verify_j02(args.root.resolve(), args.source, args.tree, args.jar, args.docs_root)
    elif args.stage == "J01":
        from verify_j01 import verify as verify_j01
        report = verify_j01(args.root.resolve(), args.source, args.tree, args.jar, args.docs_root)
    else:
        report = verify(args.root, args.source, args.tree, args.jar, args.docs_root)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: report.get(k) for k in ("stage", "gate_status", "source_sha", "tree_sha", "jar_sha256",
                                                "module_tests", "required_cases", "release")}, indent=2))


if __name__ == "__main__":
    main()
