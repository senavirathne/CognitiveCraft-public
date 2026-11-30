#!/usr/bin/env python3
"""Reconcile C/D tree ownership with immutable I00 runtime and workflow bytes."""
import argparse
from pathlib import Path
import re
import subprocess
from zipfile import ZipFile

from prerequisites import CI, CONTRACT, HERE, LOCK, ROOT, digest, git, read, require, text, validate

COMPONENT_PATHS = {
    "C08": (
        r"core/src/(main|test)/java/dev/aivillages/core/kernel/interaction/",
        r"providers/src/(main|test)/java/dev/aivillages/providers/interaction/",
        r"e2e/parallel_c/",
        r"\.github/workflows/parallel-c-[^/]+\.yml$",
    ),
    "D11": (
        r"core/src/(main|test)/java/dev/aivillages/core/kernel/(storage|logistics)/",
        r"fabric/src/(main|test)/java/dev/aivillages/fabric/(storage|logistics)/",
        r"e2e/parallel_d/",
        r"\.github/workflows/parallel-d-[^/]+\.yml$",
    ),
}
J00_TEST = "fabric/src/test/java/dev/aivillages/fabric/joint/CombinedCompilationTest.java"
WORKFLOW = ".github/workflows/joint-cd-qualification.yml"


def tree_at(ref, root=ROOT):
    rows = git("ls-tree", "-r", "-z", ref, root=root).split(b"\0")
    result = {}
    for row in rows:
        if row:
            entry, path = row.split(b"\t", 1)
            mode, kind, sha = entry.decode("ascii").split()
            require(kind == "blob", "Unexpected tracked tree permission or entry: " + path.decode())
            result[path.decode("utf-8")] = (mode, sha)
    return result


def delta(base, head):
    return {path for path in base.keys() | head.keys() if base.get(path) != head.get(path)}


def component_delta(stage, base, current, frozen_paths):
    changed = delta(base, current)
    for path in sorted(changed - frozen_paths):
        require(path not in base and path in current
                and any(re.match(pattern, path) for pattern in COMPONENT_PATHS[stage]),
                stage + " changes a protected path: " + path)
    return changed - frozen_paths


def composed_workflow(base, current, c, d, manifest, branches):
    require(digest(base) == manifest["before_sha256"]
            and digest(c) == digest(d) == manifest["after_sha256"], "Frozen trigger delta differs.")
    previous = b"    branches-ignore: [integration/activity-runtime-production]\n"
    require(current.count(previous) == 1 and b"  push:\n" + previous in current,
            "Unknown I00 workflow push exclusion.")
    updated = b"    branches-ignore:\n" + b"".join(
        b"      - '" + branch.encode() + b"'\n" for branch in ["integration/activity-runtime-production", *branches])
    return current.replace(previous, updated)


def release_check(jar):
    with ZipFile(jar) as package:
        names = package.namelist()
        require(len(set(names)) == len(names), "Duplicate release JAR member.")
        require({"fabric.mod.json",
                 "dev/aivillages/core/kernel/interaction/contract/InteractionCodec.class",
                 "dev/aivillages/core/kernel/storage/contract/StorageCodec.class"} <= set(names),
                "The release is missing its normal descriptor or combined components.")
        require(not any(re.search(r"(?i)(e2e|gametest|parallel[-_](c|d)|joint/CombinedCompilationTest)", name)
                        for name in names), "Test-only authority entered the release JAR.")
        require(package.read("fabric.mod.json") == (ROOT / "fabric/build/resources/main/fabric.mod.json").read_bytes(),
                "The packaged descriptor differs from the established build input.")
    result = subprocess.check_output(["python3", "-c",
                                     "import ownership; print(ownership.core_boundary(require_classes=True))"],
                                    cwd=ROOT / "e2e/parallel_d", text=True)
    return int(result.strip())


def audit(lock_path=LOCK, jar=None):
    lock = validate(lock_path)
    sources = {stage: row["source_sha"] for stage, row in lock["required"].items()}
    baseline = tree_at(sources["B08"])
    i00 = tree_at(sources["I00"])
    current = tree_at("HEAD")
    c08 = tree_at(sources["C08"])
    d11 = tree_at(sources["D11"])
    manifest_path = HERE / "ci-freeze/trigger-patch-manifest.json"
    require(digest(manifest_path.read_bytes()) == CI, "Incorrect CI manifest.")
    manifest = read(manifest_path)
    require(digest((HERE / "ci-freeze/minimal-push-triggers.patch").read_bytes()) == manifest["patch_sha256"],
            "The frozen trigger patch differs.")
    exceptions = {row["path"]: row for row in manifest["files"]}
    ownership = {row["path"]: row for row in lock["reviewed_conflicts"]}
    require(set(ownership) == set(exceptions) and len(ownership) == len(lock["reviewed_conflicts"]),
            "Missing or duplicate workflow resolution.")
    expected = dict(i00)
    owner_counts = {}
    for label, owner in (("C08", c08), ("D11", d11)):
        paths = component_delta(label, baseline, owner, set(exceptions))
        require(not paths & expected.keys(), label + " overlaps an existing I00 or peer path.")
        expected.update({path: owner[path] for path in paths})
        owner_counts[label] = len(paths)
    for path, entry in exceptions.items():
        before, integrated, c, d = (git("show", sources[stage] + ":" + path)
                                    for stage in ("B08", "I00", "C08", "D11"))
        resolved = composed_workflow(before, integrated, c, d, entry, manifest["branches"])
        row = ownership[path]
        require([row[k] for k in ("base_B_sha256", "I00_sha256", "C08_sha256", "D11_sha256", "resolved_sha256")]
                == [digest(value) for value in (before, integrated, c, d, resolved)], "Unrecorded resolution: " + path)
        require(git("show", "HEAD:" + path) == resolved and current[path][0] == i00[path][0],
                "A workflow changed outside its push exclusions: " + path)
        expected[path] = current[path]
    for path in sorted(delta(expected, current)):
        require(path not in expected and (path.startswith("e2e/joint_cd/") or path in {J00_TEST, WORKFLOW}),
                "Combined candidate changed an I00 or frozen owner path: " + path)
    merge_parents = [line.split()[2:] for line in text("rev-list", "--first-parent", "--min-parents=2", "--parents",
                                                     "--reverse", sources["I00"] + "..HEAD").splitlines()]
    require(merge_parents == [[sources["C08"]], [sources["D11"]]], "Exact C08 then D11 merge ancestry is required.")
    require(not text("status", "--porcelain", "--untracked-files=no"), "Tracked checkout differs from candidate.")
    for path in (ROOT / "core/src/main/java").rglob("*.java"):
        require(re.search(rb"(?m)^\s*import\s+(?:static\s+)?(?:net\.minecraft|net\.fabricmc|dev\.aivillages\.fabric)",
                          path.read_bytes()) is None, "Core has a native import: " + str(path))
    compiled = release_check(jar) if jar else None
    return {"component_paths": owner_counts, "workflow_resolutions": len(exceptions), "core_classes_checked": compiled}


def main():
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("--lock", type=Path, default=LOCK)
    arguments.add_argument("--stage", choices=("J00",), required=True)
    arguments.add_argument("--docs-root", type=Path, required=True)
    arguments.add_argument("--contract-sha256", default=CONTRACT)
    arguments.add_argument("--jar", type=Path)
    args = arguments.parse_args()
    require(args.contract_sha256 == CONTRACT, "Incorrect external contract digest.")
    lock_path = LOCK if args.lock == Path("integration-lock.json") else args.lock
    print(audit(lock_path, args.jar))
    subprocess.run(["python3", str(HERE / "contract-parity.py"), "--docs-root", str(args.docs_root)], check=True)


if __name__ == "__main__":
    main()
