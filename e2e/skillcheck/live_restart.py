"""SKILL-RESTART: what a clean restart keeps and what it must never change."""
from __future__ import annotations

import re

from run import family

ROSTER = re.compile(r"(?:citizens=\[|, )([^,\]]+?) id=([0-9a-f-]{36})")
STATE = ("bootstrap/v1/state.json", "bootstrap/v1/state.legacy-v1.json", "jobs/v1/state.jsonl")


def roster(h, player) -> set:
    return set(ROSTER.findall(h.command(player, "/aivillage kernel citizens", "citizens=")))


def stop(h):
    h.stop("server")
    for player in ("PlayerA", "PlayerB"):
        h.wait(lambda: not h.action(player, "snapshot")["play"], "Server stop disconnect " + player)


@family("SKILL-RESTART")
def restart(h, checks):
    from suite import reconnect_players
    h.fresh(two=True, known=True)
    data = h.root / "server/game/world/data/cognitivecraft"
    before = {p: roster(h, p) for p in ("PlayerA", "PlayerB")}
    stop(h)
    saved = {rel: (data / rel).read_bytes() for rel in STATE if (data / rel).is_file()}
    h.start("server")
    reconnect_players(h, ["PlayerA", "PlayerB"])
    after = {p: roster(h, p) for p in ("PlayerA", "PlayerB")}
    checks.expect("kernel-runtime/RG-002", after == before, f"before {before} after {after}")
    calls = h.model_calls()
    h.quiet(40)
    calls_after = h.model_calls()
    stop(h)
    changed = [rel for rel, data_bytes in saved.items() if (data / rel).read_bytes() != data_bytes]
    checks.expect("kernel-runtime/RG-003", not changed and calls_after == calls and len(saved) == len(STATE),
                  f"changed {changed}; files {sorted(saved)}; model calls {calls} -> {calls_after}")
    h.start("server")
    reconnect_players(h, ["PlayerA", "PlayerB"])
    citizen = h.citizens["PlayerA"]
    renamed = h.command("PlayerA", f"/aivillage kernel name {citizen} Ada Restarted", r"citizen=|Name: ")
    checks.expect("kernel-runtime/RG-004", renamed.startswith(f"citizen={citizen} name=Ada Restarted"), renamed)
