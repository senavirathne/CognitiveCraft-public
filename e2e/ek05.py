"""W05. Ordinary players register two stores, request existing stock and challenge attribution."""
import math
import re
import shutil
import time
import uuid

from ek00 import A, B, check_identity, key, ordinary, select
from suite import DENIED_PATTERN, UUID_PATTERN, atomic, require

SOURCE, DEST = [2, 201, 8], [15, 201, 8]
PUBLIC = "minecraft:clay_ball"
STORAGE = "/aivillage kernel storage "
LOGISTICS = "/aivillage kernel logistics "


def store(h, player, pos, kind, role, permission):
    h.action(player, "look", pos=pos)
    h.quiet(10)
    selection = h.command(player, STORAGE+f"register {kind} {role} Carry {role}",
                          r"^Storage selection=.*type="+kind)
    token = re.search("selection=("+UUID_PATTERN+")", selection)[1]
    confirmed = h.command(player, STORAGE+"confirm "+token, "^Storage registered=.*state=VERIFIED_LIVE")
    ident = re.search("registered=("+UUID_PATTERN+")", confirmed)[1]
    h.command(player, STORAGE+f"share {ident} {permission} player {h.players[A]}", "^Storage GRANT="+ident)
    return ident


def stock(h, item):
    frame = h.snapshot()
    carrier = next(r for r in frame["actors"] if r["uuid"] == h.entities[A])
    return [frame["containers"][key(SOURCE)].get(item, 0), carrier["inventory"].get(item, 0),
            frame["containers"][key(DEST)].get(item, 0)]


def menus(h, item, source, destination):
    require(h.menu_count(A, SOURCE, item) == source and h.menu_count(B, DEST, item) == destination,
            "Player menus disagree with endpoint counts")


def prepare(h, item, tools=False):
    h.env.update(EK_LOGISTICS="true", EK_STORAGE_REGISTRATION="true", EK_SAVED_COURIER="true")
    for marker in ("ek-custody", "ek-trace", "ek-movement"):
        (h.root/marker).touch()
    h.fresh(two=True)
    check_identity(h)
    h.enroll(A, "Ada")
    h.enroll(B, "Bea")
    # Only starting stock. The carrier's three and the destination's two are unrelated to the order.
    h.console([
        'setblock 2 201 8 minecraft:chest{Items:[{Slot:0b,id:"'+item+'",count:10}]}',
        'setblock 15 201 8 minecraft:barrel{Items:[{Slot:0b,id:"'+item+'",count:2}]}',
        'data modify entity '+h.entities[A]+' Inventory set value [{id:"'+item+'",count:3}]',
        "setblock 2 201 4 minecraft:air", "setblock 15 201 4 minecraft:air",
        "fill 4 200 6 8 200 12 minecraft:stone", "fill 4 201 6 8 201 12 minecraft:air",
        "fill 11 201 9 11 202 10 minecraft:air",
        "tp PlayerA 2.5 201 10.5 180 29", "tp PlayerB 15.5 201 9.8 180 41"])
    if tools:
        h.console(["give PlayerB minecraft:stone 27", "give PlayerB minecraft:iron_axe 1"])
    h.console(["deop PlayerA", "deop PlayerB"], lifecycle=True)
    ordinary(h)
    h.actions_active = True
    require(stock(h, item) == [10, 3, 2], "Wrong starting stock")
    stores = [store(h, A, SOURCE, "chest", "materials", "withdraw"),
              store(h, B, DEST, "barrel", "output", "deposit")]
    menus(h, item, 10, 2)
    h.save_checkpoint()
    close(h, "prepared")
    return stores


def close(h, label, hard=False):
    h.stop("server", hard=hard)
    for player in (A, B):
        h.wait(lambda: not h.action(player, "snapshot")["play"], "Server disconnected clients")
    (h.root/"server/game").rename(h.root/label)


def restore(h, label):
    shutil.copytree(h.root/label, h.root/"server/game")
    for component in ("server", A, B):
        h.start(component)
    check_identity(h)
    ordinary(h)


def status(h, job, player=A):
    reply = h.command(player, LOGISTICS+"status "+job, "^Logistics job="+job)
    return dict(field.split("=",1) for field in reply.split()[1:])


def credit(h, job, count):
    def published():
        current = h.snapshot()["players"].get(A, {}).get("jobs", {}).get(job)
        return current and current["state"] == "SUCCEEDED" and current["fulfilled"] == count

    h.wait(published, "Live courier credit on the original job", 75)
    current = status(h, job)
    require(current["settled"] == current["fulfilled"] == str(count), "Wrong original delivery credit")
    return current


def edit(h, item):
    h.action(B, "open", pos=DEST)
    def slot(player):
        snap = h.client_snapshot(B)
        return next((s["slot"] for s in snap["slots"] if snap["menu"] > 0 and s["playerInventory"] == player
                     and s["item"] == item and s["count"] == 6), None)
    for carrying, total in ((False, 0), (True, 6)):
        found = h.wait(lambda: (s,) if (s := slot(carrying)) is not None else None, "Menu slot carrying six")
        h.action(B, "menu-click", slot=found[0], quick=True)
        h.wait(lambda: stock(h, item) == [6, 3, total], "PlayerB moved the identical stack")
        h.screenshot(B, "edited-"+str(total))
    h.action(B, "close-menu")


def transfer(h, item, name, stores):
    case = dict(item=item, players=h.players, citizens=h.citizens, actors=h.entities, stores=stores,
                proposal=str(uuid.uuid4()), requested=4, name=name)
    try:
        restore(h, "prepared")
        require(stock(h, item) == [10,3,2], "Twin did not retain original participant stock")
        text = LOGISTICS+f'transfer-existing {case["proposal"]} {h.citizens[A]} {stores[0]} {stores[1]} "{item}" 4'
        case["start"] = time.time_ns()//1_000_000
        response = h.command(A, text, "^Logistics admitted=|unavailable|denied")
        require("admitted=true" in response, response)
        job = case["job"] = re.search("job=("+UUID_PATTERN+")",response)[1]
        h.command(B, LOGISTICS+"status "+job, DENIED_PATTERN)
        h.wait(lambda: stock(h, item) == [6,3,6], "Transfer of exactly four through the carrier", 75)
        case["live"] = credit(h, job, 0)
        require(case["live"]["evidence"].startswith("journal-awaiting-saves:"), "Unproven transfer")
        if name == "edited":
            edit(h, item)
        menus(h, item, 6, 6)
        h.save_checkpoint()
        close(h, name+"-saved")
        restore(h, name+"-saved")
        require(stock(h, item) == [6,3,6], "Participant images changed on restart")
        if name == "edited":
            h.quiet(100)
            case["restored"] = status(h,job)
            require(case["restored"]["settled"] == case["restored"]["fulfilled"] == "0", "False credit")
        else:
            case["restored"] = credit(h, job, 4)
        menus(h, item, 6, 6)
        h.save_checkpoint()
        close(h, name+"-settled")
        return job
    finally:
        atomic(h.root/"cases"/h.family/(name+".json"),case)


def public(h):
    stores = prepare(h, PUBLIC)
    return {name:transfer(h, PUBLIC, name, stores) for name in ("intact","edited")}


def move_stack(h, item, count, into):
    h.action(B, "open", pos=DEST)
    def find_slot():
        state = h.client_snapshot(B)
        return next((s for s in state["slots"] if state["menu"] > 0 and s["playerInventory"] == into
                     and s["item"] == item and s["count"] == count), None)
    selected = h.wait(find_slot, "PlayerB has access to stock")
    h.action(B, "menu-click", slot=selected["slot"], quick=True)
    h.wait(lambda: h.container(DEST, item) == (count if into else 0), "Relocated old stock")
    h.action(B, "close-menu")


def collect_barrel(h):
    # The block can land outside pickup range of its former cell. Each observation
    # may steer one short walk. Only the player's inventory confirms pickup.
    state = h.client_snapshot(B)
    carried = sum(s["count"] for s in state["slots"] if s["playerInventory"] and s["item"] == "minecraft:barrel")
    if carried:
        return carried == 1
    loose = [d for d in h.snapshot()["drops"] if d["item"] == "minecraft:barrel" and d["count"] == 1]
    if len(loose) == 1:
        drop = loose[0]
        visible = next((e for e in state["entities"] if e["type"] == "minecraft:item"
                        and e["uuid"] == drop["uuid"] and e["networkId"] == drop["networkId"]), None)
        if visible:
            x, _, z = visible["pos"]
            dx, dz = x - state["pos"][0], z - state["pos"][2]
            distance = math.hypot(dx, dz)
            if distance > .6:
                h.action(B, "move", yaw=math.degrees(math.atan2(-dx, dz)), ticks=min(4, int(distance / .22)))
    return False


def obstruct(h, name, item):
    move_stack(h, item, 2, False)
    if name == "full":
        h.action(B, "open", pos=DEST)
        state = h.wait(lambda: (s if (s := h.client_snapshot(B))["menu"] > 0 else None), "Inspect empty barrel")
        stone = next(s for s in state["slots"] if s["playerInventory"] and s["item"] == "minecraft:stone")
        h.action(B, "menu-click", slot=stone["slot"])
        for slot in range(27):
            h.action(B, "menu-click", slot=slot, right=True)
        h.action(B, "close-menu")
        h.wait(lambda: h.container(DEST, "minecraft:stone") == 27 and
               len(h.snapshot()["containerSlots"][key(DEST)]) == 27, "Player filled last slot")
        return
    select(h, B, "minecraft:iron_axe")
    h.action(B, "look", pos=DEST)
    h.action(B, "break", pos=DEST)
    h.wait(lambda: "minecraft:air" in h.snapshot()["blocks"][key(DEST)], "Removed original barrel")
    h.walk(B, DEST, reach=.6)
    h.wait(lambda: collect_barrel(h), "Player collected the barrel")
    h.action(B, "stop-move")
    h.walk(B, [15,201,11], reach=.8)
    select(h, B, "minecraft:barrel")
    h.action(B, "look", pos=[15,200,8])
    h.action(B, "place", pos=[15,200,8])
    h.wait(lambda: "minecraft:barrel" in h.snapshot()["blocks"][key(DEST)], "Replaced barrel at same position")
    move_stack(h, item, 2, True)


def request(h, case, player):
    proposal = str(uuid.uuid4())
    source, dest = case["stores"]
    text = LOGISTICS+f'transfer-existing {proposal} {h.citizens[player]} {source} {dest} "{case["item"]}" {case["requested"]}'
    admission = h.command(player, text, r"^Logistics |unavailable|Unavailable|refused|changed|^Current .* required$")
    found = re.search("admitted=true job=("+UUID_PATTERN+")", admission)
    case["orders"][player] = dict(proposal=proposal, response=admission, job=found[1] if found else None)
    return case["orders"][player]["job"]


def terminal(h, player, job):
    def reached():
        current = h.snapshot()["players"].get(player, {}).get("jobs", {}).get(job)
        return current and current["state"] in ("SUCCEEDED", "FAILED", "INTERRUPTED", "CANCELLED")
    h.wait(reached, "Terminal state of authorized order", 120)
    return status(h, job, player)


def challenge(h, item, name, stores):
    case = dict(item=item, players=h.players, citizens=h.citizens, actors=h.entities, stores=stores,
                orders={}, requested=8 if name == "competing" else 4, name=name)
    try:
        restore(h, "prepared")
        require(stock(h, item) == [10,3,2], "Wrong starting participants")
        if name in ("full", "replacement"):
            obstruct(h, name, item)
        if name == "competing":
            for player, permission, store_id in ((A,"withdraw",stores[0]), (B,"deposit",stores[1])):
                h.command(player, STORAGE+f"share {store_id} {permission} player {h.players[B]}", "^Storage GRANT=")
        menus(h, item, 10, 0 if name == "full" else 2)
        job = request(h, case, A)
        require(job or name == "replacement", case["orders"][A]["response"])
        if name == "competing":
            request(h, case, B)
        if name == "revoked":
            h.wait(lambda: stock(h, item) == [6,7,2], "Original carrier has four", 75)
            h.command(B, STORAGE+f"revoke {stores[1]} deposit player {h.players[A]}", "^Storage REVOKE=")
        case["live"] = {p:terminal(h, p, r["job"]) for p,r in case["orders"].items() if r["job"]}
        if name == "cut":
            require(stock(h, item) == [6,3,6] and case["live"][A]["settled"] == "0"
                    and case["live"][A]["evidence"].startswith("journal-awaiting-saves:"), "Missed physical cut")
            close(h, name+"-saved", hard=True)
        else:
            h.quiet(60)
            source, _, dest = stock(h, item)
            menus(h, item, source, dest)
            h.save_checkpoint()
            close(h, name+"-saved")
        restore(h, name+"-saved")
        h.quiet(100)
        case["restored"] = {p:status(h, r["job"], p) for p,r in case["orders"].items() if r["job"]}
        source, _, dest = stock(h, item)
        menus(h, item, source, dest)
        h.save_checkpoint()
        close(h, name+"-settled")
        return case["orders"]
    finally:
        atomic(h.root/"cases"/h.family/(name+".json"), case)


def trials(h, selection):
    item = selection["item"]
    stores = prepare(h, item, tools=True)
    results = {name:challenge(h, item, name, stores)
               for name in ("revoked", "cut", "replacement", "full", "competing")}
    results.update({name:transfer(h, item, name, stores) for name in ("intact", "edited")})
    return results
