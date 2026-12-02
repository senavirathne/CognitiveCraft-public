#!/usr/bin/env python3
"""Compare what the skills claim with the evidence one real-gameplay pass recorded.

Reads the RG catalog (a copy of the skills repository's manifest/real-gameplay.json), evaluates each check
by its route and writes skill-verification.json. Routes:

  family <FAMILY-ID> [<evidence member>]  the family's status in the pass, optionally a member of its evidence
  live <SKILL-FAMILY>                      the check's own entry inside a skill live family's evidence
  evidence <check> [<arguments>]           a registered check over recorded saves, logs, events and binaries
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CATALOG = HERE / "catalog.json"


@dataclass(frozen=True)
class Result:
    outcome: str          # PASS, FAIL, NOT_RUN, or ERROR when the check itself is broken
    observed: str = ""
    evidence: str = ""    # path relative to build/


REGISTRY: dict[str, Callable[..., Result]] = {}


def check(name: str):
    """Register an evidence check under the name used in `evidence <name>` routes."""
    def register(function):
        REGISTRY[name] = function
        return function
    return register


# ---------------------------------------------------------------- canonical JSON (contracts/canonical-json.md)

def canonical(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        escapes = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t"}
        return '"' + "".join(escapes.get(c, f"\\u{ord(c):04x}" if ord(c) < 0x20 else c) for c in value) + '"'
    if isinstance(value, list):
        return "[" + ",".join(canonical(item) for item in value) + "]"
    if isinstance(value, dict):
        keys = sorted(value, key=lambda key: key.encode("utf-16-be"))
        return "{" + ",".join(canonical(key) + ":" + canonical(value[key]) for key in keys) + "}"
    raise ValueError(f"{type(value).__name__} is outside the canonical value model")


def _pairs(pairs):
    names = [name for name, _ in pairs]
    if len(names) != len(set(names)):
        raise ValueError("duplicate member")
    return dict(pairs)


def _reject(token):
    raise ValueError(f"{token} is outside the value model")


def strict(text: str):
    """Parse JSON under the value model: no null, no fraction or exponent, no duplicate member."""
    value = json.loads(text, object_pairs_hook=_pairs, parse_float=_reject, parse_constant=_reject)

    def walk(node):
        if node is None:
            raise ValueError("null is outside the value model")
        for child in node.values() if isinstance(node, dict) else node if isinstance(node, list) else ():
            walk(child)
    walk(value)
    return value


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- the recorded pass

class Pass:
    """Read-only view over the scenario roots that ran in one pass of e2e/skillcheck/phases.py."""

    def __init__(self, repo: Path, pass_id: str, steps: dict[str, dict]):
        self.repo, self.build, self.pass_id, self.steps = repo, repo / "build", pass_id, steps
        self._results: list[tuple[Path, dict]] | None = None

    @classmethod
    def load(cls, repo: Path, pass_id: str) -> "Pass":
        ledger = repo / "build/skillcheck/ledger.jsonl"
        rows = [json.loads(line) for line in ledger.read_text().splitlines() if line.strip()] if ledger.exists() else []
        return cls(repo, pass_id, {row["id"]: row for row in rows if row.get("pass") == pass_id})

    def ran(self, step_id: str) -> bool:
        row = self.steps.get(step_id)
        return bool(row) and row["status"] not in ("NOT_RUN",)

    def roots(self) -> list[Path]:
        roots = []
        for row in self.steps.values():
            if row["status"] != "NOT_RUN" and row.get("root") and (self.repo / row["root"]).is_dir():
                roots.append(self.repo / row["root"])
        return sorted(set(roots))

    def rel(self, path: Path) -> str:
        return path.relative_to(self.build).as_posix()

    def results(self) -> list[tuple[Path, dict]]:
        if self._results is None:
            self._results = []
            for root in self.roots():
                for path in sorted(root.rglob("results.json")):
                    try:
                        self._results.append((path, json.loads(path.read_text())))
                    except ValueError:
                        continue
        return self._results

    def worlds(self) -> list[Path]:
        """Every world save the pass left: directories holding level.dat under a scenario root."""
        return sorted({level.parent for root in self.roots() for level in root.rglob("level.dat")
                       if "needle" not in level.parts})


# ---------------------------------------------------------------- routes

def member(value, path: str):
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


NOT_EXECUTED = (None, "NOT_EXECUTED", "BLOCKED_BY_TEST_INFRASTRUCTURE")  # e2e/suite.py: the family never started


def family_route(view: Pass, family: str, key: str | None = None) -> Result:
    found = [(path, row) for path, doc in view.results() for row in doc.get("results", []) if row.get("id") == family]
    rows = [(path, row) for path, row in found if row.get("status") not in NOT_EXECUTED]
    if not rows:
        for path, row in found:
            if row.get("status") == "BLOCKED_BY_TEST_INFRASTRUCTURE":
                return Result("NOT_RUN", f"{family} BLOCKED_BY_TEST_INFRASTRUCTURE: {str(row.get('reason', ''))[:400]}",
                              view.rel(path))
        return Result("NOT_RUN", f"{family} was not executed in this pass")
    for path, row in rows:
        if row["status"] != "PASS":
            return Result("FAIL", f"{family} {row['status']}: {str(row.get('reason', ''))[:400]}", view.rel(path))
    if key is not None:
        for path, row in rows:
            value = member(row.get("evidence"), key)
            if value in (None, False, 0, "", [], {}):
                return Result("FAIL", f"{family} evidence {key} = {json.dumps(value)[:300]}", view.rel(path))
        value = member(rows[-1][1].get("evidence"), key)
        return Result("PASS", f"{key} = {json.dumps(value, ensure_ascii=False)[:300]}", view.rel(rows[-1][0]))
    return Result("PASS", f"{family} PASS", view.rel(rows[-1][0]))


def live_route(view: Pass, unit: str, check_id: str, family: str) -> Result:
    rows = [(path, row) for path, doc in view.results() if doc.get("profile") == "skillcheck"
            for row in doc.get("results", []) if row.get("id") == family]
    if not rows:
        return Result("NOT_RUN", f"{family} was not executed in this pass")
    path, row = rows[-1]
    entry = member(row.get("evidence"), "checks") or {}
    entry = entry.get(f"{unit}/{check_id}")
    if entry is None:
        reason = f"; family {row['status']}: {str(row.get('reason', ''))[:300]}" if row["status"] != "PASS" else ""
        return Result("NOT_RUN", f"{family} did not reach {unit}/{check_id}{reason}", view.rel(path))
    return Result(entry["status"], str(entry.get("observed", ""))[:600], view.rel(path))


def evaluate_route(view: Pass, unit: str, check_id: str, route: str) -> Result:
    kind, *args = route.split()
    try:
        if kind == "family":
            return family_route(view, *args[:2])
        if kind == "live":
            return live_route(view, unit, check_id, args[0])
        if kind == "evidence":
            function = REGISTRY.get(args[0])
            if function is None:
                return Result("ERROR", f"no evidence check named {args[0]}")
            return function(view, *args[1:])
        return Result("ERROR", f"unknown route {kind}")
    except Exception as error:  # a broken check is a test defect, never a product failure
        return Result("ERROR", f"{type(error).__name__}: {error}"[:600])


def verify(catalog: dict, view: Pass) -> dict:
    checks = []
    for unit in catalog["units"]:
        for item in unit["checks"]:
            result = evaluate_route(view, unit["unit"], item["id"], item["route"])
            checks.append({"unit": unit["unit"], "id": item["id"], "verifies": item["verifies"],
                           "route": item["route"], "outcome": result.outcome, "observed": result.observed,
                           "evidence": result.evidence})
    metadata = next((json.loads(p.read_text()) for root in view.roots()
                     for p in [root / "metadata.json"] if p.exists()), {})
    return {"schema": 1, "pass": view.pass_id, "checks": checks,
            "reference": {"commit": metadata.get("sourceCommit"), "binarySha256": metadata.get("releaseSha256")}}


def load_checks() -> None:
    for path in sorted(HERE.glob("checks_*.py")):
        importlib.import_module(path.stem)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path, default=REPO, help="checkout whose build/ holds the pass")
    parser.add_argument("--pass-id", default=os.environ.get("SKILLCHECK_PASS"),
                        help="defaults to SKILLCHECK_PASS, which phases.py sets for each step")
    parser.add_argument("--catalog", type=Path, default=CATALOG)
    parser.add_argument("--out", type=Path)
    options = parser.parse_args(argv)
    if not options.pass_id:
        parser.error("--pass-id is required outside phases.py")
    options.out = options.out or options.repo / "build/skillcheck/skill-verification.json"
    load_checks()
    view = Pass.load(options.repo, options.pass_id)
    report = verify(json.loads(options.catalog.read_text()), view)
    options.out.parent.mkdir(parents=True, exist_ok=True)
    options.out.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n")
    counts: dict[str, int] = {}
    for item in report["checks"]:
        counts[item["outcome"]] = counts.get(item["outcome"], 0) + 1
    print(" ".join(f"{k}={v}" for k, v in sorted(counts.items())), "->", options.out)
    return 1 if counts.get("ERROR") else 0


if __name__ == "__main__":
    # Run as the importable module `evidence`, so that the check modules register into the same registry.
    sys.path.insert(0, str(HERE))
    import evidence
    sys.exit(evidence.main())
