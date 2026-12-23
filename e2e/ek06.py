"""W06. A player requests the output of an installed recipe by item, without its recipe key."""
import json
import re
import subprocess
import sys
from pathlib import Path

from ek00 import (A, B, check_identity, key, ordinary, no_research, provider, restart, shutdown,
                  stop_service, traffic)
from ek03 import TERMINAL
from ek.transport import ObservationServer
from ek_evidence import inventory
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


TRAIN_SOURCE, TRAIN_DEST = [4,201,10], [9,201,10]
SECOND, TABLE = [6,201,7], [7,201,10]
HONEY, BOTTLE, BREAD = "minecraft:honey_block", "minecraft:honey_bottle", "minecraft:bread"
PUBLIC = dict(output=INGOT, demand=8, grid=[BLOCK,"","",""], recipe="minecraft:iron_ingot_from_iron_block")
LESSON = dict(output="minecraft:gold_ingot", demand=9, grid=["minecraft:gold_block","","",""],
              recipe="minecraft:gold_ingot_from_gold_block")
LEGACY = dict(recipe=BREAD, grid=["minecraft:wheat"]*3 + [""]*6)
REMAINDER = dict(recipe=HONEY, output=HONEY, demand=1, grid=[BOTTLE]*4)


def probes(h, *cases):
    atomic(h.root/"ek-observe-recipes.json", [row["recipe"] for row in cases])
    atomic(h.root/"ek-observe-grids.json", [row["grid"] for row in cases])


def donate(h, box, supplies):
    h.walk(B, box)
    h.action(B, "open", pos=box)
    h.wait(lambda: h.client_snapshot(B)["menu"] > 0, "Supply box open")
    for item, count in supplies.items():
        require(h.container(box, item) == 0, "Unexpected supply")
        h.action(B, "menu-click", slot=slot(h, B, item, count), quick=True)
        h.wait(lambda: h.container(box, item) == count and player_inventory(h, B, item) == 0, "Player supply")
    h.action(B, "close-menu")
    for item, count in supplies.items():
        require(h.menu_count(B, box, item) == count, "Supply not synchronized")


def order(h, case, planned, *, lesson=False, extra=None):
    points = TRAIN_SOURCE+TRAIN_DEST if lesson else SOURCE+DEST
    points += (case.get("points", []) if extra is None else extra)
    output = case["output"].split(":")[1].replace("_","-")
    route = "production-activity" if planned else "craft"
    return " ".join(map(str, ["/aivillage", "kernel", route, h.citizens[A], output, case["demand"], *points]))


def submit(h, text):
    answer = h.command(A, text, "(?:activity|run)="+UUID_PATTERN)
    return dict(text=text, response=answer, id=re.search("=("+UUID_PATTERN+")", answer)[1],
                accepted="accepted=true" in answer)


def refuse(h, case, planned, reason, extra=None):
    start = h.snapshot()
    reply = submit(h, order(h, case, planned, extra=extra))
    require(not reply["accepted"] and reply["response"].endswith("reason="+reason), str(reply))
    h.quiet(10)
    end = h.snapshot()
    require(start["containerSlots"] == end["containerSlots"], "Refused order changed the supplies")
    return dict(reply, start=start["time"], end=end["time"])


def deliver(h, case, planned, *, lesson=False, contend=False):
    destination = TRAIN_DEST if lesson else DEST
    require(h.menu_count(A, destination, case["output"]) == 0, "Destination already had product")
    start = h.snapshot()
    ticket = submit(h, order(h, case, planned, lesson=lesson))
    require(ticket["accepted"], str(ticket))
    root = ticket["id"]
    ticket.update(start=start["time"], case=case, planned=planned, worker=h.entities[A])
    if contend:
        ticket["other"] = submit(h, order(h, case, True))
    if planned:
        h.wait(lambda: h.job_view(A, root) and h.job_view(A, root)["state"] in TERMINAL,
               "Production-activity terminal event", 150)
        job = h.job_view(A, root)
        ticket["status"] = h.command(A, "/aivillage kernel activity "+root, "activity="+root)
    else:
        view = h.terminal(A, root, 650 if lesson else 170)
        ticket["marker"] = view["marker"]
        require(view["marker"]["outcome"] == ("ADMITTED" if lesson else "SUCCEEDED")
                and view["routing"]["status"] == ("MISSING_IMPLEMENTATION" if lesson else "RESOLVED"),
                str(view["marker"]))
        job = view["responsibility"]
    require(job["state"] == "SUCCEEDED", str(job)[-2000:])
    if contend:
        other = ticket["other"]
        if other["accepted"]:
            h.wait(lambda: h.job_view(A, other["id"]), "Contending job")
            if h.job_view(A, other["id"])["state"] not in TERMINAL:
                h.cancel_job(A, other["id"])
            h.wait(lambda: h.job_view(A, other["id"])["state"] in TERMINAL, "Contender disposition")
            other["job"] = h.job_view(A, other["id"])
            require(other["job"]["state"] != "SUCCEEDED", "Duplicate withdrawal")
    require(h.menu_count(A, destination, case["output"]) == case["demand"], "Wrong delivered quantity")
    h.screenshot(A, "delivered-"+root)
    h.save_checkpoint()
    ticket.update(job=job, end=h.snapshot()["time"])
    return ticket


def installed_copy(h, source, name, installed, overrides):
    def install(world):
        pack = world/"datapacks"/("ek-"+name)
        require(not pack.exists(), "Not a fresh pack")
        atomic(pack/"pack.mcmeta", {"pack":installed["pack"]})
        for recipe, data in overrides.items():
            namespace, path = recipe.split(":")
            require(re.fullmatch("[a-z0-9_]+", path) and re.fullmatch("[a-z0-9_]+", namespace), "Unsafe key")
            atomic(pack/"data"/namespace/"recipe"/(path+".json"), data)
    restart(h, source, name, False, prepare_copy=install, owners=(A,))
    current = h.snapshot()["installedRecipes"]
    require("file/ek-"+name in current["selected"], "New pack was not loaded")
    return current


def finish_world(h, name):
    shutdown(h)
    transport = traffic(h, name, name == "lesson", family=h.family)
    snapshot = h.root/"stopped"/name
    snapshot.parent.mkdir(exist_ok=True)
    (h.root/"server/game/world").rename(snapshot)
    return snapshot, transport


def exercise(h, admitted, installed, draw, planned):
    from ek00 import select
    name = "planned" if planned else "direct"
    tool = dict(draw["table"], points=TABLE+SECOND)
    custom = draw["inventory"]
    probes(h, PUBLIC, tool, custom, REMAINDER)
    current = installed_copy(h, admitted, name, installed, {custom["recipe"]:custom["data"]})
    h.actions_active = False
    supplies = {"minecraft:crafting_table":1, BOTTLE:4, **tool["supplies"], **custom["supplies"]}
    h.console([f"give PlayerB {item} {count}" for item, count in supplies.items()])
    ordinary(h)
    h.wait(lambda: all(player_inventory(h, B, i) == n for i,n in supplies.items()), "Donor's materials")
    h.actions_active = True
    path = h.root/"cases"/h.family/(name+".json")
    record = dict(installed=current, catalog=h.command(A, "/aivillage kernel catalog", "catalog="),
                  players=h.players, citizens=h.citizens, entities=h.entities)
    try:
        require(h.menu_count(B, SOURCE, BLOCK) == 1, "Missing public supply")
        record["public"] = deliver(h, PUBLIC, planned, contend=not planned)
        donate(h, SOURCE, {BOTTLE:4})
        record["remainder"] = refuse(h, REMAINDER, planned, "UNSUPPORTED_PRIMITIVE")
        stick = "minecraft:stick"
        donate(h, SOURCE, {i:n for i,n in tool["supplies"].items() if i != stick})
        donate(h, SECOND, {stick:tool["supplies"][stick]})
        require("minecraft:air" in h.snapshot()["blocks"][key(TABLE)], "Station already present")
        record["missing"] = refuse(h, tool, planned, "FACILITY_MISSING")
        select(h, B, "minecraft:crafting_table")
        h.walk(B, [7,201,12], reach=.75)
        h.action(B, "look", pos=[7,200,10])
        h.action(B, "place", pos=[7,200,10])
        h.wait(lambda: "minecraft:crafting_table" in h.snapshot()["blocks"][key(TABLE)], "Player built station")
        h.walk(B, [5,201,12], reach=1)
        record["table"] = deliver(h, tool, planned)
        record["short"] = refuse(h, custom, planned, "RESOURCE_MISSING")
        donate(h, SOURCE, custom["supplies"])
        record["inventory"] = deliver(h, custom, planned)
        require(h.menu_count(B, SOURCE, BOTTLE) == 4, "Remainder-bearing ingredients consumed")
        no_research(h)
    finally:
        atomic(path, record)
    stopped, _ = finish_world(h, name)
    require(inventory(stopped) == inventory(admitted), "Replaced the admitted method")


def changed_legacy(h, admitted, installed):
    variant = dict(installed[BREAD], result={"id":BREAD, "count":2})
    probes(h, LEGACY)
    current = installed_copy(h, admitted, "legacy", installed, {BREAD:variant})
    require(current["grids"][0]["count"] == 2, "Unchanged recipe")
    h.actions_active = False
    # The lesson left A's gate open. An idle villager can approach Baker
    # and trigger vanilla food sharing between the last frame and shutdown.
    # Restore that villager's original pen before enrolling Baker.
    h.console(["setblock 2 201 4 minecraft:oak_fence_gate[facing=south,open=false]",
               f"tp {h.entities[A]} 2.5 201 2.5",
               "op PlayerB", "tp PlayerB 15.5 201 5.5 180 0", "setblock 10 201 7 minecraft:crafting_table",
               "fill 4 200 6 8 200 12 minecraft:farmland[moisture=7]"] +
              [f"setblock {x} 201 {z} minecraft:wheat[age=7]" for x in range(4,9) for z in range(6,13)
               if [x,201,z] not in (SOURCE, TRAIN_SOURCE, SECOND)])
    h.wait(lambda: "enroll" in h.client_snapshot(B)["tree"], "Legacy enrollment available")
    h.command(B, "/aivillage enroll Baker", "Enrolled Baker")
    entity = h.wait(lambda: next((e for e in h.client_snapshot(B)["entities"] if e["name"] == "Baker"), None),
                    "Legacy worker visible")
    h.command(B, "/aivillage home Baker 9 201 7", "Work area set")
    h.console(["deop PlayerB"], lifecycle=True)
    ordinary(h)
    h.actions_active = True
    h.release_gate(B)
    start = h.snapshot()
    h.command(B, "/aivillage food Baker", "food: Baker")
    h.wait(lambda: any(e["kind"] == "feedback" and "blocked:CRAFT_BREAD" in e["data"]["text"]
                       for e in h.events(B)), "Legacy plan reached incompatible native craft", 120)
    status = h.command(B, "/aivillage status Baker", "Baker")
    require("bread=0 " in status and h.menu_count(A, DEST, BREAD) == 0, "Legacy recipe fabricated bread")
    no_research(h)
    h.save_checkpoint()
    atomic(h.root/"cases"/h.family/"legacy.json", dict(start=start["time"], end=h.snapshot()["time"],
           installed=current, status=status, actor=entity["uuid"]))
    finish_world(h, "legacy")


def craft(h):
    require(h.topology == "compose" and h.seed is None, "Need a fresh dedicated installation")
    h.env.update(EK_ACTIVITY="true", EK_INFERENCE_PORT="11435")
    for marker in ("ek-custody","ek-trace","ek-movement"):
        (h.root/marker).touch()
    directory = h.root/"cases"/h.family
    probes(h, PUBLIC, LESSON, LEGACY)
    monitor = ObservationServer(directory/"calls.jsonl")
    try:
        monitor.start()
        provider(h)
        traffic(h, "before", family=h.family)
        h.fresh(two=True)
        check_identity(h)
        require(inventory(h.root/"server/game/world")["count"] == 0, "Preloaded knowledge")
        h.enroll(A)
        h.console(["fill 4 200 6 8 200 12 minecraft:stone", "fill 4 201 6 8 201 12 minecraft:air",
                   "setblock 4 201 7 minecraft:chest", "setblock 2 201 4 minecraft:air",
                   "setblock 4 201 10 minecraft:chest", "setblock 9 201 10 minecraft:chest",
                   "setblock 6 201 7 minecraft:chest", "tp PlayerB 4.5 201 9.5",
                   "give PlayerB minecraft:iron_block 2", "give PlayerB minecraft:gold_block 1"])
        require("inference=false" in h.command(A, "/aivillage kernel catalog", "catalog="), "Default changed")
        h.command(A, "/aivillage kernel inference true", "admission=true")
        h.console(["deop PlayerA", "deop PlayerB"], lifecycle=True)
        ordinary(h)
        h.actions_active = True
        demonstrate(h)
        donate(h, TRAIN_SOURCE, {"minecraft:gold_block":1})
        installed = h.snapshot()["installedRecipes"]
        learned = deliver(h, LESSON, False, lesson=True)
        atomic(directory/"live-result.json", learned)
        admitted, report = finish_world(h, "lesson")
        stop_service(h)
        require(len(monitor.chats) == report["requests"], "Service and observed requests differ")
    finally:
        monitor.stop()
    methods = inventory(admitted)
    require(methods["count"] == 1 and learned["marker"]["artifactSha256"] in methods["bodies"],
            "Missing original admitted family method")
    atomic(directory/"lesson.json", dict(ticket=learned, installed=installed, methods=methods,
                                        entities=h.entities, citizens=h.citizens, players=h.players))
    reviewer = Path(__file__).parent/"ek/review/craft.py"
    draw = json.loads(subprocess.check_output([sys.executable,str(reviewer),"draw",str(h.root)]))
    for planned in (True,False):
        exercise(h, admitted, installed, draw, planned)
    changed_legacy(h, admitted, installed)
    return dict(methods=methods, draw=draw)
