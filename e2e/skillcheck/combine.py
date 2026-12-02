#!/usr/bin/env python3
"""Combine the main evaluation run (P3-P6) and its follow-up run (P1, P2) into one recorded pass.

Each run's uploaded artifacts are first rebuilt into a directory holding its build/ tree. The combined pass takes the
follow-up's P1 and P2 roots and certified world and the main run's P3-P6 roots; its ledger rows name their run. The
evidence checks then run over it. Artifacts keep files only: no empty directory survives and every file arrives with
mode 0644. A check that reads empty directories or modes therefore takes its outcome from the main run's own runner,
over that run's P1-P6 files. Any other evidence check whose outcome on the runner differs from its outcome over the
same run's download is printed for review.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import checks_artifacts  # noqa: E402
import evidence  # noqa: E402

FOLLOW_UP_PHASES = ("P1", "P2")
MAIN_PHASES = ("P3", "P4", "P5", "P6")
FROM_FOLLOW_UP = ("e2e-certified-seed", "skillcheck/seed-source.txt", "skillcheck/environment-compatible.txt")
RUNNER_ONLY = ("staging-dirs", "diagnostics-dir")  # read empty directories or file modes


def ledger(build: Path) -> list[dict]:
    return [json.loads(line) for line in (build / "skillcheck/ledger.jsonl").read_text().splitlines() if line.strip()]


def merge(main: Path, main_run: int, follow_up: Path, follow_up_run: int, out: Path, pass_id: str) -> list[dict]:
    """main, follow_up and out are build/ directories on one file system; ledger roots such as build/e2e/x resolve
    against their parent. Scenario roots are hard-linked, not copied."""
    (out / "skillcheck/logs").mkdir(parents=True, exist_ok=True)
    rows = []
    for build, run, phases in ((follow_up, follow_up_run, FOLLOW_UP_PHASES), (main, main_run, MAIN_PHASES)):
        for row in ledger(build):
            if row.get("pass") != pass_id or row["phase"] not in phases:
                continue
            rows.append({**row, "run": run})
            source = build.parent / row["root"] if row.get("root") else None
            if source and row["status"] != "NOT_RUN" and source.is_dir():
                shutil.copytree(source, out.parent / row["root"], symlinks=True, copy_function=os.link)
            log = build / "skillcheck/logs" / f"{row['id']}.log"
            if log.is_file():
                shutil.copyfile(log, out / "skillcheck/logs" / log.name)
        shutil.copyfile(build / "skillcheck/ledger.jsonl", out / f"skillcheck/ledger-{run}.jsonl")
    for name in FROM_FOLLOW_UP:
        source = follow_up / name
        if source.is_dir():
            shutil.copytree(source, out / name, symlinks=True, copy_function=os.link)
        elif source.is_file():
            shutil.copyfile(source, out / name)
    (out / "skillcheck/ledger.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return rows


def runner_only(check: dict) -> bool:
    kind, *args = check["route"].split()
    return kind == "evidence" and bool(args) and args[0] in RUNNER_ONLY


def take_runner(report: dict, runner: dict | None, run: int, runner_rel: str) -> None:
    by_key = {(c["unit"], c["id"]): c for c in (runner or {}).get("checks", [])}
    for check in report["checks"]:
        if not runner_only(check):
            continue
        source = by_key.get((check["unit"], check["id"]))
        if source is None:
            check.update(outcome="NOT_RUN", evidence="",
                         observed=f"artifacts keep neither empty directories nor file modes, and run {run} has no "
                                  "runner evaluation of this check")
        else:
            check.update(outcome=source["outcome"], evidence=runner_rel,
                         observed=f"on the runner of run {run}, over its P1-P6 files: {source['observed']}")


def unexplained(runner: dict, downloaded: dict) -> list[str]:
    seen = {(c["unit"], c["id"]): c["outcome"] for c in downloaded["checks"]}
    return [f"{c['unit']}/{c['id']}: runner {c['outcome']}, downloaded {seen.get((c['unit'], c['id']))}"
            for c in runner["checks"] if c["route"].startswith("evidence ") and not runner_only(c)
            and seen.get((c["unit"], c["id"])) != c["outcome"]]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("main", type=Path, help="directory holding the main run's rebuilt build/")
    parser.add_argument("main_run", type=int)
    parser.add_argument("follow_up", type=Path, help="directory holding the follow-up run's rebuilt build/")
    parser.add_argument("follow_up_run", type=int)
    parser.add_argument("out", type=Path, help="new directory for the combined pass")
    parser.add_argument("--jar", type=Path, required=True, help="the production JAR both runs tested")
    parser.add_argument("--pass-id", default="final")
    options = parser.parse_args(argv)
    if options.out.exists():
        raise SystemExit(f"{options.out} exists")
    evidence.load_checks()
    catalog = json.loads(evidence.CATALOG.read_text())
    merge(options.main / "build", options.main_run, options.follow_up / "build", options.follow_up_run,
          options.out / "build", options.pass_id)
    for base in (options.main, options.out):
        jar = base / checks_artifacts.JAR
        jar.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(options.jar, jar)
    report = evidence.verify(catalog, evidence.Pass.load(options.out, options.pass_id))
    binary = evidence.sha256(options.jar.read_bytes())
    if report["reference"]["binarySha256"] != binary:
        raise SystemExit(f"the runs tested {report['reference']['binarySha256']}, not {binary}")
    path = options.main / "build/skillcheck/skill-verification.json"
    runner = json.loads(path.read_text()) if path.exists() else None
    runner_rel = f"skillcheck/skill-verification-{options.main_run}.json"
    if runner:
        shutil.copyfile(path, options.out / "build" / runner_rel)
        downloaded = evidence.verify(catalog, evidence.Pass.load(options.main, options.pass_id))
        for line in unexplained(runner, downloaded):
            print("differs between runner and download:", line)
    take_runner(report, runner, options.main_run, runner_rel)
    report["runs"] = {"P1-P2": options.follow_up_run, "P3-P6": options.main_run}
    out = options.out / "build/skillcheck/skill-verification.json"
    out.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n")
    counts: dict[str, int] = {}
    for item in report["checks"]:
        counts[item["outcome"]] = counts.get(item["outcome"], 0) + 1
    print(" ".join(f"{k}={v}" for k, v in sorted(counts.items())), "->", out)
    return 1 if counts.get("ERROR") else 0


if __name__ == "__main__":
    sys.exit(main())
