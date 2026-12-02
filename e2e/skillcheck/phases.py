#!/usr/bin/env python3
"""Run the real-gameplay scenarios one at a time, in priority order, and record each in a ledger.

Every command below already exists in this repository's workflows (plus e2e/skillcheck/run.py and
evidence.py). Each step gets the timeout of the workflow job that owns it; the time guard skips a step
whose measured duration no longer fits the budget of this invocation.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[2]
OUT = "build/skillcheck"
SEED = "build/e2e-certified-seed"
PROJECT_PREFIX = "cognitivecraft-e2e-"


@dataclass(frozen=True)
class Step:
    phase: str
    id: str
    minutes: float                      # measured duration, read by the time guard
    timeout: float                      # minutes, from the owning workflow job
    commands: tuple[tuple[str, ...], ...]
    root: str | None = None             # evidence root, cleared before the step
    when: Callable[[], bool] | None = field(default=None, compare=False)


def python(*args: str) -> tuple[str, ...]:
    return ("python3", *args)


def shell(script: str) -> tuple[str, ...]:
    return ("bash", "-c", script)


def suite(profile: str, root: str, seeded: bool = False, compose: bool = False) -> tuple[str, ...]:
    return python("e2e/suite.py", "--profile", profile, "--root", root,
                  *(("--topology", "compose") if compose else ()), *(("--seed", SEED) if seeded else ()))


def committed_arena_compatible() -> bool:
    path = ROOT / OUT / "environment-compatible.txt"
    return path.exists() and "compatible=true" in path.read_text()


QUALIFY = f"""set -e
q={OUT}/qualification; rm -rf "$q"; mkdir -p "$q"
for r in acceptance-smoke acquire deterministic nlu resilience lifecycle; do
  [ -d build/e2e/$r ] && cp -a build/e2e/$r "$q/$r"
done
for m in core providers fabric; do mkdir -p "$q/$m" && cp -a $m/build/test-results/test "$q/$m/"; done
python3 e2e/qualify.py "$q"
"""

COLLECT = f"""set -e
c={OUT}/generalization-records; rm -rf "$c"; mkdir -p "$c/e2e" "$c/generalization"
cp -a build/e2e/generalization "$c/e2e/"
cp -a build/generalization/integration-baseline.json "$c/generalization/"
python3 scripts/verify-integration.py collect --directory "$c"
"""

RB_UNITS = [  # unit, measured minutes, workflow timeout
    ("rb001", 9, 45), ("rb002", 7, 45), ("rb003", 7, 45), ("rb004", 9, 45), ("rb005", 20, 60),
    ("rb006a", 6, 45), ("rb006b", 22, 55), ("rb007", 12, 60), ("rb008", 9, 60),
]
D_JOURNEYS = [("d01", 10), ("d02", 6), ("d03", 8), ("d04", 9), ("d05", 9)]
GENERALIZATION = [("oak", 9), ("craft", 22), ("facility", 13), ("birch", 10), ("blueprint", 7)]


def rb_steps() -> list[Step]:
    steps = []
    for unit, minutes, timeout in RB_UNITS:
        verifier = f"scripts/verify-{unit}.py"
        steps.append(Step("P3", f"{unit}-junit", 0.1, 5, (python(verifier, "junit"),)))
        steps.append(Step("P3", f"{unit}-identity", 0.1, 5, (python(verifier, "identity"),)))
        if unit == "rb004":
            steps.append(Step("P3", "rb004-wire-probe", 1, 10, (
                ("java", "--class-path", "fabric/build/libs/ai-villages-0.1.0.jar:build/server-sdk/libs/*",
                 "tools/needle/AxeWireProbe.java", "build/needle", "build/rb004-evidence"),)))
        steps.append(Step("P3", unit, minutes, timeout, (suite(unit, f"build/e2e/{unit}"),), root=f"build/e2e/{unit}"))
        steps.append(Step("P3", f"{unit}-client", 0.1, 5, (python(verifier, "client"),)))
    return steps


STEPS: list[Step] = [
    Step("P1", "environment-compatible", 0.1, 5,
         (shell(f"mkdir -p {OUT} && python3 e2e/environment.py compatible | tee {OUT}/environment-compatible.txt"),)),
    Step("P1", "environment", 3, 45, (python("e2e/environment.py", "restore"),
                                       python("e2e/suite.py", "--profile", "environment", "--root",
                                              "build/e2e/committed-environment", "--seed", "build/e2e-restored-seed")),
         root="build/e2e/committed-environment", when=committed_arena_compatible),
    Step("P1", "smoke", 2, 25, (suite("smoke", "build/e2e/acceptance-smoke", compose=True),),
         root="build/e2e/acceptance-smoke"),
    Step("P1", "acquire", 6, 45, (
        shell("mkdir -p build/e2e/acquire && free -m > build/e2e/acquire/host-memory.txt"
              " && lscpu > build/e2e/acquire/host-cpu.txt"),
        suite("acquire", "build/e2e/acquire", seeded=True)), root="build/e2e/acquire"),
    *[Step("P1", tier, minutes, 45, (suite(tier, f"build/e2e/{tier}", seeded=True),), root=f"build/e2e/{tier}")
      for tier, minutes in (("deterministic", 20), ("nlu", 3), ("resilience", 5), ("lifecycle", 3))],
    Step("P1", "qualification", 1, 10, (shell(QUALIFY),)),
    Step("P2", "skill-live", 30, 90, (python("e2e/skillcheck/run.py", "--root", "build/e2e/skillcheck",
                                             "--seed", SEED),), root="build/e2e/skillcheck"),
    *rb_steps(),
    *[Step("P4", journey, minutes, 45, (suite(journey, f"build/e2e/{journey}"),), root=f"build/e2e/{journey}")
      for journey, minutes in D_JOURNEYS],
    Step("P5", "rb006b-placement", 20, 45, (suite("rb006b-placement", "build/e2e/rb006b-placement"),),
         root="build/e2e/rb006b-placement"),
    Step("P5", "rb006b-placement-client", 0.1, 5, (python("scripts/verify-world-placement.py", "client"),)),
    Step("P5", "dropped-logs", 12, 65, (python("e2e/dropped_logs.py", "--root", "build/e2e/dropped-logs"),),
         root="build/e2e/dropped-logs"),
    Step("P5", "dropped-logs-client", 0.1, 5, (python("scripts/verify-dropped-logs.py", "client"),)),
    Step("P5", "vertical-logs", 13, 65, (python("e2e/vertical_logs.py", "--root", "build/e2e/vertical"),),
         root="build/e2e/vertical"),
    Step("P5", "vertical-logs-client", 0.1, 5, (python("scripts/verify-vertical-logs.py", "client"),)),
    Step("P6", "generalization-freeze", 0.5, 10, (
        shell("rm -f build/generalization/integration-baseline.json"),
        python("scripts/verify-integration.py", "freeze"), python("scripts/verify-generalization.py", "junit"),
        python("scripts/verify-integration.py", "baseline"))),
    *[Step("P6", f"generalization-{group}", minutes, 120,
           (python("e2e/generalization.py", "--group", group, "--root", f"build/e2e/generalization/{group}"),),
           root=f"build/e2e/generalization/{group}") for group, minutes in GENERALIZATION],
    Step("P6", "generalization-collect", 0.5, 10, (shell(COLLECT),)),
    Step("P7", "skill-evidence", 2, 30, (python("e2e/skillcheck/evidence.py", "--out",
                                                f"{OUT}/skill-verification.json"),)),
]


def select(steps: list[Step], phases: list[str] | None = None, only: list[str] | None = None) -> list[Step]:
    return [s for s in steps if (not phases or s.phase in phases) and (not only or s.id in only)]


def remove_leftovers() -> None:
    """Containers, volumes and networks of an earlier interrupted scenario hold port 11434 and disk."""
    for kind, listing in (("container", ["docker", "ps", "-aq"]), ("volume", ["docker", "volume", "ls", "-q"]),
                          ("network", ["docker", "network", "ls", "-q"])):
        names = subprocess.run(listing + ["--filter", "name=" + PROJECT_PREFIX], capture_output=True, text=True).stdout.split()
        if names:
            removal = ["docker", "rm", "-f"] if kind == "container" else ["docker", kind, "rm"]
            subprocess.run(removal + names, capture_output=True)


def execute(command: tuple[str, ...], log, timeout_s: float, cwd: Path, env: dict | None = None) -> int | None:
    """Exit code, or None when the timeout stopped the command (interrupt first, then kill)."""
    process = subprocess.Popen(command, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                               env=env)
    try:
        return process.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        for sig, grace in ((signal.SIGINT, 60), (signal.SIGKILL, 10)):
            try:
                os.killpg(process.pid, sig)
                process.wait(timeout=grace)
                break
            except (ProcessLookupError, subprocess.TimeoutExpired):
                continue
        return None


def recorded(ledger: Path, pass_id: str) -> set[str]:
    if not ledger.exists():
        return set()
    rows = [json.loads(line) for line in ledger.read_text().splitlines() if line.strip()]
    return {r["id"] for r in rows if r.get("pass") == pass_id and r["status"] != "NOT_RUN"}


def run_steps(steps: list[Step], *, ledger: Path, logs: Path, pass_id: str, budget_minutes: float,
              resume: bool = False, cwd: Path = ROOT, cleanup: Callable[[], None] = remove_leftovers,
              clock: Callable[[], float] | None = None) -> list[dict]:
    clock = clock or time.monotonic
    start = clock()
    done = recorded(ledger, pass_id) if resume else set()
    env = {**os.environ, "SKILLCHECK_PASS": pass_id}  # read by evidence.py in P7
    ledger.parent.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    rows = []
    for step in steps:
        if step.id in done:
            continue
        row = {"pass": pass_id, "phase": step.phase, "id": step.id, "root": step.root,
               "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        remaining = budget_minutes - (clock() - start) / 60
        if step.when is not None and not step.when():
            row.update(status="NOT_RUN", reason="condition not met")
        elif step.minutes > remaining:
            row.update(status="NOT_RUN", reason=f"time guard: needs {step.minutes} min, {remaining:.0f} min left")
        else:
            cleanup()
            if step.root:
                shutil.rmtree(cwd / step.root, ignore_errors=True)
            began, codes = clock(), []
            with (logs / f"{step.id}.log").open("w") as log:
                for command in step.commands:
                    log.write("$ " + " ".join(command) + "\n")
                    log.flush()
                    left = step.timeout * 60 - (clock() - began)
                    codes.append(execute(command, log, max(left, 1), cwd, env) if left > 0 else None)
                    if codes[-1] is None:
                        break
            failed = next((c for c in codes if c), 0)
            row.update(status="TIMEOUT" if None in codes else "FAIL" if failed else "PASS",
                       exit=failed, seconds=round(clock() - began))
        with ledger.open("a") as handle:
            handle.write(json.dumps(row) + "\n")
        rows.append(row)
        print(f"{step.phase} {step.id}: {row['status']}" + (f" ({row.get('reason')})" if row.get("reason") else ""),
              flush=True)
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--phase", action="append", help="P1 … P7; repeat to select several")
    parser.add_argument("--only", help="comma-separated step ids")
    parser.add_argument("--pass-id", default=os.environ.get("SKILLCHECK_PASS", time.strftime("%Y%m%d")))
    parser.add_argument("--budget-minutes", type=float, default=110.0)
    parser.add_argument("--resume", action="store_true", help="skip steps already recorded in this pass")
    parser.add_argument("--list", action="store_true", help="print the selected steps and exit")
    options = parser.parse_args(argv)
    steps = select(STEPS, options.phase, options.only.split(",") if options.only else None)
    if options.list:
        for step in steps:
            print(f"{step.phase} {step.id} ~{step.minutes} min (timeout {step.timeout})")
        return 0
    rows = run_steps(steps, ledger=ROOT / OUT / "ledger.jsonl", logs=ROOT / OUT / "logs", pass_id=options.pass_id,
                     budget_minutes=options.budget_minutes, resume=options.resume)
    return 1 if any(r["status"] in ("FAIL", "TIMEOUT") for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
