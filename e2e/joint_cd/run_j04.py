"""Collect the frozen J04 schedules using one candidate release and the pinned J03 baseline."""
import json
import os
import shutil
import subprocess
from pathlib import Path
from zipfile import ZipFile

import run_j03
from run_j01 import client as registration_clients
from prerequisites import HERE, ROOT, require, read, text, validate, validate_j01, validate_j03, validate_j04
from verify import path_hash

JAR = Path("fabric/build/libs/ai-villages-0.1.0.jar")
FIXTURE = ROOT / "build/joint-cd-conversation-native/joint-cd-conversation-fixtures.jar"
ARCHIVE = ROOT / "build/e2e/joint-cd/j03-package.zip"


def checked_baseline(root, pin):
    require(path_hash(ARCHIVE) == pin["artifact_sha256"], "Wrong J03 workflow artifact")
    with ZipFile(ARCHIVE) as archive:
        required = {"j03-baseline.jar": str(JAR), "j03-receipt.json": "build/e2e/joint-cd/J03/qualified.json"}
        for name, member in required.items():
            (root / name).write_bytes(archive.read(member))
    receipt = read(root / "j03-receipt.json")
    require(path_hash(root / "j03-baseline.jar") == pin["jar_sha256"]
            and path_hash(root / "j03-receipt.json") == pin["receipt_sha256"]
            and all(receipt[k] == pin[k] for k in ("source_sha", "tree_sha", "jar_sha256", "gate_status", "workflow_run", "attempt"))
            and receipt["docs_sha"] == pin["docs_input_sha"],
            "J03 prerequisite JAR or acceptance receipt differs")
    return receipt


def launch(root, name, *command, env=None, cwd=ROOT, timeout=900):
    with (root / (name + ".log")).open("w") as log:
        try:
            result = subprocess.run(command, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=timeout)
        except subprocess.TimeoutExpired:
            print(f"{name}: native deadline exceeded", flush=True)
            return name
    if result.returncode:
        print(f"{name}: " + (root / (name + ".log")).read_text(errors="replace")[-2800:], flush=True)
        case = root / "clients" / name
        for player in ("PlayerA", "PlayerB"):
            log_path = case / "clients" / player / "events.jsonl"
            if log_path.is_file():
                rows = [json.loads(line) for line in log_path.read_text().splitlines() if line.strip()]
                feedback = [r["data"]["text"] for r in rows if r["kind"] == "feedback"]
                for line in feedback[-5:]:
                    print(player, line[:380], flush=True)
        server = case / "server/stdout.log"
        if server.is_file():
            for line in server.read_text(errors="replace").splitlines()[-14:]:
                print(line[:450], flush=True)
        return name
    print(f"{name}: native collection complete", flush=True)
    return None


def baseline(root, pin, plan, skills):
    checkout = root.parent / (root.name + "-j03-baseline-checkout")
    subprocess.run(["git", "worktree", "add", "--detach", str(checkout), pin["source_sha"]], cwd=ROOT, check=True)
    try:
        installed = checkout / JAR
        installed.parent.mkdir(parents=True)
        shutil.copy2(root / "j03-baseline.jar", installed)
        for name in ("e2e-sdk", "server-sdk", "e2e-driver"):
            shutil.copytree(ROOT / "build" / name, checkout / "build" / name, copy_function=os.link)
        environment = {**os.environ, "CC_J01_CHECKOUT_E2E": str(checkout / "e2e")}
        environment.pop("COGNITIVECRAFT_E2E_CACHE", None)
        return launch(root, "J03-baseline", "python3", str(HERE / "full_conversation_client.py"),
                      "--root", str(root / "baseline"), "--skills", str(skills), "--fixture", str(FIXTURE),
                      "--profile", "baseline", "--seed", str(plan["world_seeds"]["assistance"]),
                      cwd=checkout, env=environment)
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(checkout)], cwd=ROOT, check=True)


def run(root):
    lock, pin = validate(), validate_j04()
    plan = read(HERE / "j04-plan.json")
    require([row["id"] for row in plan["stories"]] == [f"S{i:02}" for i in range(1,21)]
            and sorted(plan["profiles"]) == ["assistance", "contention", "handoff", "mobility", "restart", "storage"],
            "Frozen J04 schedules differ")
    require(not text("status", "--porcelain") and FIXTURE.is_file(), "Exact source checkout and native fixture required")
    root.mkdir(parents=True, exist_ok=True)
    identity = {"source_sha": text("rev-parse", "HEAD"), "tree_sha": text("rev-parse", "HEAD^{tree}"),
                "jar_sha256": path_hash(ROOT / JAR), "workflow_run": int(os.environ["GITHUB_RUN_ID"]),
                "attempt": int(os.environ["GITHUB_RUN_ATTEMPT"])}
    (root / "identity.json").write_text(json.dumps(identity, indent=2) + "\n")
    checked_baseline(root, pin)
    regressions = root / "regressions"
    regressions.mkdir(exist_ok=True)
    plan3 = read(HERE / "j03-plan.json")
    run_j03.package(regressions, validate_j03(), plan3, lock["required"]["I00"])
    skills = regressions / "seed-skills"
    failures = []
    failures.append(baseline(root, pin, plan, skills))
    for name in plan["profiles"]:
        failures.append(launch(root, name, "python3", str(HERE / "full_conversation_client.py"),
                               "--root", str(root / "clients" / name), "--skills", str(skills),
                               "--fixture", str(FIXTURE), "--profile", name,
                               "--seed", str(plan["world_seeds"][name])))
    failures.append(launch(root, "courier", "python3", str(HERE / "logistics_saved_client.py"),
                           "--root", str(root / "courier"), "--conversation",
                           "--seed", str(plan["world_seeds"]["courier"]), timeout=1300))
    # Reuse the exact predecessor's owned and affected native schedule on the same candidate JAR.
    run_j03.run(regressions)
    registration = regressions / "j02-regression/j01-registration-regression"
    shutil.copy2(regressions / "j02-regression/j00-baseline.jar", registration / "j00-baseline.jar")
    registration_clients(registration, validate_j01())
    require(path_hash(ROOT / JAR) == identity["jar_sha256"], "Production JAR changed during collection")
    require(not any(failures), "Incomplete native profiles: " + ", ".join(name for name in failures if name))
