#!/usr/bin/env python3
"""Freeze a stage's documentation input commit as the offline proof docs_check.py verifies.

The proof carries the commit and its ancestry down to the predecessor's docs handoff, every tree on the
paths docs_check.py resolves, and the owned files' bytes. docs_check.py recomputes every Git object id.
"""
import argparse
import json
import posixpath
import re
from pathlib import Path
from datetime import datetime, timezone

import subprocess

from docs_check import OWNED, PREFIX, SHARED
from prerequisites import HERE, git, text

CONTRACT_OWNERS = ("joint-cd", "parallel-c", "parallel-d")


def commit(root, sha):
    raw = text("cat-file", "commit", sha, root=root)
    header, message = raw.split("\n\n", 1)
    rows = header.splitlines()
    value = {"sha": sha, "tree": rows[0].split()[1],
             "parents": [row.split()[1] for row in rows if row.startswith("parent ")]}
    for key in ("author", "committer"):
        line = next(row for row in rows if row.startswith(key + " "))
        name, email, moment, zone = re.fullmatch(key + r" (.*) <(.*)> (\d+) ([+-]\d{4})", line).groups()
        value[key] = {"name": name, "email": email, "date": _utc(int(moment))}
        value["timezone"] = zone
    signature = header.split("\ngpgsig ", 1)
    if len(signature) == 2:
        value["signature"] = "gpgsig " + signature[1] + "\n"  # the last header: a signed commit keeps its bytes
    value["message"] = message  # docs_check.commit_object restores the stripped final newline
    return value


def _utc(moment):
    return datetime.fromtimestamp(moment, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def tree(root, sha):
    rows = text("ls-tree", sha, root=root).splitlines()
    return [[mode, name, oid] for mode, _, oid, name in (re.split(r"\s+", row, maxsplit=3) for row in rows)]


def snapshot(root, ref, predecessor, files, shared=()):
    head = commit(root, text("rev-parse", ref, root=root))
    ancestors, current = [], head
    while current["sha"] != predecessor:
        if len(ancestors) >= 11 or len(current["parents"]) != 1:
            raise SystemExit("Documentation input does not descend linearly from the predecessor handoff.")
        current = commit(root, current["parents"][0])
        ancestors.append(current)
    owned = {name: git("show", f"{head['sha']}:{OWNED}/{name}", root=root).decode("utf-8") for name in files}
    paths = [OWNED + "/" + name for name in files]
    paths += [f"{PREFIX}/{owner}/contracts" for owner in CONTRACT_OWNERS] + list(shared)
    for name, content in owned.items():
        if name.endswith(".md"):
            paths += [posixpath.normpath(posixpath.join(OWNED, link.split("#", 1)[0]))
                      for link in re.findall(r"\[[^\]]+\]\(([^)]+)\)", content) if not link.startswith(("https://", "#"))]
    trees = {}
    for path in paths:
        sha, parts = head["tree"], path.split("/")
        for depth, name in enumerate(parts):
            entries = trees.setdefault(sha, tree(root, sha))
            match = next((e for e in entries if e[1] == name), None)
            if match is None:
                raise SystemExit("Missing documentation path: " + path)
            if depth < len(parts) - 1:
                sha = match[2]
    return {"commit": head, "ancestors": ancestors, "trees": trees, "files": owned}


def full_audit(root, sha):
    """Run the existing local documentation audit on the exact clean commit and keep its whole report."""
    if text("rev-parse", "HEAD", root=root) != sha:
        raise SystemExit("The full audit runs on the snapshot commit only.")
    report = json.loads(subprocess.run(["python3", "-B", "tools/validate_documentation.py", "--require-clean"],
                                       cwd=root, check=True, capture_output=True, text=True).stdout)
    report["index_blob"] = text("rev-parse", sha + ":AGENT_DOCUMENTATION_INDEX.md", root=root)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docs-root", type=Path, required=True)
    parser.add_argument("--stage", choices=("J05", "J06"), required=True)
    parser.add_argument("--ref", default="HEAD")
    parser.add_argument("--predecessor", required=True, help="docs_sha of the qualified predecessor handoff")
    parser.add_argument("--file", action="append", required=True)
    args = parser.parse_args()
    value = snapshot(args.docs_root, args.ref, args.predecessor, args.file, SHARED if args.stage == "J06" else ())
    if args.stage == "J06":
        value["audit"] = full_audit(args.docs_root, value["commit"]["sha"])
    target = HERE / (args.stage.lower() + "-docs-snapshot.json")
    target.write_text(json.dumps(value, ensure_ascii=False) + "\n", encoding="utf-8")
    print(target, value["commit"]["sha"])


if __name__ == "__main__":
    main()
