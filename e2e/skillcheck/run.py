#!/usr/bin/env python3
"""Run the connected-client families written for the skills specification (SKILL-*) on the existing harness.

Each family drives real clients against the dockerised server through suite.Harness and records soft checks
keyed by the catalog's `<unit>/RG-NNN`, so a family that stops part way keeps every check it reached.
Results go to <root>/results.json under profile `skillcheck`, which qualify.py ignores.
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
import time
import traceback
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
FAMILIES: dict[str, Callable] = {}


def family(name: str):
    def register(function):
        FAMILIES[name] = function
        return function
    return register


class Checks:
    """Soft assertions of one family, keyed by `<unit>/RG-NNN`."""

    def __init__(self):
        self.items: dict[str, dict] = {}

    def expect(self, key: str, ok: bool, observed) -> bool:
        self.items[key] = {"status": "PASS" if ok else "FAIL", "observed": str(observed)[:600]}
        return bool(ok)

    @property
    def failed(self) -> list[str]:
        return [key for key, item in self.items.items() if item["status"] != "PASS"]


def write_json(path: Path, value) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")
    temporary.replace(path)


def run_families(h, families: dict[str, Callable], blocked: tuple[type[BaseException], ...] = ()) -> bool:
    """Run each family, keeping its checks; `blocked` are the harness errors that mean it could not be set up."""
    results = []
    try:
        for name, function in families.items():
            h.family, checks, started, first = name, Checks(), time.monotonic(), len(h.screenshots)
            row = {"id": name}
            try:
                function(h, checks)
                row.update(status="FAIL" if checks.failed else "PASS",
                           reason=f"failed checks: {', '.join(checks.failed)}" if checks.failed else "")
            except Exception as error:  # the family stopped; keep what it checked
                status = "BLOCKED_BY_TEST_INFRASTRUCTURE" if isinstance(error, blocked) else "FAIL"
                row.update(status=status, reason=str(error)[:600], trace=traceback.format_exc())
                for player in ("PlayerA", "PlayerB"):
                    if player in h.booted:
                        try:
                            h.screenshot(player, "failure")
                        except Exception:
                            pass
            row.update(duration=time.monotonic() - started, evidence={"checks": checks.items},
                       screenshots=h.screenshots[first:])
            results.append(row)
            h.event("family-result", row)
            print(name, row["status"], row["reason"], flush=True)
    finally:
        h.finish()
        write_json(h.root / "results.json", {"schema": 1, "profile": "skillcheck", "envelope": "metadata.json",
                                             "results": results})
        suite = ET.Element("testsuite", name="CognitiveCraft skill checks", tests=str(len(results)),
                           failures=str(sum(r["status"] != "PASS" for r in results)), skipped="0")
        for row in results:
            case = ET.SubElement(suite, "testcase", classname="real.minecraft.skillcheck", name=row["id"],
                                 time=str(row["duration"]))
            if row["status"] != "PASS":
                ET.SubElement(case, "failure", type=row["status"], message=row["reason"]).text = row.get("trace", "")
        ET.ElementTree(suite).write(h.root / "junit.xml", encoding="utf-8", xml_declaration=True)
    return all(r["status"] == "PASS" for r in results)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--seed", type=Path)
    parser.add_argument("--only", help="comma-separated family ids")
    options = parser.parse_args(argv)
    sys.path[:0] = [str(HERE.parent), str(HERE)]
    import suite  # the existing harness, unchanged
    for path in sorted(HERE.glob("live_*.py")):
        importlib.import_module(path.stem)
    selected = {k: v for k, v in FAMILIES.items() if not options.only or k in options.only.split(",")}
    h = suite.Harness(options.root, "compose", options.seed)
    h.profile = "skillcheck"
    h.compose("build", "minecraft")
    return 0 if run_families(h, selected, blocked=(suite.InfrastructureBlocked,)) else 1


if __name__ == "__main__":
    # Run as the importable module `run`, so that the live modules register into the same registry.
    sys.path.insert(0, str(HERE))
    import run
    sys.exit(run.main())
