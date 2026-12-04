#!/usr/bin/env python3
"""Rebuild D11's qualified D01 performance-baseline JAR from its locked source.

The D01 artifact expired. The JAR is reproducible, so J rebuilds the locked source and tree and
accepts it only if its SHA-256 equals the locked `jar_sha256`. The artifact digest is not checked.
Writes the same two files as `e2e/parallel_d/baseline.py`.
"""
import argparse
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOCK = ROOT / "e2e/parallel_d/predecessors/D01-lock.json"
BUILD = ["bash", "gradlew", "--no-daemon", "--stacktrace", ":fabric:jar"]
JAR = "fabric/build/libs/ai-villages-0.1.0.jar"


def git(*args, cwd=ROOT):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def rebuild(out):
    lock = json.loads(LOCK.read_text())
    with tempfile.TemporaryDirectory(prefix="d01-") as folder:
        source = Path(folder) / "source"
        git("worktree", "add", "--detach", str(source), lock["source_sha"])
        try:
            if git("rev-parse", "HEAD^{tree}", cwd=source) != lock["tree_sha"]:
                raise SystemExit("D01 source tree differs from the lock")
            subprocess.run(BUILD, cwd=source, check=True)
            data = (source / JAR).read_bytes()
        finally:
            git("worktree", "remove", "--force", str(source))
    if hashlib.sha256(data).hexdigest() != lock["jar_sha256"]:
        raise SystemExit("Rebuilt D01 JAR differs from the locked jar_sha256")
    out.mkdir(parents=True, exist_ok=True)
    (out / "ai-villages-0.1.0.jar").write_bytes(data)
    (out / "identity.json").write_text(json.dumps(lock, indent=2) + "\n")
    print(json.dumps({"jar_sha256": lock["jar_sha256"], "source_sha": lock["source_sha"], "command": BUILD}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    rebuild(parser.parse_args().out)
