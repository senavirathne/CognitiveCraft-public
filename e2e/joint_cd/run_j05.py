"""Collect the frozen J05 save-cut and adversarial campaigns on one candidate release.

It writes raw frames only. oracle.py classifies them and verify_j05.py qualifies the stage.
"""
import json
import os
from pathlib import Path

import adversarial
import crash_campaign
import run_j03
from run_j04 import launch
from prerequisites import HERE, ROOT, read, require, text, validate, validate_j03, validate_j05
from verify import path_hash

JAR = Path("fabric/build/libs/ai-villages-0.1.0.jar")
# The candidate-mode connected clients of the prior stages whose native paths J05 instrumented.
REGRESSIONS = {
    "J01-registration": ["no_coordinate_registration.py", "--mode", "candidate"],
    "J02-logistics": ["logistics_owner_client.py", "--mode", "candidate"],
    "J03-assistance": ["player_assistance_client.py", "--mode", "candidate", "--skills", "{skills}"],
    "J04-courier": ["logistics_saved_client.py"],
}


def regressions(root, skills):
    target = root / "regressions"
    target.mkdir()
    failed = []
    for name, (script, *arguments) in REGRESSIONS.items():
        arguments = [str(skills) if value == "{skills}" else value for value in arguments]
        failed.append(launch(target, name, "python3", str(HERE / script), "--root", str(target / name), *arguments,
                             timeout=1800))
    (target / "collection.json").write_text(json.dumps({name: name not in failed for name in REGRESSIONS}) + "\n")


def run(root):
    lock, _ = validate(), validate_j05()
    require(not text("status", "--porcelain") and crash_campaign.FIXTURE.is_file(),
            "Exact source checkout and the J05 native fixture required")
    require(not (root / "cuts").exists() and not (root / "adversarial").exists(),
            "Choose a fresh evidence root for each attempt")
    root.mkdir(parents=True, exist_ok=True)
    run_id = os.environ.get("GITHUB_RUN_ID")
    identity = {"source_sha": text("rev-parse", "HEAD"), "tree_sha": text("rev-parse", "HEAD^{tree}"),
                "jar_sha256": path_hash(ROOT / JAR), "fixture_sha256": path_hash(crash_campaign.FIXTURE),
                "workflow_run": int(run_id) if run_id else None,
                "attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]) if run_id else None}
    (root / "identity.json").write_text(json.dumps(identity, indent=2) + "\n")
    seed = root / "seed"
    seed.mkdir(exist_ok=True)
    run_j03.package(seed, validate_j03(), read(HERE / "j03-plan.json"), lock["required"]["I00"])
    skills = seed / "seed-skills"
    cuts = crash_campaign.run(root, skills=skills)
    cases = adversarial.run(root, skills=skills)
    regressions(root, skills)
    require(path_hash(ROOT / JAR) == identity["jar_sha256"], "Production JAR changed during collection")
    collected = sum(1 for row in cuts if row.get("restored")) + sum(1 for row in cases if row.get("collected"))
    print(f"Collected {collected} of {len(cuts) + len(cases)} J05 frames. Qualification is performed by verify.py.")
