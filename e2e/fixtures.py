"""Bounded elevated test setup. Never called while an action under test is active."""
from __future__ import annotations

import json
import hashlib
import shutil
import time
from pathlib import Path

ARENA = {"floorY": 200, "bounds": [-2, 199, -2, 22, 205, 16],
         "spawnA": [2.5, 201, 5.5], "spawnB": [15.5, 201, 5.5],
         "penA": [1, 201, 1, 3, 203, 4], "penB": [14, 201, 1, 16, 203, 4],
         "gateA": [2, 201, 4], "gateB": [15, 201, 4],
         "source": [6, 201, 6, 7, 201, 8], "destination": [9, 201, 7],
         "reuseSource": [6, 201, 10, 7, 201, 12], "reuseDestination": [7, 201, 9],
         "destinationB": [17, 201, 7], "partialDestination": [18, 201, 10],
         "unreachableDestination": [20, 201, 13], "matureUnits": 6, "reuseUnits": 6}


def wait_for_placement_clearance(h, target, deadline):
    """Observe initial fixture clearance; never control or move an entity."""
    if h.actions_active:
        raise AssertionError("Placement fixture clearance is setup before gameplay")
    if not isinstance(target, (list, tuple)) or len(target) != 3 or any(type(v) is not int for v in target):
        raise ValueError("Exact observed fixture coordinate required")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Existing placement preparation deadline exhausted")
    key = ",".join(map(str, target))

    def clear():
        state = h.snapshot()
        columns = state.get("placementColumnsClear", {})
        if not isinstance(columns, dict) or len(columns) > 512:
            raise ValueError("Bounded native fixture clearance grid required")
        if columns.get(key) is not True:
            return None
        tick = state.get("gameTick")
        if type(tick) is not int or tick < 0:
            raise ValueError("Native fixture observation tick required")
        return {"target": list(target), "clear": True, "columnHeight": 3,
                "gameTick": tick, "observedAt": state.get("time"),
                "actors": state.get("actors", [])}

    return h.wait(clear, "Native initial placement-column clearance " + key, remaining)


def commands(two: bool = True, legacy: bool = False, *, field: bool = False) -> list[str]:
    result = ["gamerule minecraft:mob_griefing true", "gamerule minecraft:do_mob_spawning false",
              "gamerule minecraft:random_tick_speed 0", "gamerule minecraft:do_daylight_cycle false",
              "time set day", "setworldspawn 2 201 5", "fill -2 200 -2 22 200 16 minecraft:stone",
              "fill -2 201 -2 22 205 -2 minecraft:glass", "fill -2 201 16 22 205 16 minecraft:glass",
              "fill -2 201 -2 -2 205 16 minecraft:glass", "fill 22 201 -2 22 205 16 minecraft:glass",
              "fill -2 206 -2 22 206 16 minecraft:glass",
              "fill -1 199 -1 21 199 15 minecraft:sea_lantern"]
    for x in ([1, 14] if two else [1]):
        result += [f"fill {x} 201 1 {x+2} 202 1 minecraft:oak_fence",
                   f"fill {x} 201 1 {x} 202 4 minecraft:oak_fence",
                   f"fill {x+2} 201 1 {x+2} 202 4 minecraft:oak_fence",
                   f"fill {x} 201 4 {x+2} 202 4 minecraft:oak_fence",
                   f"setblock {x+1} 201 4 minecraft:oak_fence_gate[facing=south,open=false]",
                   f"setblock {x+1} 202 4 minecraft:air",
                   f"summon minecraft:villager {x+1}.5 201 2.5 {{PersistenceRequired:1b}}"]
    for x in (6, 7):
        for z in (6, 7, 8, 10, 11, 12):
            result += [f"setblock {x} 200 {z} minecraft:farmland[moisture=7]",
                       f"setblock {x} 201 {z} minecraft:wheat[age=7]"]
    # Hydrate the crops while keeping the supplied walking surface continuous.
    # Open water holes let random harvest drops sink below physical pickup reach.
    result += ["setblock 8 200 7 minecraft:stone_brick_slab[type=top,waterlogged=true]",
               "setblock 8 200 11 minecraft:stone_brick_slab[type=top,waterlogged=true]",
               "setblock 9 201 7 minecraft:chest", "setblock 7 201 9 minecraft:chest",
               "setblock 17 201 7 minecraft:chest", "setblock 4 200 10 minecraft:farmland[moisture=7]",
               "setblock 4 201 10 minecraft:wheat[age=2]",
               'setblock 18 201 10 minecraft:chest{Items:[{Slot:0b,id:"minecraft:wheat",count:3}]}',
               "fill 11 201 9 11 202 10 minecraft:stone",
               "fill 19 201 12 21 204 14 minecraft:stone",
               "setblock 20 201 13 minecraft:chest", "setblock 20 202 13 minecraft:air"]
    if field:
        # No inventory grants, stored skills, mature test crops or loose items.
        # The players obtain seeds and fertilizer from native terrain blocks.
        result = [line for line in result if "Items:" not in line and "minecraft:wheat[age=7]" not in line]
        result += [f"setblock {x} 201 {z} minecraft:wheat[age=2]" for x,z in ((6,6),(7,8),(7,10),(6,12))]
        result += ["setblock 7 201 12 minecraft:wheat[age=7]",
                   "fill 0 201 15 17 204 15 minecraft:glass",
                   "fill 0 204 14 17 204 14 minecraft:glass"]
        # Open-front stalls keep the dispensed item in ordinary pickup reach.
        result += [f"fill {x} 201 14 {x} 203 14 minecraft:glass" for x in range(0, 17, 2)]
        result += [f"setblock {x} 201 14 minecraft:composter[level=8]" for x in range(1, 17, 2)]
    if legacy:
        result += ["setblock 10 201 7 minecraft:crafting_table",
                   "fill 23 200 5 62 200 7 minecraft:stone",
                   "fill 23 201 4 62 203 4 minecraft:glass",
                   "fill 23 201 8 62 203 8 minecraft:glass",
                   "fill 63 201 4 63 203 8 minecraft:glass",
                   "fill 23 204 4 63 204 8 minecraft:glass",
                   "fill 22 201 5 22 202 7 minecraft:air"]
    return result


def write(root: Path, kind: str) -> None:
    fixture = {"kind":kind, **ARENA}
    if kind == "EK00":
        fixture.update(seed=6031700, source=[6,201,6]*2, reuseSource=[6,201,12]*2,
                       matureUnits=0, reuseUnits=0, donor=[7,201,12], reuseDestination=ARENA["destination"])
    (root / "fixture.json").write_text(json.dumps(fixture, indent=2) + "\n")


def legacy_identity_fixture(game: Path, citizen_id: str) -> dict:
    """Create an exact schema-1 intake in a stopped certified world copy, before play."""
    domain = game / "world/data/cognitivecraft"
    identities = domain / "citizens/v1/state.json"
    journal = domain / "bootstrap/v1/state.json"
    citizens = json.loads(identities.read_text())
    current = json.loads(journal.read_text())
    row = next(c for c in citizens["citizens"] if c["citizenId"] == citizen_id)
    backup = game / "e2e-compatibility-originals"
    backup.mkdir()
    for directory in (identities.parent, journal.parent):
        for path in directory.glob("state*.json"):
            shutil.copy2(path, backup / (directory.parent.name + "-" + path.name))
            if path != identities and path != journal:
                path.unlink()
    citizens.pop("bootstrapMigration", None)
    identities.write_text(json.dumps(citizens, sort_keys=True, separators=(",", ":")))
    legacy = {"schema": 1, "worldId": current["worldId"], "revision": current["revision"],
              "enrollment": {key: row[key] for key in ("citizenId", "entityId", "dimension", "principal", "scopeWorld", "scopeDomain")},
              "runs": current["runs"]}
    original = json.dumps(legacy, sort_keys=True, separators=(",", ":")).encode()
    journal.write_bytes(original)
    proof = {"schemaBefore": 1, "identitySchema": citizens["schema"], "citizen": citizen_id,
             "name": row.get("name"), "entity": row["entityId"], "principal": row["principal"],
             "world": current["worldId"], "originalSha256": hashlib.sha256(original).hexdigest(),
             "certifiedKnowledgeUnchanged": True, "createdBeforeServerStart": True}
    (game.parent.parent / "compatibility-fixture.json").write_text(json.dumps(proof, indent=2) + "\n")
    return proof
