#!/usr/bin/env python3
"""Independent C evidence collector. XML/files are observations; runner pass flags have no authority."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import struct
import tempfile
import xml.etree.ElementTree as ET

from common import BASE, BASE_TREE, BUILD_COMMAND, CONTRACT, HERE, ROOT, EvidenceError
from common import artifact, check, contained, contract_hashes, digest, git, no_duplicates, read, tracked_clean, workflow_context, write
from build_profile import matching_profiles, verify_profile
from gradle_results import export_binary, prepare_reader


def binary_cases(paths):
    rows = {}
    for path in paths:
        records = [json.loads(line, object_pairs_hook=no_duplicates) for line in Path(path).read_text().splitlines()]
        by_id = {}
        for record in records:
            check(record["id"] not in by_id, "duplicate Gradle binary record ID")
            by_id[record["id"]] = record
        parents = {r["parent"] for r in records if r["parent"] is not None}
        for record in records:
            if record["parent"] is not None:
                check(record["parent"] in by_id, "missing Gradle binary parent")
            if record["id"] in parents:
                continue
            cls, name = record["class"], record["name"]
            check(cls and name, "missing Gradle stable method identity")
            key = cls + "#" + name
            check(key not in rows, "duplicate Gradle stable case: " + key)
            check(record["outcome"] in ("SUCCESS", "FAILURE", "SKIPPED"), "unknown Gradle outcome")
            outcome = {"SUCCESS": "PASS", "FAILURE": "FAIL", "SKIPPED": "INCONCLUSIVE"}[record["outcome"]]
            check(record["end"] >= record["start"] and (outcome != "PASS" or record["failures"] == 0), "inconsistent Gradle outcome")
            rows[key] = {"outcome": outcome, "display_id": cls + "#" + record["display"], "file": str(path)}
    check(rows, "missing actual Gradle method identities")
    return rows


def xml_cases(paths, identities=None):
    rows = {}; observed = []
    for path in sorted(map(Path, paths)):
        data = path.read_bytes()
        check(b"<!DOCTYPE" not in data and b"<!ENTITY" not in data, "XML entities are forbidden")
        root = ET.fromstring(data)
        for suite in root.iter("testsuite"):
            cases = list(suite.findall("testcase"))
            if not cases and list(suite.findall("testsuite")):
                continue
            check(int(suite.get("tests", -1)) == len(cases), "XML test count mismatch: " + str(path))
            for tag, attr in (("failure", "failures"), ("error", "errors"), ("skipped", "skipped")):
                check(int(suite.get(attr, "0")) == sum(case.find(tag) is not None for case in cases),
                      "XML " + attr + " mismatch: " + str(path))
            for case in cases:
                cls, name = case.get("classname"), case.get("name")
                check(cls and name, "XML missing stable case identity")
                key = cls + "#" + name
                if identities is None: check(key not in rows, "duplicate XML case: " + key)
                outcome = "FAIL" if case.find("failure") is not None or case.find("error") is not None else (
                    "INCONCLUSIVE" if case.find("skipped") is not None else "PASS")
                rows[key] = {"outcome": outcome, "file": str(path)}
                observed.append((key, outcome))
    if identities is not None:
        stable = binary_cases(identities)
        check(Counter(observed) == Counter((row["display_id"], row["outcome"]) for row in stable.values()),
              "XML/Gradle method identity reconciliation mismatch")
        return stable
    check(rows, "missing actual JUnit cases")
    return rows


def verify_jar(jar, expected):
    check(Path(jar).is_file(), "missing production JAR")
    check(digest(jar) == expected, "changed production JAR hash")


def require_frames(root, requirements, artifacts):
    for case in requirements:
        check(case.get("frames"), "mandatory native frames absent: " + case["id"])
        for frame in case["frames"]:
            check(frame in artifacts, "native frame missing from artifact index: " + frame)
            artifact(root, frame, artifacts[frame])
        # Native assertions belong to a named implemented stage oracle; file existence alone cannot prove them.
        raise EvidenceError("native oracle not implemented for this C00 registry: " + case["id"])


def verify_build(directory, pins, expected_jar=None):
    record = read(directory / "build-record.json")
    for key, value in pins.items(): check(record.get(key) == value, "build pin mismatch: " + key)
    check(record.get("command") == BUILD_COMMAND, "unexpected build command")
    verify_profile(record.get("profile"))
    check(record.get("exit") == 0 and not record.get("blocked"), "module build unavailable or failed")
    check(record["ended_ns"] > record["started_ns"], "invalid build interval")
    check(re.search(r'(?:version\s+"|openjdk\s+)25(?:[.\s"+-])', record["environment"]["java"]["output"]), "target Java 25 build required")
    verify_jar(directory / "production.jar", record["jar_sha256"])
    artifact(directory, "build.log", record["build_log_sha256"])
    if expected_jar is not None: check(record["jar_sha256"] == expected_jar, "build/release JAR mismatch")
    paths = []
    for path, sha in record["xml"].items(): artifact(directory, path, sha); paths.append(contained(directory, path))
    check({Path(path).parts[1] for path in record["xml"]} == {"core", "providers", "fabric"}, "all three module XML sets required")
    check(set(record.get("gradle_results", {})) == {"core", "providers", "fabric"}, "missing Gradle stable identity artifacts")
    metadata = read(directory / "gradle-reader/reader.json")
    check(metadata["exit"] == 0 and metadata["source_sha256"] == digest(HERE / "junit/GradleResults.java"), "Gradle identity reader source mismatch")
    for path, sha in metadata["libraries"].items():
        check(Path(path).is_file() and digest(path) == sha, "Gradle reader dependency changed")
    identities = []
    # Re-export actual binary results, so a hand-authored identity JSON cannot substitute for them.
    with tempfile.TemporaryDirectory(prefix="c00-gradle-oracle-") as temporary:
        reader = prepare_reader(Path(temporary) / "reader")
        for module, item in record["gradle_results"].items():
            for path, sha in item["binary"].items(): artifact(directory, path, sha)
            artifact(directory, item["identities"], item["identities_sha256"])
            regenerated = export_binary(directory / "unit" / module / "binary", Path(temporary) / (module + ".jsonl"), reader)
            check(regenerated == item["identities_sha256"], "Gradle identity export differs from retained binary results")
            identities.append(directory / item["identities"])
    return xml_cases(paths, identities)


def unregistered_owned_cases(added, expected, joint):
    """C's branch: the new cases are exactly the registry. Joint candidate: peers add their own cases,
    so every registered case must be present and C's own test classes may hold no unregistered case."""
    if not joint:
        return added != expected
    owned = {case.split("#", 1)[0] for case in expected}
    return not expected <= added or any(case.split("#", 1)[0] in owned for case in added - expected)


def owned_cases(unit, baseline, expected):
    """C's gate measures the frozen baseline and C's registry; peers' cases belong to their owners' gates."""
    return {case: row for case, row in unit.items() if case in baseline or case in expected}


def metric(rows, planned):
    counts = {outcome: sum(r["outcome"] == outcome for r in rows.values()) for outcome in ("PASS", "FAIL", "REFUSED_EXPECTED", "INCONCLUSIVE")}
    return {"planned": planned, "executed": len(rows), "passed": counts["PASS"], "failed": counts["FAIL"],
            "refused_expected": counts["REFUSED_EXPECTED"], "inconclusive": counts["INCONCLUSIVE"]}


def integration_claims(run):
    check(run.get("original_root_id") is None and run.get("original_owner_id") is None
          and run.get("a_settlement") is None, "C cannot fabricate integrated A settlement/identity")


def qualify(root, stage, source, tree, jar, docs_root=None):
    root = Path(root).resolve()
    tracked_clean()
    check(git(ROOT, "rev-parse", "HEAD") == source, "oracle must execute at the frozen source commit")
    registry = read(HERE / "registries" / (stage + ".json"))
    check(registry["implementation"] == "IMPLEMENTED" and stage in ("C00", "C01", "C02", "C03", "C04", "C05", "C06", "C07", "C08"), "stage is NOT_EXECUTED; implement its own oracle first")
    contract_hashes()
    run = read(root / "run.json")
    context = workflow_context()
    check(all(run.get(key) == value for key, value in context.items()), "workflow run/attempt identity mismatch")
    if context["workflow_run"] is not None:
        check(re.fullmatch(r"sha256:[0-9a-f]{64}", run.get("container_image_id") or ""), "CI requires exact Docker image identity")
        from qualification_request import validate
        requested = validate(HERE / "qualification-request.json")
        check(requested["stage"] == stage and requested["docs_candidate_sha"] == run["docs_sha"], "workflow request/docs/stage mismatch")
    check(run["source_sha"] == source and run["tree_sha"] == tree, "run/source/tree mismatch")
    check(git(ROOT, "rev-parse", source + "^{tree}") == tree, "source tree does not match commit")
    check(run["stage"] == stage and run["contract_sha256"] == CONTRACT, "stage/contract mismatch")
    check(run["registry_sha256"] == digest(HERE / "registries" / (stage + ".json")), "case registry changed after freeze")
    check(run.get("jar_sha256") is not None, "missing measured candidate JAR")
    verify_jar(jar, run["jar_sha256"])
    integration_claims(run)
    artifacts = read(root / "artifacts.json")
    check("run.json" in artifacts, "unhashed run identity")
    for path, sha in artifacts.items(): artifact(root, path, sha)
    check(run["seed"] == registry["seed"], "campaign seed changed")
    check(not run.get("native_results"), "unregistered physical result")
    require_frames(root, registry["native_cases"], artifacts)
    client_summary=None
    if registry["client_cases"]:
        check(stage in ("C06", "C07", "C08"), "client oracle not implemented for this stage")
        from client_conversation import verify as verify_clients
        client_summary=verify_clients(root / "client-conversation", {"client_cases":registry.get("regression_client_cases",registry["client_cases"])})
        client_cases=list(client_summary["cases"])
        if registry.get("language_cases"):
            from client_safety import verify as verify_safety
            safety=verify_safety(root / "client-safety",registry)
            check(run["client_safety_summary"]==safety,"actual native safety observations changed");client_cases.append(safety["suite_case"])
        check(run.get("client_component_summary") == client_summary and run["client_results"] == client_cases, "actual native client observations changed")
    else: check(not run.get("client_results"), "unregistered client result")
    baseline = verify_build(root / "baseline", {"source_sha": BASE, "tree_sha": BASE_TREE})
    unit = verify_build(root / "candidate", {"source_sha": source, "tree_sha": tree}, run["jar_sha256"])
    matching_profiles(read(root / "baseline/build-record.json")["profile"], read(root / "candidate/build-record.json")["profile"])
    check(set(baseline).issubset(unit), "a frozen baseline module case is missing")
    registered_unit = registry["unit_cases"] + registry.get("regression_unit_cases", [])
    expected_unit = {case["xml_id"] for case in registered_unit}
    check(len(expected_unit) == len(registered_unit), "duplicate unit registry case")
    from ownership import joint_candidate
    check(not unregistered_owned_cases(set(unit) - set(baseline), expected_unit, joint_candidate()),
          "missing/unregistered owned Java case")
    check(len(baseline) == registry["baseline_module_cases"], "frozen baseline count changed")
    owned_unit = owned_cases(unit, baseline, expected_unit)
    python = xml_cases([root / "python/python.xml"])
    registered_python = registry["python_cases"] + registry.get("regression_python_cases", [])
    check(len(set(registered_python)) == len(registered_python), "duplicate Python registry case")
    check(set(python) == set(registered_python), "missing/unregistered Python case")
    process = read(root / "python/python-process.json")
    check(process["exit"] == 0 and process["source_sha"] == source and process["tree_sha"] == tree, "Python process pin/exit mismatch")
    if stage in ("C02", "C03", "C04", "C05", "C06", "C07", "C08"):
        from blocker_runtime import dependency
        check(read(root / "python/blocker-runtime.json") == dependency(), "blocker Java runtime dependency changed")
    if registry.get("provider_cases"):
        from live_provider import verify as verify_live
        verify_live(root / "live-provider", registry)
    if registry.get("dialogue_sequence_cases"):
        from dialogue_sequences import verify as verify_sequences
        check(read(root / "run.json")["dialogue_sequence_summary"] == verify_sequences(root / "python/dialogue-sequences", registry), "dialogue sequence observations changed")
    if registry.get("selector_variation_cases"):
        from selector_variations import verify as verify_selectors
        check(run["selector_variation_summary"] == verify_selectors(root / "python/selector-variations", registry), "selector variation observations changed")
    if registry.get("safety_benchmark"):
        from safety_benchmark import verify as verify_benchmark
        check(run["safety_benchmark_summary"]==verify_benchmark(root / "python/safety-benchmark"),"same-schedule baseline/candidate parser measurements changed")
    compile_record = read(root / "native/compile.json")
    check(compile_record["exit"] == 0 and compile_record["jar_sha256"] == run["jar_sha256"], "native fixture compiler failed/unavailable")
    check(compile_record["command"][1:3] == ["--release", "25"] and compile_record["classes"], "missing exact native compiler evidence")
    for path, sha in compile_record["classes"].items():
        artifact(root / "native", path, sha)
        data = contained(root / "native", path).read_bytes()
        check(data[:4] == b"\xca\xfe\xba\xbe" and struct.unpack_from(">H", data, 6)[0] == 69, "fixture was not compiled for Java 25")
    check(compile_record["sdk_artifacts"] and compile_record["api_discovery"], "missing SDK/API discovery")
    for path, sha in compile_record["sdk_artifacts"].items():
        check(Path(path).is_file() and digest(path) == sha, "SDK/release changed after compiler gate: " + path)
    for api in compile_record["api_discovery"]:
        check(api.get("sdk_verified") is True and api.get("evidence"), "unverified native API")
        log = contained(root / "native", api["evidence"])
        check(api["symbol"] in log.read_text(), "native API discovery log does not contain symbol")
    ownership = read(root / "ownership.json")
    check(ownership["gate_status"] == "OWNED_GATES_PASS" and not ownership["blocked"], "complete ownership/bytecode/packaging gate required")
    # Recheck actual trees, bytes, SDK/JAR isolation and docs. A JSON PASS label cannot replace these audits.
    from ownership import audit
    from docs_check import check_links
    docs_root = Path(docs_root or ROOT.parent / "CognitiveCraft-Documentation-C")
    if stage in ("C01", "C02", "C03", "C04", "C05", "C06", "C07", "C08"):
        from predecessor import verify_predecessor
        check(read(root / "predecessor.json") == verify_predecessor(docs_root, {"C01": "C00", "C02": "C01", "C03": "C02", "C04": "C03", "C05": "C04", "C06": "C05", "C07": "C06", "C08": "C07"}[stage]), "qualified predecessor evidence changed")
    current_owner = audit(docs_root=docs_root)
    check(current_owner["gate_status"] == "OWNED_GATES_PASS", "independent current ownership audit is incomplete")
    check_links(docs_root, "docs/implementation/parallel-c", stage)
    docs = read(root / "docs-check.json")
    check(docs["status"] == "PASS" and docs["stage"] == stage, "owned docs links/fragments gate required")
    totals = {"unit": metric(owned_unit, len(baseline) + len(expected_unit)), "python": metric(python, len(registered_python))}
    for rows in (unit, python): check(all(r["outcome"] == "PASS" for r in rows.values()), "a regression blocks advancement")
    result = {"gate_status": "OWNED_GATES_PASS", "stage": stage, "source_sha": source, "tree_sha": tree,
            "jar_sha256": run["jar_sha256"], "contract_sha256": CONTRACT, "counts": totals,
            "selector_variations_executed": len(registry.get("selector_variation_cases", [])), "native_executed": 0, "client_executed": len(registry["client_cases"]), "client_tier": "COMPONENT_CLIENT" if client_summary else None, "genuine_provider_executed": len(registry.get("provider_cases", [])),
            "language_messages_executed": len(registry.get("language_cases", [])),
            "dialogue_sequences_executed": len(registry.get("dialogue_sequence_cases", [])), **context, "container_image_id": run.get("container_image_id"),
            "blocked": registry["deferred"], "claim": stage + " owned component qualification; activity facts synthetic; no A settlement or production activation"}


    if stage == "C08":
        from qualification import expected_inventory, promote, compatibility
        required=expected_inventory(registry)
        live=read(root / "live-provider/live.json")
        fault_rows=[]
        from client_conversation import events
        for event in events(root / "client-safety/raw/server/c-conversation/events.jsonl"):
            if event['kind']=='safety-observation' and event['data']['provider']['fault'] is not None:
                provider=event['data']['provider'];fault_rows.append(dict(case_id=event['data']['case_id'],reason=provider['reason'],provider_calls=provider['calls'],tier=provider['fault']['tier'],outstanding_after=provider['fault']['outstanding_after']))
        observed=dict(source_sha=source,tree_sha=tree,docs_sha=run['docs_sha'],contract_sha256=run['contract_sha256'],
            jars=dict(candidate=read(root/'candidate/build-record.json')['jar_sha256'],native_regression=read(root/'client-conversation/process.json')['jar_sha256'],native_safety=read(root/'client-safety/process.json')['jar_sha256'],provider=live['jar_sha256'],compiler=compile_record['jar_sha256'],dialogue=read(root/'python/dialogue-sequences/process.json')['jar_sha256'],selectors=read(root/'python/selector-variations/process.json')['jar_sha256'],benchmark=read(root/'python/safety-benchmark/receipt.json')['runs'][1]['jar_sha256']),
            cases=dict(unit=sorted(set(owned_unit)-set(baseline)),python=sorted(python),clients=[c['id'] for c in client_cases],language=[c['id'] for c in safety['cases']],provider=[c['case_id'] for c in read(root/'live-provider/responses.json')],selectors=[c['id'] for c in read(root/'python/selector-variations/frames.json')['cases']],dialogue=[c['id'] for c in read(root/'python/dialogue-sequences/frames.json')['sequences']]),
            language_counts={key:safety[key] for key in ('planned','executed','passed','refused_expected','failed','inconclusive')},job_calls=safety['job_calls']+client_summary['job_calls'],world_operation_calls=safety['world_operation_calls']+client_summary['world_operation_calls'],original_root_id=run['original_root_id'],original_owner_id=run['original_owner_id'],a_settlement=run['a_settlement'],production_activation=False,ownership_status=current_owner['gate_status'],predecessor_status=read(root/'predecessor.json')['status'],docs_status=docs['status'])
        result=promote(result,observed,required)
        report=compatibility(result,live,fault_rows)
        write(root/'compatibility.json',report)
        result['compatibility_report']=dict(path='compatibility.json',sha256=digest(root/'compatibility.json'))
        write(root/'readiness-observations.json',observed)
        result['readiness_observations']=dict(path='readiness-observations.json',sha256=digest(root/'readiness-observations.json'))
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--stage", required=True); p.add_argument("--root", type=Path, required=True)
    p.add_argument("--source", required=True); p.add_argument("--tree", required=True)
    p.add_argument("--jar", type=Path, required=True); p.add_argument("--output", type=Path, required=True)
    p.add_argument("--docs-root", type=Path)
    a = p.parse_args()
    try:
        result = qualify(a.root, a.stage, a.source, a.tree, a.jar, a.docs_root); code = 0
    except (EvidenceError, OSError, ValueError, KeyError, ET.ParseError) as failure:
        result = {"gate_status": "BLOCKED_DEPENDENCY" if isinstance(failure, FileNotFoundError) or "missing measured" in str(failure) else "FAIL",
                  "stage": a.stage, "source_sha": a.source, "tree_sha": a.tree, "error": str(failure),
                  "selector_variations_executed": 0, "native_executed": 0, "client_executed": 0, "client_tier": None, **workflow_context()}; code = 2
    write(a.output, result); print(json.dumps(result, sort_keys=True)); raise SystemExit(code)
