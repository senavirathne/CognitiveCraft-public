"""W06. A player requests the output of an installed recipe by item, without its recipe key."""
from ek00 import A, B, check_identity, key, ordinary
from suite import UUID_PATTERN, atomic, player_inventory, require

SOURCE, DEST = [4, 201, 7], [9, 201, 7]
BLOCK, INGOT = "minecraft:iron_block", "minecraft:iron_ingot"


def slot(h, player, item, count):
    return h.wait(lambda: next((s["slot"] for s in h.client_snapshot(player)["slots"]
                               if s["playerInventory"] and s["item"] == item and s["count"] == count), None),
                  "Synchronized player inventory stack")


def demonstrate(h):
    # A separate vanilla craft establishes the legal grid and yield. Supply the second
    # block through a normal chest menu, keeping the demonstration output with B.
    held = slot(h, B, BLOCK, 2)
    require(h.client_snapshot(B)["menu"] == 0, "Inventory crafting grid required")
    h.action(B, "menu-click", slot=held)
    h.action(B, "menu-click", slot=1, right=True)
    h.action(B, "menu-click", slot=held)
    h.wait(lambda: any(r["slot"] == 0 and r["item"] == INGOT and r["count"] == 9
                       for r in h.client_snapshot(B)["slots"]), "One iron block yields nine ingots")
    h.action(B, "menu-click", slot=0, quick=True)
    h.wait(lambda: player_inventory(h, B, INGOT) == 9 and player_inventory(h, B, BLOCK) == 1,
           "Player took the actual whole batch")
    h.walk(B, SOURCE)
    h.action(B, "open", pos=SOURCE)
    h.wait(lambda: h.client_snapshot(B)["menu"] > 0, "Supply chest open")
    h.action(B, "menu-click", slot=slot(h, B, BLOCK, 1), quick=True)
    h.wait(lambda: h.container(SOURCE, BLOCK) == 1 and player_inventory(h, B, BLOCK) == 0,
           "Player stocked the remaining block")
    h.action(B, "close-menu")
    require(h.menu_count(B, SOURCE, BLOCK) == 1 and h.menu_count(A, DEST, INGOT) == 0,
            "Occupied or incomplete recipe fixture")


def public_predecessor(h):
    h.env["EK_ACTIVITY"] = "true"
    for marker in ("ek-custody", "ek-trace", "ek-movement"):
        (h.root/marker).touch()
    h.fresh(two=True)
    check_identity(h)
    h.enroll(A)
    h.console(["fill 4 200 6 8 200 12 minecraft:stone", "fill 4 201 6 8 201 12 minecraft:air",
               "setblock 4 201 7 minecraft:chest", "setblock 2 201 4 minecraft:air",
               "tp PlayerB 4.5 201 9.5", "give PlayerB minecraft:iron_block 2"])
    h.console(["deop PlayerA", "deop PlayerB"], lifecycle=True)
    ordinary(h)
    h.actions_active = True
    demonstrate(h)
    h.save_checkpoint()
    before = h.snapshot()
    calls = h.model_calls()
    points = " ".join(map(str, SOURCE+DEST))
    command = f"/aivillage kernel production-activity {h.citizens[A]} iron-ingot 8 {points}"
    answer = h.command(A, command, "activity="+UUID_PATTERN)
    h.quiet(40)
    after = h.snapshot()
    require(answer.endswith(" accepted=false reason=REQUEST_INVALID"), "Predecessor disposition changed")
    for frame in (before, after):
        worker, = [r for r in frame["actors"] if r["uuid"] == h.entities[A]]
        require(frame["containers"][key(SOURCE)] == {BLOCK:1} and not frame["containers"][key(DEST)]
                and not worker["inventory"], "Unexpected predecessor effect")
    require(calls == h.model_calls() and h.menu_count(B, SOURCE, BLOCK) == 1
            and h.menu_count(A, DEST, INGOT) == 0 and player_inventory(h, B, INGOT) == 9,
            "Unexpected production or inference")
    h.save_checkpoint()
    evidence = {"outcome":"observed failure", "command":command, "reply":answer,
                "worker":h.entities[A], "players":h.players, "start":before["time"], "end":after["time"],
                "source":SOURCE, "destination":DEST, "calls":calls}
    atomic(h.root/"public-request.json", evidence)
    return evidence
