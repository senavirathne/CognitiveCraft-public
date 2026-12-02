"""SKILL-BLUEPRINT: the blueprint store's player journey through the real blueprint command."""
from __future__ import annotations

import json
import re

from run import family

LINE = r"blueprint=(?:[0-9a-f]{64}|none) status=[A-Z_]+|Blueprint unavailable"


def compact(data) -> str:
    return json.dumps(data, separators=(",", ":"))


def single(block: str) -> dict:
    """One cell of one block with its default properties."""
    return {"schema": 1, "dimensions": {"x": 1, "y": 1, "z": 1},
            "constraints": {"supportedGround": True, "nonHazardous": True, "perimeter": 0},
            "palette": [{"block": block, "properties": {}}], "cells": [{"x": 0, "y": 0, "z": 0, "palette": 0}]}


class Stored:
    def __init__(self, line: str):
        self.line = line
        match = re.search(r"blueprint=(\S+) status=(\S+)", line)
        self.ref, self.status = (match.group(1), match.group(2)) if match else ("", "")


def store(h, player: str, text: str) -> Stored:
    return Stored(h.command(player, "/aivillage kernel blueprint-store " + text, LINE))


def world_state(h, arena) -> tuple:
    players = h.snapshot()["players"]
    return h.container(arena["destination"]), tuple(tuple(sorted(players.get(p, {}).get("jobs", {})))
                                                    for p in ("PlayerA", "PlayerB"))


@family("SKILL-BLUEPRINT")
def blueprint(h, checks):
    from blueprints import body
    from fixtures import ARENA
    from suite import reconnect_players
    h.fresh(two=True)
    h.enroll("PlayerA", "Ada"), h.enroll("PlayerB", "Mira")
    root = set(h.client_snapshot("PlayerA")["tree"])
    legacy = {"enroll", "home", "food", "status", "stop", "say"}
    checks.expect("kernel-runtime/RG-001", "kernel" in root and legacy <= root and h.model_calls() == h.model_baseline,
                  f"root nodes {sorted(root)}; model calls {h.model_calls()}")
    before = world_state(h, ARENA)
    offset = len(h.events("PlayerA"))
    text = compact(body(5))
    first = store(h, "PlayerA", text)
    checks.expect("blueprint-store/RG-005", re.fullmatch("[0-9a-f]{64}", first.ref) and first.status == "STORED", first.line)
    other = store(h, "PlayerB", text)
    checks.expect("blueprint-store/RG-006", other.ref == first.ref and other.status == "STORED", other.line)
    reordered = json.dumps(dict(reversed(list(body(5).items()))), separators=(", ", ": "))
    equivalent = store(h, "PlayerA", reordered)
    checks.expect("blueprint-store/RG-007", equivalent.ref == first.ref and equivalent.status == "STORED", equivalent.line)
    invalid = store(h, "PlayerA", '{"schema":1,"dimensions":null}')
    checks.expect("blueprint-store/RG-008", invalid.ref == "none" and invalid.status == "INVALID_DATA", invalid.line)
    slab, torch, stone = (store(h, "PlayerA", compact(single(b))) for b in
                          ("minecraft:oak_slab", "minecraft:torch", "minecraft:stone"))
    checks.expect("blueprint-store/RG-009", slab.status == "STORED" and torch.status == "STORED"
                  and stone.ref == "none" and stone.status == "UNSUPPORTED_BLOCK",
                  f"{slab.line} | {torch.line} | {stone.line}")
    h.quiet(20)
    answers = [e["data"]["text"] for e in h.events("PlayerA")[offset:]
               if e["kind"] == "feedback" and re.fullmatch(LINE, e["data"]["text"])]
    checks.expect("kernel-commands/RG-014", len(answers) == 6, f"{len(answers)} answer lines for 6 commands")
    h.screenshot("PlayerA", "blueprints-stored", chat=True)
    after = world_state(h, ARENA)
    checks.expect("blueprint-store/RG-011", after == before, f"before {before} after {after}")
    h.stop("server")
    for player in ("PlayerA", "PlayerB"):
        h.wait(lambda: not h.action(player, "snapshot")["play"], "Server stop disconnect " + player)
    h.start("server")
    reconnect_players(h, ["PlayerA", "PlayerB"])
    again = store(h, "PlayerA", text)
    checks.expect("blueprint-store/RG-010", again.ref == first.ref and again.status == "STORED", again.line)
