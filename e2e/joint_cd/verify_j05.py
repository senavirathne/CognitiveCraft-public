"""Qualify J05 from raw module results, Python output, native cut frames and connected adversarial frames.

The campaign runners decide nothing. Every cut and adversarial case is re-read from its raw frames, tied to the
exact source, tree and release JAR, and classified by the independent oracle.
"""
from collections import Counter
import json
import os
import re

import oracle
from docs_check import audit as docs_audit
from ownership import audit as ownership_audit
from prerequisites import CONTRACT, HERE, ROOT, read, require, text, validate_j05
from run_j05 import REGRESSIONS
from verify import MODULES, path_hash, xml_cases

TIERS = ("PASS", "FAIL", "REFUSED_EXPECTED", "INCONCLUSIVE", "BLOCKED_DEPENDENCY", "NOT_EXECUTED")
UNIT_CLASS = "dev.aivillages.fabric.NativeCutPointsTest"
FIXTURE = ROOT / "build/joint-cd-crash-native/joint-cd-crash-fixtures.jar"


def optional(path):
    return read(path) if path.is_file() else None


def python_cases(path):
    log = path.read_text(encoding="utf-8")
    ran = re.search(r"(?m)^Ran (\d+) tests? in ", log)
    passed = re.findall(r"(?m)^(test_\w+) \((test_\w+)\.[^)]+\) \.\.\. ok$", log)
    require(ran and int(ran[1]) == len(passed) and log.rstrip().endswith("\nOK"), "Python suite failed or incomplete")
    oracle_tests = sorted(name for name, module in passed if module == "test_crash_oracle")
    require({"test_missing_save_participant_rejects", "test_forged_settlement_rejects", "test_hidden_residual_rejects",
             "test_misordered_cut_rejects"} <= set(oracle_tests), "Mandatory J05-P01 oracle assertions missing")
    return {"ran": int(ran[1]), "J05-P01": oracle_tests}


def provenance(case_dir, ident, image, ids=None):
    """The frames came from this source, tree, release JAR, fixture and runtime image, with the golden principals."""
    meta = optional(case_dir / "metadata.json")
    require(meta and (meta["sourceCommit"], meta["sourceTree"], meta["releaseSha256"])
            == (ident["source_sha"], ident["tree_sha"], ident["jar_sha256"])
            and meta["dirty"] is False and meta["topology"] == "compose", "Foreign source or JAR: " + case_dir.name)
    mods = case_dir / "server/game/mods"
    require(path_hash(mods / "ai-villages-0.1.0.jar") == ident["jar_sha256"]
            and path_hash(mods / FIXTURE.name) == ident["fixture_sha256"], "Wrong installed release or fixture")
    runtimes = [json.loads(line)["data"] for line in (case_dir / "supervisor.jsonl").read_text().splitlines()
                if json.loads(line)["kind"] == "container-runtime"]
    require(runtimes and all(row["imageId"] == image for row in runtimes), "Wrong native runtime image")
    if ids is not None:
        original = optional(case_dir / "original.json") or read(case_dir / "facts.json")
        require(original["ids"]["players"] == ids["players"] and original["ids"]["citizens"] == ids["citizens"],
                "Swapped principals or citizens: " + case_dir.name)


def cuts(root, ident, image):
    contracts, campaign = read(HERE / "cut_contracts.json"), read(HERE / "campaigns/J05-save-cuts-24.json")
    planned = [row["id"] for row in campaign["cases"]]
    require(len(planned) == len(set(planned)) == 24 and planned == list(contracts["cuts"]), "Frozen cut registry differs")
    rows = []
    for case in planned:
        directory = root / "cuts" / case
        if not directory.is_dir():
            rows.append({"id": case, "suite": "J05-GT01", "result": "NOT_EXECUTED"})
            continue
        profile = contracts["cuts"][case]["profile"]
        provenance(directory, ident, image, read(root / "golden" / profile / "identity.json"))
        frame = oracle.load(directory, contracts, case)
        witness, original = frame.get("witness"), optional(directory / "original.json") or {}
        if witness and original.get("subject"):
            require(witness["cut"]["subject"] == original["subject"] and witness["case"] == case,
                    "Swapped root or case identity: " + case)
        rows.append(oracle.classify(contracts, case, frame))
    return rows


def adversarial(root, ident, image):
    campaign = read(HERE / "campaigns/J05-adversarial-20.json")
    planned = [row["id"] for row in campaign["cases"]]
    require(len(planned) == len(set(planned)) == 20 and planned == list(oracle.ADVERSARIAL),
            "Frozen adversarial registry differs")
    rows = []
    for case in planned:
        directory = root / "adversarial" / case
        if not directory.is_dir():
            rows.append({"id": case, "suite": "J05-CL01", "result": "NOT_EXECUTED"})
            continue
        evidence = oracle.load_adversarial(directory)
        if evidence is not None:
            require(evidence["case"] == case, "Swapped adversarial case identity: " + case)
            provenance(directory, ident, image, evidence["ids"])
        rows.append(oracle.classify_adversarial(case, evidence))
    return rows


def totals(rows, planned):
    counts = Counter(row["result"] for row in rows)
    require(set(counts) <= set(TIERS) and len({row["id"] for row in rows}) == len(rows) == planned,
            "Duplicate or unknown case results")
    value = {tier.lower(): counts.get(tier, 0) for tier in TIERS}
    value["planned"] = planned
    value["executed"] = value["pass"] + value["fail"] + value["refused_expected"] + value["inconclusive"]
    require(value["executed"] <= planned, "Executed exceeds planned")
    return value


def regressions(root, ident, image):
    collected = optional(root / "regressions/collection.json") or {}
    result = {}
    for name in REGRESSIONS:
        directory = root / "regressions" / name
        if not collected.get(name):
            result[name] = "FAIL" if directory.is_dir() else "NOT_EXECUTED"
            continue
        meta = optional(directory / "metadata.json") or next(
            (read(path) for path in sorted(directory.rglob("metadata.json"))), None)
        require(meta and (meta["sourceCommit"], meta["releaseSha256"]) == (ident["source_sha"], ident["jar_sha256"]),
                "Foreign regression evidence: " + name)
        result[name] = "PASS"
    return result


def verify(root, source, tree, jar, docs_root):
    pin = validate_j05()
    run_id = os.environ.get("GITHUB_RUN_ID")
    ident = {"source_sha": source, "tree_sha": tree, "jar_sha256": path_hash(jar),
             "fixture_sha256": path_hash(FIXTURE), "workflow_run": int(run_id) if run_id else None,
             "attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]) if run_id else None}
    require(read(root / "identity.json") == ident and source == text("rev-parse", "HEAD")
            and tree == text("rev-parse", "HEAD^{tree}"), "Stage source, release JAR or fixture changed")
    docs = docs_audit(docs_root, stage="J05")
    ownership = ownership_audit(jar=jar, stage="J05")
    suites = {m: xml_cases(root / "module-xml" / m) for m in MODULES}
    require(sum(1 for c, _ in suites["fabric"] if c == UNIT_CLASS) == 3, "J05 cut extension point tests missing")
    ptests = python_cases(root / "python.log")
    image = read(root / "runtime-image.json")[0]["Id"]
    crash, hostile = cuts(root, ident, image), adversarial(root, ident, image)
    counters = {"J05-GT01": totals(crash, 24), "J05-CL01": totals(hostile, 20)}
    prior = regressions(root, ident, image)
    complete = all(c["executed"] == c["planned"] and not c["fail"] and not c["inconclusive"] for c in counters.values())
    failed = any(c["fail"] for c in counters.values()) or "FAIL" in prior.values()
    status = "FAIL" if failed else "OWNED_GATES_PASS" if complete and set(prior.values()) == {"PASS"} else "INCOMPLETE"
    raw = {p.relative_to(root).as_posix(): path_hash(p) for p in sorted(root.rglob("*"))
           if p.is_file() and p.name != "qualified.json" and not p.name.endswith(".lock")
           and ("game" not in p.relative_to(root).parts or p.suffix in {".jar", ".log", ".json", ".jsonl"})}
    return {"stage": "J05", "owner": "J", "gate_status": status, **ident, **docs, "predecessor": pin["source_sha"],
            "contract_sha256": CONTRACT, "ownership": ownership, "runtime_image": image,
            "module_tests": {m: len(rows) for m, rows in suites.items()},
            "python_tests": ptests,
            "required_cases": {"J05-P01": "PASS", "J05-GT01": counters["J05-GT01"], "J05-CL01": counters["J05-CL01"]},
            "cuts": crash, "adversarial": hostile, "regressions": prior, "raw_digests": raw}
