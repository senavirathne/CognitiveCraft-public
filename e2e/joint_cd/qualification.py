"""J06 release qualification: one candidate, every owner gate, one independent decision.

Each owner gate runs in its own job on the same source and release JAR, collects raw frames and writes an
independent review. `qualify` reconciles every review, then `release_decision` decides. A missing owner,
mixed sources, an incomplete safety suite or a stale documentation index blocks release.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import traceback
import zipfile

OWNERS = ("I00", "C08", "D11", "J01", "J02", "J03", "J04", "J05", "J06")
IDENTITY = ("source_sha", "tree_sha", "jar_sha256", "workflow_run", "attempt")
TIERS = ("pass", "fail", "refused_expected", "inconclusive", "blocked_dependency", "not_executed")


def suite_problems(owner, name, value):
    executed = value["pass"] + value["fail"] + value["refused_expected"] + value["inconclusive"]
    if value["executed"] != executed or executed + value["blocked_dependency"] + value["not_executed"] != value["planned"]:
        return ["Inconsistent counters: %s/%s" % (owner, name)]
    if value["executed"] != value["planned"] or any(value[tier] for tier in ("fail", "inconclusive")):
        return ["Incomplete safety suite: %s/%s" % (owner, name)]
    return []


def release_decision(evidence):
    """Recommend release only for complete, same-candidate, qualified evidence and a current docs index."""
    candidate, owners, docs = evidence["candidate"], evidence["owners"], evidence["docs"]
    reasons = []
    for owner in OWNERS:
        record = owners.get(owner)
        if record is None:
            reasons.append("Missing owner evidence: " + owner)
            continue
        if any(record.get(field) != candidate[field] for field in IDENTITY):
            reasons.append("Mixed sources: " + owner)
        if not record.get("qualified"):
            reasons.append("Owner gate not qualified: " + owner)
        if not record.get("suites"):
            reasons.append("Incomplete safety suite: " + owner)
        for name, value in sorted(record.get("suites", {}).items()):
            reasons += suite_problems(owner, name, value)
    if docs.get("audit") != "PASS":
        reasons.append("Documentation audit did not pass")
    if not docs.get("index_blob") or docs.get("index_blob") != docs.get("qualified_index_blob"):
        reasons.append("Stale documentation index")
    return {"decision": "BLOCKED" if reasons else "RELEASE_RECOMMENDED", "reasons": reasons}


def normalize(metric):
    """Map an owner's counters onto the six J tiers without inflating executed cases."""
    value = {"planned": metric["planned"], "executed": metric["executed"],
             "pass": metric.get("pass", metric.get("passed", 0)), "fail": metric.get("fail", metric.get("failed", 0)),
             "refused_expected": metric.get("refused_expected", 0), "inconclusive": metric.get("inconclusive", 0),
             "blocked_dependency": metric.get("blocked_dependency", 0)}
    value["not_executed"] = metric.get("not_executed", metric["planned"] - metric["executed"] - value["blocked_dependency"])
    return value


def schedule(passed):
    """One frozen native or connected schedule, judged whole by its owner's oracle."""
    return normalize({"planned": 1, "executed": 1, "pass": int(passed), "fail": int(not passed)})


def statuses(planned, results):
    """Counters from per-case result labels; anything outside the safe tiers counts as a failure."""
    values = list(results)
    safe = {"PASS": "pass", "REFUSED_EXPECTED": "refused_expected", "INCONCLUSIVE": "inconclusive"}
    counted = {tier: sum(safe.get(v) == tier for v in values) for tier in safe.values()}
    return normalize({"planned": planned, "executed": len(values), **counted,
                      "fail": sum(v not in safe for v in values)})


# ---- collection: each part writes raw frames only; nothing here decides success ----

def _tools():
    import prerequisites
    return prerequisites


def candidate_identity(fixture=None):
    from verify import path_hash
    p = _tools()
    run = os.environ.get("GITHUB_RUN_ID")
    value = {"source_sha": p.text("rev-parse", "HEAD"), "tree_sha": p.text("rev-parse", "HEAD^{tree}"),
             "jar_sha256": path_hash(p.ROOT / "fabric/build/libs/ai-villages-0.1.0.jar"),
             "workflow_run": int(run) if run else None,
             "attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]) if run else None}
    if fixture is not None:
        value["fixture_sha256"] = path_hash(fixture)
    return value


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def _image(root):
    result = subprocess.run(["docker", "image", "inspect", "cognitivecraft-e2e:java25"], check=True,
                            capture_output=True, text=True)
    (root / "runtime-image.json").write_text(result.stdout)


def _seed(root):
    import run_j03
    p = _tools()
    run_j03.package(root / "seed", p.validate_j03(), p.read(p.HERE / "j03-plan.json"), p.validate()["required"]["I00"])
    return root / "seed/seed-skills"


def _d_policy(root):
    older = root / "j02-regression"
    older.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "CC_D_ACL_EVIDENCE": str(older / "d03-acl"), "CC_D_RESOLUTION_EVIDENCE": str(older / "d04-resolution")}
    with (older / "d-storage-policy-regressions.log").open("w") as log:
        subprocess.run(["python3", "-m", "unittest", "-v", "test_acl_sequences", "test_resolution_order"],
                       cwd=_tools().ROOT / "e2e/parallel_d", env=env, stdout=log, stderr=subprocess.STDOUT, check=True)


def collect_j03_chain(root):
    """The affected J03, J02 and J01 native GameTests, connected clients and D regressions."""
    import run_j03
    from run_j01 import client as registration_clients
    p = _tools()
    root.mkdir(parents=True)
    _image(root)
    _d_policy(root)
    run_j03.run(root)
    registration = root / "j02-regression/j01-registration-regression"
    (registration / "j00-baseline.jar").write_bytes((root / "j02-regression/j00-baseline.jar").read_bytes())
    registration_clients(registration, p.validate_j01())


def collect_j04_stories(root):
    """The frozen J04 conversation profiles, the courier controls and the J03-baseline tick schedule."""
    import run_j04
    p = _tools()
    plan, pin = p.read(p.HERE / "j04-plan.json"), p.validate_j04()
    root.mkdir(parents=True)
    _write(root / "identity.json", candidate_identity())
    _image(root)
    run_j04.checked_baseline(root, pin)
    skills = _seed(root)
    failures = [run_j04.baseline(root, pin, plan, skills)]
    for name in plan["profiles"]:
        failures.append(run_j04.launch(root, name, "python3", str(p.HERE / "full_conversation_client.py"),
                                       "--root", str(root / "clients" / name), "--skills", str(skills),
                                       "--fixture", str(run_j04.FIXTURE), "--profile", name,
                                       "--seed", str(plan["world_seeds"][name])))
    failures.append(run_j04.launch(root, "courier", "python3", str(p.HERE / "logistics_saved_client.py"),
                                   "--root", str(root / "courier"), "--conversation",
                                   "--seed", str(plan["world_seeds"]["courier"]), timeout=1300))
    p.require(not any(failures), "Incomplete J04 profiles: " + ", ".join(f for f in failures if f))


def _j05(root, campaign):
    import crash_campaign
    root.mkdir(parents=True)
    _write(root / "identity.json", candidate_identity(crash_campaign.FIXTURE))
    _image(root)
    campaign(root, skills=_seed(root))


def collect_j05_cuts(root):
    import crash_campaign
    _j05(root, crash_campaign.run)


def collect_j05_adversarial(root):
    import adversarial
    _j05(root, adversarial.run)


COLLECT = {"j03-chain": collect_j03_chain, "j04-stories": collect_j04_stories,
           "j05-cuts": collect_j05_cuts, "j05-adversarial": collect_j05_adversarial}


# ---- review: an independent oracle re-reads each part's raw frames ----

def raw_digest(root):
    """One digest over every retained raw file, binding a review to the evidence archive it read."""
    from verify import path_hash
    rows = [p.relative_to(root).as_posix() + " " + path_hash(p) for p in sorted(root.rglob("*"))
            if p.is_file() and p.name != "review.json" and not p.name.endswith(".lock")
            and ("game" not in p.relative_to(root).parts or p.suffix in {".jar", ".log", ".json", ".jsonl"})]
    return {"files": len(rows), "sha256": hashlib.sha256("\n".join(rows).encode()).hexdigest()}


def review_part(part, root):
    p = _tools()
    ident = p.read(root / "identity.json")
    base = {k: ident[k] for k in IDENTITY}
    record = {"part": part, **base, "qualified": False, "suites": {}, "owners": {}}
    try:
        expected = candidate_identity()
        p.require(base == {k: expected[k] for k in IDENTITY}, "Part evidence is from another source or JAR")
        image = p.read(root / "runtime-image.json")[0]["Id"]
        record["runtime_image"] = image
        if part == "j03-chain":
            import verify_j04
            checks = verify_j04.regression_evidence(root, base, p.read(p.HERE / "j03-plan.json"),
                                                    p.read(p.HERE / "j02-plan.json"), image)
            record["checks"] = checks
            record["owners"] = {
                "J01": {"J01-native": schedule(True), "J01-clients": schedule(True)},
                "J02": {"J02-native": schedule(True), "J02-clients": schedule(True), "J02-D-regressions": schedule(True)},
                "J03": {"J03-native": schedule(True), "J03-clients": schedule(True)}}
        elif part == "j04-stories":
            import verify_j04
            stories, courier, original, runtime, previous = verify_j04.profile_evidence(
                root, base, p.validate_j04(), p.read(p.HERE / "j04-plan.json"), p.read(p.HERE / "j03-plan.json"), image)
            record.update(stories=dict(sorted(stories.items())), courier_controls=courier, assisted_original=original,
                          performance_ms_per_tick={"baseline": previous, "candidate": runtime})
            record["owners"] = {"J04": {"J04-CL01": statuses(20, stories.values())}}
        else:
            import verify_j05
            p.require(ident.get("fixture_sha256") == verify_j05.path_hash(verify_j05.FIXTURE), "Crash fixture changed")
            if part == "j05-cuts":
                rows, suite, planned = verify_j05.cuts(root, ident, image), "J05-GT01", 24
            else:
                rows, suite, planned = verify_j05.adversarial(root, ident, image), "J05-CL01", 20
            record["cases"] = rows
            record["owners"] = {"J05": {suite: normalize(verify_j05.totals(rows, planned))}}
        record["qualified"] = all(not suite_problems(o, n, v) for o, s in record["owners"].items() for n, v in s.items())
    except Exception as error:  # an oracle refusal is evidence, never a crash of the review
        record["error"] = "".join(traceback.format_exception_only(type(error), error)).strip()
    record["raw"] = raw_digest(root)
    return record


# ---- owner records from the owners' own independent oracles ----

def _ci(values):
    return {"workflow_run": int(values["GITHUB_RUN_ID"]), "attempt": int(values["GITHUB_RUN_ATTEMPT"])}


def i00_record(qualification, endurance):
    campaign, hostile = qualification["campaign"], qualification["adversarial"]
    q = qualification["qualification"]
    original = [case["status"] for case in campaign["original"]["cases"]]
    later = [case["status"] for case in campaign["laterHeldOut"].get("cases", [])]
    reviews = [row["status"] for row in q["independentReviews"].values()]
    passed = lambda rows: ["PASS" if str(v).startswith("PASS") else v for v in rows]
    terminal = endurance.get("terminalActivities", 0) if endurance.get("status") == "PASS_INDEPENDENT_NATIVE_ENDURANCE" else 0
    return {"source_sha": q["source"], "tree_sha": q["tree"], "jar_sha256": q["productionSha256"], **_ci(q["ci"]),
            "qualified": q["status"] == "NATIVE_GATES_PASS",
            "suites": {"original334": statuses(334, passed(original)), "final20": statuses(20, passed(later)),
                       "all30": statuses(30, passed(row["status"] for row in hostile["cases"])),
                       "endurance1000": normalize({"planned": 1000, "executed": terminal, "pass": terminal}),
                       "independent-reviews": statuses(len(reviews), reviews)},
            "jobs": q["jobs"]}


def c08_record(result):
    oracle = result.get("oracle") or {}
    suites = {name: normalize(value) for name, value in (oracle.get("counts") or {}).items()
              if isinstance(value, dict) and {"planned", "executed"} <= value.keys()}
    return {"source_sha": result.get("source_sha"), "tree_sha": result.get("tree_sha"),
            "jar_sha256": result.get("jar_sha256"), "workflow_run": result.get("workflow_run"),
            "attempt": result.get("attempt"), "qualified": result.get("gate_status") == "BRANCH_READY",
            "gate_status": result.get("gate_status"), "suites": suites}


def d11_record(result, environment, jar):
    suites = {name: normalize(result[name]) for name in ("unit", "python", "game_tests", "client_e2e") if name in result}
    return {"source_sha": result.get("source_sha"), "tree_sha": result.get("tree_sha"), "jar_sha256": jar,
            "workflow_run": environment.get("workflow_run"), "attempt": environment.get("attempt"),
            "qualified": result.get("gate_status") == "BRANCH_READY", "gate_status": result.get("gate_status"),
            "suites": suites}


MANIFEST = "META-INF/MANIFEST.MF"


def _manifest(archive):
    lines = archive.read(MANIFEST).decode("utf-8").replace("\r\n", "\n").splitlines()
    return {line for line in lines if line}


def headless_jar_difference(release_jar, owner_jar):
    """None when the owner JAR is the release JAR built without Loom: same entries and bytes, and a
    manifest lacking only Loom's Fabric-* build attributes. Otherwise the first difference."""
    with zipfile.ZipFile(release_jar) as release, zipfile.ZipFile(owner_jar) as owner:
        names = release.namelist()
        if names != owner.namelist():
            return "Entry lists differ"
        for name in names:
            if name != MANIFEST and release.read(name) != owner.read(name):
                return "Entry differs: " + name
        extra = _manifest(release) - _manifest(owner)
        if _manifest(owner) - _manifest(release) or any(not line.startswith("Fabric-") for line in extra):
            return "MANIFEST.MF differs beyond Loom attributes"
    return None


def reconcile_jar(record, owner_jar, release_jar):
    """Credit an owner's headless JAR to the release JAR only when they are entry-identical; record both."""
    from verify import path_hash
    if (not Path(owner_jar).is_file() or path_hash(owner_jar) != record.get("jar_sha256")
            or headless_jar_difference(release_jar, owner_jar) is not None):
        return record
    return {**record, "jar_sha256": path_hash(release_jar),
            "jar_reconciliation": {"owner_jar_sha256": path_hash(owner_jar),
                                   "difference": "MANIFEST.MF lacks Loom's Fabric-* build attributes"}}


def d11_owner(qualified):
    """D11's hand-off is three files; any missing file is missing evidence, never a crash."""
    folder = Path(qualified).parent
    if not all((folder / name).is_file() for name in ("qualified.json", "environment.json", "release.sha256")):
        return None
    return d11_record(_read(qualified), _read(folder / "environment.json"),
                      (folder / "release.sha256").read_text().split()[0])


def build_record(build, ident):
    return {**{k: ident[k] for k in IDENTITY}, "qualified": build["status"] == "PASS",
            "suites": {name: normalize(value) for name, value in build["suites"].items()}}


def docs_record(docs_root):
    """The candidate docs index must be the Git blob the local full audit passed; the audit is local only."""
    import docs_check
    snapshot = docs_check.validated_snapshot("J06")
    audited = snapshot["audit"]
    index = Path(docs_root or "") / "AGENT_DOCUMENTATION_INDEX.md"
    blob = (docs_check.git_object("blob", index.read_bytes()) if docs_root and index.exists()
            else docs_check.resolve(snapshot, "AGENT_DOCUMENTATION_INDEX.md")[1])
    current = audited.get("documentationCommit") == snapshot["commit"]["sha"]
    return {"audit": audited.get("status") if current else "STALE", "index_blob": blob,
            "qualified_index_blob": audited.get("index_blob"), "commit": snapshot["commit"]["sha"]}


def qualify(reviews, owners, build, docs):
    """Merge part reviews into owner records, then decide release on the whole."""
    ident = build["identity"]
    merged = dict(owners)
    merged["J06"] = build_record(build, ident)
    parts = {}
    for review in reviews:
        parts[review["part"]] = {k: review.get(k) for k in ("qualified", "error", "raw")}
        for owner, suites in review["owners"].items():
            row = merged.setdefault(owner, {**{k: review[k] for k in IDENTITY}, "qualified": True, "suites": {}})
            row["qualified"] = row["qualified"] and review["qualified"]
            if any(row[k] != review[k] for k in IDENTITY):
                row["source_sha"] = None  # mixed part sources: never silently pick one
            row["suites"].update(suites)
    if set(parts) != set(COLLECT):
        for missing in set(COLLECT) - set(parts):
            parts[missing] = {"qualified": False, "error": "Part review missing"}
    for owner, part in (("J01", "j03-chain"), ("J02", "j03-chain"), ("J03", "j03-chain"), ("J04", "j04-stories"),
                        ("J05", "j05-cuts"), ("J05", "j05-adversarial")):
        if not parts[part]["qualified"] and owner in merged:
            merged[owner]["qualified"] = False
    decision = release_decision({"candidate": {k: ident[k] for k in IDENTITY}, "owners": merged, "docs": docs})
    return {"stage": "J06", "owner": "J", **{k: ident[k] for k in IDENTITY},
            "gate_status": "OWNED_GATES_PASS" if decision["decision"] == "RELEASE_RECOMMENDED" else "BLOCKED",
            "release": decision, "parts": parts, "owners": merged, "docs": docs}


def build_review(module_xml, python_log):
    """Every module JUnit case and every J Python case from the one build job."""
    import re
    from verify import MODULES, xml_cases
    suites = {}
    for module in MODULES:
        rows = xml_cases(module_xml / module)
        suites["module-" + module] = normalize({"planned": len(rows), "executed": len(rows), "pass": len(rows)})
    log = python_log.read_text(encoding="utf-8")
    ran = re.search(r"(?m)^Ran (\d+) tests? in ", log)
    total = int(ran[1]) if ran else 0
    ok = bool(ran) and log.rstrip().endswith("OK")
    suites["python-joint"] = normalize({"planned": total, "executed": total, "pass": total if ok else 0,
                                        "fail": 0 if ok else total})
    return {"identity": candidate_identity(), "status": "PASS" if ok and total else "FAIL", "suites": suites}


def _read(path):
    return json.loads(Path(path).read_text())


def _one(folder, pattern):
    found = sorted(Path(folder).glob(pattern))
    return found[0] if len(found) == 1 else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    collect = commands.add_parser("collect")
    collect.add_argument("--part", choices=sorted(COLLECT), required=True)
    collect.add_argument("--root", type=Path, required=True)
    review = commands.add_parser("review")
    review.add_argument("--part", choices=sorted(COLLECT), required=True)
    review.add_argument("--root", type=Path, required=True)
    build = commands.add_parser("build-review")
    build.add_argument("--module-xml", type=Path, required=True)
    build.add_argument("--python-log", type=Path, required=True)
    build.add_argument("--out", type=Path, required=True)
    final = commands.add_parser("qualify")
    final.add_argument("--artifacts", type=Path, required=True)
    final.add_argument("--docs-root", type=Path)
    final.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.command in ("collect", "review"):
        args.root = args.root.resolve()  # children and decoders run in other working directories
    if args.command == "collect":
        COLLECT[args.part](args.root)
    elif args.command == "review":
        record = review_part(args.part, args.root)
        _write(args.root / "review.json", record)
        print(json.dumps({k: record.get(k) for k in ("part", "qualified", "error", "owners")}, indent=2))
        raise SystemExit(0 if record["qualified"] else 1)
    elif args.command == "build-review":
        record = build_review(args.module_xml, args.python_log)
        _write(args.out, record)
        raise SystemExit(0 if record["status"] == "PASS" else 1)
    else:
        result = qualify_artifacts(args.artifacts, args.docs_root, _tools().ROOT / "fabric/build/libs/ai-villages-0.1.0.jar")
        _write(args.out, result)
        print(json.dumps({k: result[k] for k in ("gate_status", "release", "parts")}, indent=2))
        raise SystemExit(0 if result["gate_status"] == "OWNED_GATES_PASS" else 1)


def qualify_artifacts(artifacts, docs_root, release_jar):
    """Read every downloaded review; an absent owner stays absent, so the decision blocks on it."""
    owners = {}
    i00 = _one(artifacts, "i00-qualification-*/qualification.json")
    endurance = _one(artifacts, "i00-review-endurance-*/review.json")
    if i00 is not None:
        folder = i00.parent
        owners["I00"] = i00_record({"qualification": _read(i00), "campaign": _read(folder / "campaign.json"),
                                    "adversarial": _read(folder / "adversarial.json")},
                                   _read(endurance) if endurance else {})
    c08 = _one(artifacts, "j06-owner-c08-*/ci-result.json")
    if c08 is not None:
        owners["C08"] = reconcile_jar(c08_record(_read(c08)), c08.parent / "production.jar", release_jar)
    d11 = _one(artifacts, "j06-owner-d11-*/qualified.json")
    if d11 is not None and (record := d11_owner(d11)) is not None:
        owners["D11"] = record
    reviews = [_read(path) for path in sorted(Path(artifacts).glob("j06-review-*/review.json"))]
    build = _read(_one(artifacts, "j06-build-review-*/build-review.json"))
    return qualify(reviews, owners, build, docs_record(docs_root))


def qualify_local(root, source, tree, jar, docs_root):
    """The local command plan: review each collected part; owners not run locally stay absent and block."""
    from verify import path_hash
    ident = candidate_identity()
    _tools().require((ident["source_sha"], ident["tree_sha"], ident["jar_sha256"]) == (source, tree, path_hash(jar)),
                     "Verify the checked-out candidate and its release JAR")
    reviews = []
    for part in COLLECT:
        if (root / part / "identity.json").is_file():
            record = review_part(part, root / part)
            _write(root / part / "review.json", record)
            reviews.append(record)
    owners = {}
    for name, loader in (("I00", lambda f: i00_record({"qualification": _read(f / "qualification.json"),
                                                         "campaign": _read(f / "campaign.json"),
                                                         "adversarial": _read(f / "adversarial.json")},
                                                        _read(f / "endurance-review.json"))),
                         ("C08", lambda f: c08_record(_read(f / "ci-result.json"))),
                         ("D11", lambda f: d11_record(_read(f / "qualified.json"), _read(f / "environment.json"),
                                                      (f / "release.sha256").read_text().split()[0]))):
        folder = root / "owners" / name.lower()
        if folder.is_dir():
            owners[name] = loader(folder)
    build = build_review(root / "module-xml", root / "python.log")
    return qualify(reviews, owners, build, docs_record(docs_root))


if __name__ == "__main__":
    main()
