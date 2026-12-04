#!/usr/bin/env python3
"""Validate the exact Git documentation input, including a sparse offline checkout."""
import argparse
from datetime import datetime
from hashlib import sha1
from pathlib import Path, PurePosixPath
import posixpath
import re
import shutil

from prerequisites import HERE, ROOT, read, require, text, validate_j01, validate_j02, validate_j03, validate_j04, validate_j05, validate_j06
import subprocess
import json

PREFIX = "docs/implementation"
OWNED = PREFIX + "/joint-cd"
SNAPSHOT = HERE / "docs-snapshot.json"
# J06 alone merges these shared destinations; the snapshot proves their blobs, the local audit their content.
SHARED = ("AGENT_DOCUMENTATION_INDEX.md", "blueprint-manifest.yaml", "README.md", "docs/01_architecture_and_stack.md",
          "docs/07_architectural_invariants.md", "docs/08_behavioral_flows_and_state_machines.md",
          "docs/18_current_implementation_status.md", "docs/19_resource_and_cooperation_roadmap.md")


def git_object(kind, data):
    return sha1(kind.encode() + b" " + str(len(data)).encode() + b"\0" + data).hexdigest()


def commit_object(commit):
    def identity(key):
        who = commit[key]
        moment = int(datetime.fromisoformat(who["date"].replace("Z", "+00:00")).timestamp())
        return f"{key} {who['name']} <{who['email']}> {moment} {commit['timezone']}\n"

    lines = [f"tree {commit['tree']}\n", *(f"parent {sha}\n" for sha in commit["parents"]),
             identity("author"), identity("committer"), commit.get("signature", ""), "\n", commit["message"]]
    content = "".join(lines).encode()
    for candidate in (content, content + b"\n"):
        if git_object("commit", candidate) == commit["sha"]:
            return candidate
    raise ValueError("Documentation commit identity could not be reproduced.")


def tree_object(entries):
    def sort_key(entry):
        mode, name, _ = entry
        return (name + ("/" if mode == "040000" else "")).encode()

    return b"".join(mode.lstrip("0").encode() + b" " + name.encode() + b"\0" + bytes.fromhex(sha)
                    for mode, name, sha in sorted(entries, key=sort_key))


def resolve(snapshot, path):
    sha = snapshot["commit"]["tree"]
    parts = PurePosixPath(path).parts
    for name in parts:
        entries = {name: (mode, oid) for mode, name, oid in snapshot["trees"].get(sha, ())}
        require(name in entries, "Missing verified documentation path: " + path)
        mode, sha = entries[name]
    return mode, sha


def validated_snapshot(stage="J00"):
    path = HERE / (stage.lower() + "-docs-snapshot.json") if stage != "J00" else SNAPSHOT
    snapshot = read(path)
    require(path.stat().st_size <= 512_000, "Documentation proof exceeds its bound.")
    commit_object(snapshot["commit"])
    if stage == "J01":
        require(snapshot["commit"]["parents"] == [validate_j01()["docs_sha"]],
                "J01 documentation did not start at the exact qualified J00 handoff.")
    if stage == "J02":
        require(snapshot["commit"]["parents"] == [validate_j02()["docs_sha"]],
                "J02 documentation did not start at the exact qualified J01 handoff.")
    if stage == "J03":
        require(snapshot["commit"]["parents"] == [validate_j03()["docs_sha"]], "J03 docs must descend from exact J02.")
    if stage in ("J04", "J05", "J06"):
        predecessor = {"J04": validate_j04, "J05": validate_j05, "J06": validate_j06}[stage]()["docs_sha"]
        chain = [snapshot["commit"], *snapshot["ancestors"]]
        require(2 <= len(chain) <= 12 and chain[-1]["sha"] == predecessor,
                stage + " documentation must descend from the exact predecessor docs handoff.")
        require(all(a["parents"] == [b["sha"]] for a,b in zip(chain,chain[1:])),
                "Gaps or merges in the " + stage + " documentation ancestry.")
        for commit in chain[1:]:
            commit_object(commit)
    for sha, entries in snapshot["trees"].items():
        require(git_object("tree", tree_object(entries)) == sha, "Documentation tree identity mismatch: " + sha)
    for name, content in snapshot["files"].items():
        require("/" not in name and name not in (".", ".."), "Unsafe documentation filename.")
        require(resolve(snapshot, OWNED + "/" + name) == ("100644", git_object("blob", content.encode())),
                "Documentation file differs from its Git blob: " + name)
    if stage == "J06":
        audited = snapshot["audit"]
        require(audited.get("status") == "PASS" and audited.get("documentationCommit") == snapshot["commit"]["sha"]
                and audited.get("documentationTree") == snapshot["commit"]["tree"],
                "J06 documentation needs a passing full audit of this exact commit.")
        require(audited.get("index_blob") == resolve(snapshot, SHARED[0])[1], "Stale documentation index.")
        for path in SHARED:
            resolve(snapshot, path)
    contract_tree = text("rev-parse", "HEAD:e2e/joint_cd/contracts")
    for owner in ("joint-cd", "parallel-c", "parallel-d"):
        require(resolve(snapshot, PREFIX + "/" + owner + "/contracts") == ("040000", contract_tree),
                "Documentation contract subtree differs.")
    return snapshot


def audit(root, materialize=False, stage="J00", run_existing_audit=False):
    snapshot = validated_snapshot(stage)
    if materialize:
        require(not root.exists(), "Refusing to replace a documentation checkout.")
        (root / OWNED).mkdir(parents=True)
        for name, content in snapshot["files"].items():
            (root / OWNED / name).write_bytes(content.encode())
        for owner in ("joint-cd", "parallel-c", "parallel-d"):
            shutil.copytree(HERE / "contracts", root / PREFIX / owner / "contracts",
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    if (root / ".git").exists():
        require(text("rev-parse", "HEAD", root=root) == snapshot["commit"]["sha"],
                "Direct docs checkout differs from the immutable input.")
    checked = 0
    for name, content in snapshot["files"].items():
        require((root / OWNED / name).read_bytes() == content.encode(),
                "Documentation checkout bytes differ: " + name)
        if not name.endswith(".md"):
            continue
        for link in re.findall(r"\[[^\]]+\]\(([^)]+)\)", content):
            if link.startswith(("https://", "#")):
                continue
            target = posixpath.normpath(posixpath.join(OWNED, link.split("#", 1)[0]))
            require(target.startswith(PREFIX + "/") or stage == "J06", "Documentation link left its approved scope.")
            resolve(snapshot, target)
            checked += 1
    if stage == "J06" and (root / ".git").exists() and run_existing_audit:
        # A real checkout reruns the existing full audit; a materialized one relies on the recorded local audit.
        result = json.loads(subprocess.run(["python3", "-B", "tools/validate_documentation.py", "--require-clean"],
                                           cwd=root, check=True, capture_output=True, text=True).stdout)
        require(result["status"] == "PASS" and result["documentationCommit"] == snapshot["commit"]["sha"],
                "The full documentation audit did not pass on the exact commit.")
    require(read(ROOT / "e2e/joint_cd/source-paths.json") == read(root / OWNED / "source-paths.json"),
            "The owner path map differs across source and documentation.")
    result = {"docs_sha": snapshot["commit"]["sha"], "docs_tree": snapshot["commit"]["tree"],
              "links_checked": checked, "owned_files_checked": len(snapshot["files"])}
    if stage == "J06":
        result.update(full_index=resolve(snapshot, SHARED[0])[1], global_manifest=resolve(snapshot, SHARED[1])[1],
                      shared_destinations=len(SHARED), audit=snapshot["audit"]["status"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docs-root", type=Path, required=True)
    parser.add_argument("--stage", choices=("J00", "J01", "J02", "J03", "J04", "J05", "J06"), required=True)
    parser.add_argument("--owned-prefix", choices=(OWNED,), default=OWNED)
    parser.add_argument("--materialize", action="store_true")
    parser.add_argument("--full-index", action="store_true", help="J06: prove the merged shared index blob")
    parser.add_argument("--global-manifest", action="store_true", help="J06: prove the global manifest blob")
    parser.add_argument("--run-existing-audit", action="store_true",
                        help="J06: rerun tools/validate_documentation.py on a real checkout")
    args = parser.parse_args()
    require(args.stage == "J06" or not (args.full_index or args.global_manifest or args.run_existing_audit),
            "Shared documentation checks belong to J06.")
    print(audit(args.docs_root, args.materialize, args.stage, args.run_existing_audit))


if __name__ == "__main__":
    main()
