#!/usr/bin/env python3
"""Collect J00 observations through the same established native smoke profile."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
from zipfile import ZipFile

from prerequisites import HERE, ROOT, digest, read, require, validate

JAR_PATH = Path("fabric/build/libs/ai-villages-0.1.0.jar")
I00_PACKAGE_SHA256 = "29e65c3f5194349d8c8a30ea362c0848a9ec2ead0e3ed09d3564c3dbb0f2d22c"
PLAN = HERE / "stage-plan.json"
BASELINE_PACKAGE = ROOT / "build/e2e/joint-cd/i00-package.zip"


def run(root, baseline_package):
    lock = validate()
    plan = read(PLAN)
    require(plan["stage"] == "J00" and plan["regression"]["phases"] == ["baseline", "candidate"],
            "Unknown stage registry.")
    require(not (root / "candidate").exists() and not (root / "baseline").exists(),
            "Choose a fresh evidence root for each attempt.")
    jar = ROOT / JAR_PATH
    require(jar.is_file() and (ROOT / "build/e2e-sdk/integrity.json").is_file(),
            "The release JAR and established SDK must be prepared first.")
    release = digest(jar.read_bytes())
    require(digest(baseline_package.read_bytes()) == I00_PACKAGE_SHA256, "Changed, unqualified I00 binary package.")
    with ZipFile(baseline_package) as package:
        baseline_jar = package.read("libs/ai-villages-0.1.0.jar")
    require(digest(baseline_jar) == lock["required"]["I00"]["jar_sha256"], "The exact I00 binary is required.")

    root.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.pop("COGNITIVECRAFT_E2E_CACHE", None)
    with (root / "python.log").open("w", encoding="utf-8") as log:
        subprocess.run(["python3", "-m", "unittest", "discover", "-s", "e2e/joint_cd", "-p", "test_*.py", "-v"],
                       cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)

    def smoke(checkout, phase):
        with (root / (phase + ".log")).open("w", encoding="utf-8") as log:
            subprocess.run(["python3", str(HERE / "native_smoke.py"), "--checkout", str(checkout),
                            "--root", str(root / phase)],
                           cwd=checkout, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)

    baseline = root.parents[0] / (root.name + "-i00-worktree")
    subprocess.run(["git", "worktree", "add", "--detach", str(baseline), lock["integration_base_sha"]],
                   cwd=ROOT, check=True)
    try:
        target = baseline / JAR_PATH
        target.parent.mkdir(parents=True)
        target.write_bytes(baseline_jar)
        for name in ("e2e-sdk", "server-sdk", "e2e-driver"):
            shutil.copytree(ROOT / "build" / name, baseline / "build" / name, copy_function=os.link)
        smoke(baseline, "baseline")
        smoke(ROOT, "candidate")
    finally:
        # The private temporary worktree holds generated SDK files. The two observed worlds
        # and all outputs stay under the evidence root.
        subprocess.run(["git", "worktree", "remove", "--force", str(baseline)], cwd=ROOT, check=True)
    require(digest(jar.read_bytes()) == release, "The observed production JAR changed.")
    print("Collected paired native observations. Qualification is performed by verify.py.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("run",))
    parser.add_argument("--stage", choices=("J00", "J01", "J02", "J03", "J04", "J05", "J06"), required=True)
    parser.add_argument("--built", action="store_true", required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--baseline-package", type=Path, default=BASELINE_PACKAGE)
    args = parser.parse_args()
    if args.stage == "J06":
        from qualification import COLLECT
        for part, collect in COLLECT.items():  # CI runs each part as its own parallel job
            collect(args.root.resolve() / part)
    elif args.stage == "J05":
        from run_j05 import run as run_j05
        run_j05(args.root.resolve())
    elif args.stage == "J04":
        from run_j04 import run as run_j04
        run_j04(args.root.resolve())
    elif args.stage == "J03":
        from run_j03 import run as run_j03
        run_j03(args.root.resolve())
    elif args.stage == "J02":
        from run_j02 import run as run_j02
        run_j02(args.root.resolve())
    elif args.stage == "J01":
        from run_j01 import run as run_j01
        run_j01(args.root.resolve())
    else:
        run(args.root.resolve(), args.baseline_package)


if __name__ == "__main__":
    main()
