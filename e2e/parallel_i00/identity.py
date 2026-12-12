"""Exact checkout and GitHub Actions attempt identity for I00 evidence readers."""

from pathlib import Path
import hashlib
import os
import re
import subprocess


ROOT = Path(__file__).resolve().parents[2]
BRANCH = "integration/activity-runtime-production"
# J06 reruns these unchanged gates on the joint candidate, which descends from the qualified I00 source.
JOINT_BRANCH = "integration/qualified-ab-conversation-logistics"
PINS = (
    "ea7de8000b2b484b885576c34ed5358274936ce9",
    "62a303e784db78d318893f0def1f1908586348f8",
    "0312c55c06a72be7556a0d8563b7cb644d312617",
    "12fb3af99e0c9496171b89d4dd2ffff3f5c7a824",
)
PRODUCTION = ROOT / "fabric/build/libs/ai-villages-0.1.0.jar"


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def event_branch():
    ref = os.environ.get("GITHUB_REF", "")
    branch = ref.removeprefix("refs/heads/")
    if ref.startswith("refs/heads/work/ek"):
        try:
            subprocess.run(["python3", ROOT / "e2e/ek/lineage.py"], check=True, stdout=subprocess.DEVNULL)
        except subprocess.CalledProcessError as error:
            raise ValueError("Unverified EK event") from error
        return branch
    if ref == branch or branch not in (BRANCH, JOINT_BRANCH):
        raise ValueError("I00 requires the exact clean integration event checkout")
    return branch


def checkout(source):
    ci = {key: os.environ.get(key, "") for key in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT")}
    if not all(re.fullmatch(r"[1-9][0-9]*", value) for value in ci.values()):
        raise ValueError("I00 requires a GitHub Actions run and attempt")
    event_branch()
    if (source != os.environ.get("GITHUB_SHA") or source != git("rev-parse", "HEAD")
            or git("status", "--porcelain")):
        raise ValueError("I00 requires the exact clean integration event checkout")
    for predecessor in PINS:
        if subprocess.run(["git", "merge-base", "--is-ancestor", predecessor, source], cwd=ROOT).returncode:
            raise ValueError("I00 candidate does not include frozen handoff " + predecessor)
    return {"source": source, "tree": git("rev-parse", "HEAD^{tree}"), "ci": ci}


def candidate(source, jar):
    result = checkout(source)
    if jar != sha256(PRODUCTION):
        raise ValueError("I00 candidate production binary changed")
    return {**result, "productionSha256": jar}


def verify_metadata(metadata, expected):
    identity = metadata.get("sourceCommit"), metadata.get("sourceTree"), metadata.get("releaseSha256")
    binding = expected["source"], expected["tree"], expected["productionSha256"]
    if identity != binding or metadata.get("dirty") is not False:
        raise ValueError("Native evidence is from a different or dirty checkout/binary")
    if metadata.get("sourceBranch") != event_branch() or metadata.get("topology") != "compose":
        raise ValueError("Native evidence is from a different branch or runtime topology")
    if any(metadata.get("ci", {}).get(key) != value for key, value in expected["ci"].items()):
        raise ValueError("Native evidence is from a different GitHub Actions run or attempt")
