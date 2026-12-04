#!/usr/bin/env python3
"""Validate the exact Git documentation input, including a sparse offline checkout."""
import argparse
from datetime import datetime
from hashlib import sha1
from pathlib import Path, PurePosixPath
import posixpath
import re
import shutil

from prerequisites import HERE, ROOT, read, require, text, validate_j01, validate_j02, validate_j03, validate_j04, validate_j05

PREFIX = "docs/implementation"
OWNED = PREFIX + "/joint-cd"
SNAPSHOT = HERE / "docs-snapshot.json"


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
    if stage in ("J04", "J05"):
        predecessor = (validate_j04 if stage == "J04" else validate_j05)()["docs_sha"]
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
    contract_tree = text("rev-parse", "HEAD:e2e/joint_cd/contracts")
    for owner in ("joint-cd", "parallel-c", "parallel-d"):
        require(resolve(snapshot, PREFIX + "/" + owner + "/contracts") == ("040000", contract_tree),
                "Documentation contract subtree differs.")
    return snapshot


def audit(root, materialize=False, stage="J00"):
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
            require(target.startswith(PREFIX + "/"), "Documentation link left its approved scope.")
            resolve(snapshot, target)
            checked += 1
    require(read(ROOT / "e2e/joint_cd/source-paths.json") == read(root / OWNED / "source-paths.json"),
            "The owner path map differs across source and documentation.")
    return {"docs_sha": snapshot["commit"]["sha"], "docs_tree": snapshot["commit"]["tree"],
            "links_checked": checked, "owned_files_checked": len(snapshot["files"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docs-root", type=Path, required=True)
    parser.add_argument("--stage", choices=("J00", "J01", "J02", "J03", "J04", "J05"), required=True)
    parser.add_argument("--owned-prefix", choices=(OWNED,), default=OWNED)
    parser.add_argument("--materialize", action="store_true")
    args = parser.parse_args()
    print(audit(args.docs_root, args.materialize, args.stage))


if __name__ == "__main__":
    main()
