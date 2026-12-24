"""Independent W04 selection and reconstruction using only the stopped installation and traces."""
from collections import Counter
import itertools
import math
from pathlib import Path
import re
import secrets
import struct
import sys
import time
import uuid

from movement import runtime
from oracle import A, B, action, canonical, decode, key, menus, native_chunk, need, one, read, rows, sha, stack
from review import PREDECESSOR, TREE, digest, pick, retain, seal, software, vault

WHEAT, AXE = "minecraft:wheat", "minecraft:wooden_axe"
PLANKS, STICK = "minecraft:oak_planks", "minecraft:stick"
TABLE, LOG = "minecraft:crafting_table", "minecraft:oak_log"
SRC, DST, EXTRA = "70,208,69", "76,208,69", "77,208,71"
METHOD = "f3d174ef715b96de725a6a541dc908295033c284453c1cee0a27683115fdcb90"
RECIPE = "9ba824e890d29a30107303f205fa7c315bd37f73c6b40803a6935e41ee118c53"
TRAVEL, TICKS = "TRAVEL_BLOCKS", "ELAPSED_TICKS"
EXPOSED = frozenset({
    # Run 51457251094
    (84, 72),
    # Run 51411636158
    (83, 71),
    # Run 51348454034
    (81, 70),
    # Run 51280045396
    (77, 70),
    # Run 51254330638
    (82, 71),
    # Run 51128157012
    (78, 69),
    # Run 51091937487
    (81, 72),
    # Run 51059052990
    (76, 70),
    # Run 51024603353
    (82, 69),
    (82, 68),
})


def population():
    return [dict(cropX=x, row=z) for x, z in itertools.product(range(76, 88), range(68, 73))
            if (x, z) not in EXPOSED]


def freeze(folder, audit):
    lock = read(folder.parent/"freeze.json")
    if not audit:
        actual, _ = software(folder/"blind")
        need(actual == lock, "changed progress freeze")
    need(lock["predecessor"] == PREDECESSOR and lock["predecessorTree"] == TREE, "wrong base")
    pool = population()
    prior = [folder/"movement-review.json", folder/"progress-review.json", folder/"wheat-review.json"]
    need(all(read(p)["passed"] is True for p in prior) and len(pool) >= 2, "missing prior evidence or reserve")
    return {"manifest": digest(folder.parent/"freeze.json"), "prior": [digest(p) for p in prior],
            "pool": sha(canonical(pool)), "size": len(pool)}, pool


def draw(folder):
    facts, pool = freeze(folder, False)
    retain(folder/"progress-freeze.json", {"at": time.time_ns(), "inputs": facts})
    stamp = digest(folder/"progress-freeze.json")
    secret, spare = secrets.token_bytes(32), secrets.token_bytes(32)
    case = pick(pool, secret, b"W04"+bytes.fromhex(stamp))
    reserve = pick([r for r in pool if r != case], spare, b"reserve"+bytes.fromhex(stamp))
    private = vault(folder/"boundary")
    private.mkdir(mode=0o700)
    retain(private/"reserve.json", {"case": reserve, "opening": spare.hex()})
    retain(folder/"progress-selection.json", {"freeze": stamp, "at": time.time_ns(), "selected": case,
           "opening": secret.hex(), "id": sha(canonical(case)), "reserve": seal(reserve, spare, stamp)})


def selected(folder, audit):
    facts, pool = freeze(folder, audit)
    prior, stamp = read(folder/"progress-freeze.json"), digest(folder/"progress-freeze.json")
    choice = read(folder/"progress-selection.json")
    case = pick(pool, bytes.fromhex(choice["opening"]), b"W04"+bytes.fromhex(stamp))
    need(prior["inputs"] == facts and choice["freeze"] == stamp and prior["at"] <= choice["at"]
         and choice["id"] == sha(canonical(case)) and case == choice["selected"], "changed draw")
    if not audit:
        spare = read(vault(folder/"boundary")/"reserve.json")
        need(spare["case"] in pool and spare["case"] != case and
             seal(spare["case"], bytes.fromhex(spare["opening"]), stamp) == choice["reserve"], "reserve changed")
    return choice


def journal(world, name, schema):
    header, split, body = (world/f"data/cognitivecraft/{name}/v1/state.jsonl").read_bytes().partition(b"\n")
    meta = decode(header)
    entries = [decode(line) for line in body.splitlines()]
    need(split and meta["schema"] == schema and len(entries) == meta["records"] and body.endswith(b"\n")
         and sha(body) == meta["sha256"] and len({e["id"] for e in entries}) == len(entries), "invalid saved journal")
    if name == "jobs":
        need(all(r["kind"] == "job" and 1 <= r["schema"] <= schema and r["request"]["world"] == meta["world"]
                 for r in entries) and max(r["schema"] for r in entries) == schema, "wrong job envelope")
    return {j["id"]: j for j in entries}


def saved(world, stock, identity, held):
    level = world/"dimensions/minecraft/overworld"
    boxes = {}
    for pos in stock:
        x, y, z = map(int, pos.split(","))
        chunk = native_chunk(level/"region/r.0.0.mca", x//16, z//16)
        need((chunk["xPos"], chunk["zPos"]) == (x//16, z//16), "misplaced block entities")
        box = one(r for r in chunk["block_entities"] if [r[k] for k in "xyz"] == [x, y, z])
        need(box["id"] == "minecraft:chest" and "LootTable" not in box
             and not any(i.get("components") for i in box.get("Items", [])), "unexpected native stock")
        boxes[pos] = [s for i in box.get("Items", []) for s in stack(i["id"], i.get("count", 1), i["Slot"])]
    need(boxes == stock, "native chest disagreement")
    entities = []
    file = level/"entities/r.0.0.mca"
    for x in range(4, 7):
        with file.open("rb") as stream:
            stream.seek(4*(4*32+x))
            if not int.from_bytes(stream.read(4), "big"):
                continue
        entities.extend(e for e in native_chunk(file, x, 4).get("Entities", []) if e["id"] == "minecraft:villager")
    worker = one(e for e in entities if str(uuid.UUID(bytes=struct.pack(">4i", *e["UUID"]))) == identity)
    items = Counter()
    for item in worker["Inventory"]:
        need(not item.get("components"), "changed held item")
        items[item["id"]] += item.get("count", 1)
    need(worker["Health"] > 0 and not worker.get("NoAI") and dict(items) == held, "saved actor disagreement")
    return {"stock": boxes, "actor": identity, "position": worker["Pos"], "held": held}


def release(world, job, expected):
    leases = [r for r in journal(world, "leases", 1).values() if r["job"] == job["id"]]
    need(len(leases) == expected and all(r["state"] == "RELEASED" and r["principal"] == job["request"]["principal"]
         and r["jobGeneration"] == job["generation"] for r in leases), "lease stranded or replaced")
    return sorted(r["id"] for r in leases)


def matching(root, world, case, axe):
    jobs = journal(world, "jobs", 4 if axe else 2)
    original = journal(root/"prepared/world", "jobs", 2)
    need(set(original) < set(jobs), "missing original requests")
    job = jobs[one(set(jobs)-set(original))]
    attempt = one(job["attempts"])
    run, worker = attempt["id"], attempt["worker"]
    request = job["request"]["request"]
    registry = read(world/"data/cognitivecraft/citizens/v1/state.json")["citizens"]
    citizen = one(c for c in registry if c["entityId"] == worker["entity"])
    who = case["actor" if axe else "worker"]
    need(job["request"]["principal"] == case["players"][A] == citizen["principal"]
         and who["uuid"] == worker["entity"] and citizen["citizenId"] == worker["citizen"]
         and worker == {k:v for k,v in request["arguments"]["actor"].items() if k != "type"}
         and job["generation"] == attempt["generation"] == 1 and not job["children"] and not job["dependencies"]
         and not who["noAI"] and who["alive"] and not who["inventory"] and attempt["uncertain"] == (axe and job["state"] == "INTERRUPTED"),
         "wrong owner, actor or activation")
    execution = one(attempt["executions"])
    need(execution["run"] == run and execution["artifact"] == one(execution["pinned"])
         and execution["artifact"]["sha256"] == (RECIPE if axe else METHOD)
         and execution["artifact"]["capability"] == request["capability"], "changed admitted artifact")
    if axe:
        need(job["id"] == case["root"] and case["citizen"] == citizen["citizenId"], "wrong activity")
    else:
        need(run == case["run"], "wrong harvest")
    return job, attempt


def compare_limits(job, attempt, finished, axe):
    limits, usage = job["allowance"], job["usage"]
    attempt_limits, used = attempt["allowance"], attempt["usage"]
    actual = finished["limits"]["total"]
    need(limits["deadline"] == attempt_limits["deadline"] == actual["deadlineEpochMillis"]
         and limits["maxima"][TRAVEL] == (128 if axe else 100)
         and limits["maxima"][TICKS] == (1800 if axe else 1000), "root changed")
    for k in set(usage) | set(used) | set(actual["maxima"]) | set(attempt_limits["maxima"]):
        extra = int(axe and k == "INSTRUCTIONS")
        need(0 <= used.get(k, 0) <= actual["maxima"].get(k, 0) <= attempt_limits["maxima"].get(k, 0)
             <= limits["maxima"].get(k, 0) and usage.get(k, 0) == used.get(k, 0) + extra
             and usage.get(k, 0) <= limits["maxima"].get(k, 0), "usage or authority changed")
    need({k:v for k,v in finished["usage"].items() if v} == {k:v for k,v in used.items() if v}
         and finished["status"] == attempt["terminal"]["status"]
         and finished["reason"] == attempt["terminal"].get("reason", "null")
         and finished["run"] == attempt["id"] and used[TICKS] > 0 and finished["limits"]["actionDeadlineMillis"] == 15000,
         "execution disagrees with durable report")
    return {"original": limits, "execution": actual, "charged": usage, "finishedTick": finished["tick"]}


def contacts(samples, frames):
    by_tick = {row["gameTick"]: actor for row, actor in frames}
    need(len(by_tick) == len(frames), "ambiguous custody tick")
    result = []
    for sample in samples:
        # The navigation tick precedes native movement. Gateway starts and
        # stops observe the end of the current tick, as does custody.
        need(sample["call"] in ("start", "stop", "tick"), "unknown navigation sample")
        actor = by_tick.get(sample["tick"] - int(sample["call"] == "tick"))
        need(actor and actor["uuid"] == sample["actor"] and actor["pos"] == sample["feet"]
             and type(actor.get("grounded")) is bool, "unwitnessed ground contact")
        result.append(dict(sample, grounded=actor["grounded"]))
    return result


def native_path(samples, worker, used, legacy):
    need(samples and samples[0]["call"] == samples[-1]["call"] == "stop"
         and all(r["actor"] == worker and r["incarnation"] == samples[0]["incarnation"] for r in samples),
         "lost movement ownership")
    crossing, raw, airborne, accepted = [], [], [], []
    previous = previous_raw = None
    ground = math.floor(samples[0]["feet"][1])
    tick = samples[0]["tick"]
    for r in samples:
        x, y, z = feet = tuple(map(math.floor, r["feet"]))
        need(tick <= r["tick"] <= tick+1, "navigation tick gap")
        if r["grounded"]:
            ground = y
        else:
            airborne.append((r["tick"], feet))
        cell = x, min(y, ground), z
        for start, end, changes in ((previous_raw, feet, raw), (previous, cell, crossing)):
            if start is not None and start != end:
                need(max(abs(a-b) for a,b in zip(start,end)) == 1, "impossible movement")
                changes.append((r["tick"], end))
        if r["call"] == "start" and r["accepted"]:
            accepted.append((r["tick"], r["goal"]))
        previous, previous_raw, tick = cell, feet, r["tick"]
    need(len(crossing) == used or legacy and len(crossing) == used+1, "native and charged travel differ")
    need(not raw or accepted, "missing path acceptance")
    return dict(start=samples[0]["feet"], startTick=samples[0]["tick"], stop=samples[-1]["feet"],
                stopTick=tick, pathStarts=accepted, rawCrossings=raw, airborne=airborne,
                crossings=crossing, actual=len(crossing), charged=used)


def journey(root, job, attempt, axe, predecessor, frames):
    worker, run = attempt["worker"]["entity"], attempt["id"]
    native, moves, quotes, completed, reasons = [], [], [], [], []
    with (root/"server/stdout.log").open() as stream:
        for line in stream:
            if "EK_NAV " in line and run in line:
                r = decode(line.split("EK_NAV ", 1)[1])
                need(r["controller"] == run, "wrong controller")
                native.append(r)
            if "EK_PROGRESS " in line:
                r = decode(line.split("EK_PROGRESS ", 1)[1])
                if r["event"] == "quote" and r["data"]["root"] == job["id"]:
                    quotes.append(r["data"])
                if r["event"] == "finished" and r["data"]["run"] == run:
                    completed.append(r)
            if "CognitiveCraft MOVE terminal run="+run in line:
                fields = re.search(r"reason=(\S+) bound=(\S+) actionTicks=(\d+) wallMillis=(\d+) chargedTravel=(\d+)", line)
                moves.append(dict(reason=fields[1], bound=fields[2], ticks=int(fields[3]),
                                  millis=int(fields[4]), travel=int(fields[5])))
            if "CognitiveCraft MOVE route actor="+worker in line and "reason=approaches-exhausted" in line:
                reasons.append(line.strip())
    finished = one(completed)
    limits = compare_limits(job, attempt, finished["data"], axe)
    charged = attempt["usage"].get(TRAVEL, 0)
    blocked = attempt["terminal"].get("reason")
    need(moves and sum(m["travel"] for m in moves) == charged and moves[-1]["reason"] == (blocked or "null")
         and all(0 <= m["ticks"] <= 200 and 0 <= m["millis"] <= 15000 for m in moves)
         and finished["time"] < job["allowance"]["deadline"], "movement charge, clock or stop disagreement")
    path = native_path(contacts(native, frames), worker, charged,
                       predecessor and blocked == "BUDGET_EXHAUSTED")
    need(path["stopTick"] - path["startTick"] <= attempt["usage"][TICKS], "uncharged elapsed travel")
    if blocked == "TARGET_UNAVAILABLE":
        need(charged == 0 and not path["pathStarts"] and any(
            re.search(r"attempts=[1-8] navigationCalls=[1-8] reason=approaches-exhausted", line)
            for line in reasons), "missing bounded obstruction evidence")
    if axe:
        quote = one(quotes)
        step = one(job["activity"]["steps"])
        allowance = step["allowance"]
        predicted = quote["quote"]
        need(quote["proposal"] == step["proposal"] and step["attempt"] == run
             and step["id"] == attempt["requestFromActivity"]
             and quote["remaining"]["deadlineEpochMillis"] == quote["published"]["deadlineEpochMillis"]
             == allowance["deadline"] == job["allowance"]["deadline"]
             and quote["published"]["maxima"] == allowance["maxima"]
             and allowance["maxima"][TRAVEL] == (predicted["TRAVEL"] if predecessor else 128)
             and allowance["maxima"][TICKS] == (predicted[TICKS] if predecessor else 1800)
             and allowance["maxima"]["COMMITTED_EFFECTS"] == allowance["maxima"]["ATTEMPTED_EFFECTS"]
             == predicted["EFFECTS"] == 4 and predicted["MODEL_CALLS"] == predicted["RETRIES"] == 0,
             "quote, deadline or authority mismatch")
        limits.update(quote=predicted, approach=quote["approach"], published=allowance)
        if blocked != "TARGET_UNAVAILABLE":
            need(path["start"][0] >= 75 and any(c[0] == 74 and c[2] >= 77 for _, c in path["crossings"]),
                 "no detour from the far side")
            if predecessor:
                need(blocked == "BUDGET_EXHAUSTED" and
                     (charged == predicted["TRAVEL"] or attempt["usage"][TICKS] == predicted[TICKS]),
                     "predecessor did not reproduce an estimate stop")
            else:
                need(charged > predicted["TRAVEL"] and not blocked, "no useful travel beyond quote")
    else:
        need(not quotes and attempt["allowance"]["maxima"][TRAVEL] == 32
             and attempt["allowance"]["maxima"][TICKS] == 600, "changed wheat execution limit")
    return dict(limits=limits, navigation=path, moves=moves, reason=blocked,
                stop="approaches-exhausted" if blocked == "TARGET_UNAVAILABLE" else moves[-1]["bound"])


def client_proof(root, case, job, before, after, start, end, axe):
    events = list(rows(root/"supervisor.jsonl"))
    lower = max(e["time"]*1000 for e in events if e["kind"] == "ordinary-players" and e["time"]*1000 < start)
    upper = next(e["time"]*1000 for e in events if e["kind"] == "process-stop-witness" and e["time"]*1000 > end)
    by_player = {p: [e for e in rows(root/f"clients/{p}/events.jsonl") if lower <= e["time"] < upper] for p in (A,B)}
    args = job["request"]["request"]["arguments"]
    who = args["actor"]["citizen"]
    if axe:
        request = f"/aivillage kernel production-activity {who} wooden-axe 1 70 208 69 76 208 69 72 208 69"
        inspected = {A:SRC, B:DST}
    else:
        params = case["params"]
        numbers = " ".join(map(str, params["sourceBounds"]+params["destination"]))
        request = f'/aivillage kernel harvest {who} {params["quantity"]} {numbers}'
        inspected = {B:key(params["destination"])}
    commands = [e for e in by_player[A] if action(e, "command")]
    sent = one(e["time"] for e in commands if e["data"]["text"] == request)
    need(start <= sent < end and sent <= job["allowance"]["deadline"]-600000 <= sent+15000
         and not any(e["kind"] == "fixture-setup" and sent <= e["time"]*1000 <= end for e in events)
         and not any(action(e, "command") for e in by_player[B]), "unwitnessed or substituted order")
    if case["case"] == "blocked":
        cancel = "/aivillage kernel job-cancel "+job["id"]
        need(any(e["data"]["text"] == cancel and e["time"] >= case["recovery"] for e in commands)
             and any(e["kind"] == "command" and e["data"]["text"] == "/aivillage kernel activity "+job["id"]
                     and "state=WAITING owner=NONE" in e["data"]["feedback"]
                     and "reason=TARGET_UNAVAILABLE" in e["data"]["feedback"] for e in events),
             "no player-visible wait or owner cancellation")
    result = {}
    for p, pos in inspected.items():
        for phase, stock, items in (("before", before, [e for e in by_player[p] if e["time"] < sent]),
                                    ("after", after, [e for e in by_player[p] if e["time"] >= end])):
            result[phase+p] = menus(items, {pos:stock[pos]})[pos]
    return sent, result


def inventories(root, actor, case, start, end):
    last = None
    for row in rows(root/"server/custody.jsonl"):
        if not start <= row["time"] <= end:
            continue
        tick = row["gameTick"]
        need(last is None or tick == last + 1, "missing custody tick")
        last = tick
        need(set(row["players"]) == set(case["players"].values()) and
             all(p["survival"] and not p["slots"] for p in row["players"].values()), "player stock or authority")
        worker = one(w for w in row["actors"] if w["uuid"] == actor)
        need(len(row["actors"]) == 2 and not any(a["slots"] for a in row["actors"] if a != worker)
             and worker["alive"] and not worker["noAI"], "actor swap or changed AI")
        slots = Counter()
        for item in worker["slots"]:
            need(item["patch"] == "{}", "substituted stock")
            slots[item["item"]] += item["count"]
        need(dict(slots) == worker["inventory"], "actor aggregate disagrees")
        yield row, worker


def axe_companion(frames, subjects):
    # The same unassigned villager stays in the existing north aisle. A
    # physical push must never be mistaken for a gateway path or arrival.
    (_, actor), (_, companion) = subjects
    need(actor != companion and frames, "missing axe participants")
    for row, worker in frames:
        others = [a for a in row["actors"] if a["uuid"] == companion]
        need(worker["uuid"] == actor and len(others) == 1, "changed axe participants")
        other = others[0]
        x, y, z = other["pos"]
        need(75 <= x < 85 and 208 <= y < 210 and 63 <= z < 65 and other["alive"]
             and not other["noAI"] and not other["controlled"] and not other["slots"],
             "axe companion outside its aisle or unavailable")
    return companion


def axe_stock(phase):
    source = (stack(PLANKS, 3) + stack(STICK, 2, 1) if phase == 0 else []) + stack(TABLE, 1, 2)
    held = ({}, {PLANKS:3, STICK:2}, {AXE:1}, {})[phase]
    return {SRC:source, DST:stack(AXE, int(phase == 3)), EXTRA:stack(LOG, 1)}, held


def verify_axe(frames, phase):
    transitions, stages = [], []
    for row, worker in frames:
        need(not row["drops"], "axe stock escaped to drops")
        current = one(i for i in range(4) if axe_stock(i) == (row["containerSlots"], worker["inventory"]))
        if not stages or current != stages[-1]:
            stages.append(current)
            transitions.append(row["gameTick"])
    need(stages == list(range(phase+1)), "incomplete or repeated transformation")
    return transitions


def wheat_stock(destination, count, history):
    occupied = 7 if history else 0
    original = [s for i in range(occupied) for s in stack("minecraft:cobblestone", 64, i)]
    return {key(destination):original + stack(WHEAT, count, occupied)}


def verify_wheat(frames, params, effects, history):
    positions = [key(k) for k in params["positions"]]
    stages, transitions, drops = [], [], []
    for row, worker in frames:
        items = [d for d in row["drops"] if d["item"] == WHEAT]
        need(all(i["item"] in (WHEAT, "minecraft:wheat_seeds") and i["patch"] == "{}" for i in row["drops"])
             and len(items) <= 1 and all(i["count"] == 1 for i in items), "unexpected drops")
        remaining = [k for k,v in row["crops"].items() if "minecraft:wheat" in v and "age=7" in v]
        picked = len(positions)-len(remaining)
        carried = worker["inventory"].get(WHEAT, 0)
        delivered = picked-carried-len(items)
        need(0 <= picked <= params["quantity"] and 0 <= carried <= 1 and delivered >= 0
             and worker["inventory"] == ({WHEAT:1} if carried else {})
             and sorted(remaining) == sorted(positions[picked:])
             and row["containerSlots"] == wheat_stock(params["destination"], delivered, history),
             "unbalanced harvest or delivery")
        current = 3*delivered + len(items) + 2*carried
        if not stages or stages[-1] != current:
            stages.append(current)
            transitions.append(row["gameTick"])
            if items:
                drops.append(items[0]["uuid"])
        if items:
            need(items[0]["uuid"] == drops[-1], "swapped wheat before pickup")
    need(stages == list(range(effects+1)) and len(drops) == len(set(drops)), "lost wheat transition")
    return {"ticks":transitions, "wheatEntities":drops}


def check_restart(root, case, job, stock):
    world = root/"waiting/world"
    before = journal(world, "jobs", 4)[job["id"]]
    need(before["state"] == "WAITING" and before["reason"] == "TARGET_UNAVAILABLE"
         and job["state"] == "CANCELLED" and job["reason"] == "CANCELLED"
         and all(before[k] == job[k] for k in ("request", "allowance", "generation", "attempts", "usage", "submission")),
         "wait or cancellation renewed work")
    attempt = one(job["attempts"])
    for k in ("observed", "recovered", "job"):
        row = case[k]
        need(row["id"] == job["id"] and row["state"] == ("CANCELLED" if k == "job" else "WAITING")
             and one(row["attempts"])["id"] == attempt["id"] and row["fulfilled"] == 0
             and row["allowance"]["deadlineEpochMillis"] == job["allowance"]["deadline"]
             and row["usage"] == job["usage"], "resumed with changed identity, demand or allowance")
    need(case["stopped"] < case["recovery"] <= case["end"] < job["allowance"]["deadline"], "bad wait clock")
    return {"releasedBeforeRestart": release(world, before, 3),
            "saved": saved(world, stock, attempt["worker"]["entity"], {}),
            "elapsedMillis":case["recovery"]-case["stopped"], "remaining":1}


def expected_wheat(root, name, choice):
    if choice:
        crop = [choice["cropX"], 208, choice["row"]]
        return dict(quantity=1, destination=[99 if name == "exact" else 100, 208, choice["row"]],
                    positions=[crop], sourceBounds=crop*2)
    controls = read(root/"original.json")["controls"]
    params = one(p for p in controls.values() if p["id"] == name.removesuffix("-wall"))
    need(params["positions"] == [[x,208,72] for x in (70,71,72)] and
         params["destination"] == ([75,208,70] if "near" in name else [81,208,71])
         and params["quantity"] == (1 if "q1" in name else 2), "wrong fixed stock experiment")
    return params


def expected_outcome(name, attempt, predecessor):
    effects, delivered = attempt["effects"], attempt["credited"]
    reason = attempt["terminal"].get("reason")
    if name == "blocked" or name.endswith("-wall"):
        expected = (0, 0, "TARGET_UNAVAILABLE")
    elif name == "detour" and predecessor:
        need(effects in (0, 1, 2), "impossible baseline credit")
        expected = (effects, 0, "BUDGET_EXHAUSTED")
    elif name == "beyond":
        expected = (2, 0, "BUDGET_EXHAUSTED")
    elif name.endswith("q2-stock3") and reason:
        expected = (5, 1, "BUDGET_EXHAUSTED")
    else:
        quantity = 2 if "q2" in name else 1
        expected = (quantity*3, quantity, None)
    need((effects, delivered, reason) == expected and
         attempt["terminal"]["status"] == ("BLOCKED" if reason else "SUCCEEDED")
         and attempt["terminal"]["committedEffects"] == effects, "wrong physical outcome")
    if name in ("exact", "beyond") or reason == "BUDGET_EXHAUSTED" and name != "detour":
        need(attempt["usage"][TRAVEL] == 32, "unproven travel boundary")
    return ("observed failure" if name == "detour" and predecessor else
            "expected refusal" if reason else "demonstrated positive")


def case_proof(root, name, world, predecessor, choice):
    axe = name in ("detour", "blocked")
    suite = "W04-PUBLIC" if axe else "W04-BOUNDARY" if choice else "W04-WHEAT"
    case = read(root/"cases"/suite/(name+".json"))
    need(case["case"] == name and len(case["players"]) == 2, "wrong case")
    job, attempt = matching(root, world, case, axe)
    worker, effects, delivered = attempt["worker"]["entity"], attempt["effects"], attempt["credited"]
    disposition = expected_outcome(name, attempt, predecessor)
    start = case["begin" if axe else "start"]
    inputs = job["request"]["request"]["arguments"]
    if axe:
        need(inputs["amount"]["value"] == 1 and all(key([inputs[role][k] for k in "xyz"]) == expected
             for role,expected in (("source",SRC), ("table","72,208,69"), ("destination",DST))), "wrong work sites")
        need(job["state"] == ("SUCCEEDED" if delivered else "INTERRUPTED" if effects else "CANCELLED"),
             "wrong final activity state")
        before, _ = axe_stock(0)
        after, held = axe_stock(effects)
        expected = ["WITHDRAW", "CRAFT", "DEPOSIT"][:effects]
        need(case["after"] == after and case["job"]["fulfilled"] == delivered, "wrong activity credit")
    else:
        params = expected_wheat(root, name, choice)
        need(case["params"] == params and case["count"] == delivered and inputs["amount"]["value"] == params["quantity"]
             and [inputs["source"][bound+c] for bound in ("min","max") for c in "XYZ"] == params["sourceBounds"]
             and [inputs["destination"][k] for k in "xyz"] == params["destination"]
             and job["state"] == ("SUCCEEDED" if delivered == params["quantity"] else "WAITING"),
             "wrong harvest or remaining demand")
        before = wheat_stock(params["destination"], 0, not choice)
        after = wheat_stock(params["destination"], delivered, not choice)
        need(case["final"] == after, "wrong delivery")
        held = {WHEAT:1} if effects % 3 == 2 else {}
        expected = (["HARVEST","PICKUP","DEPOSIT"]*2)[:effects]
    receipts = attempt.get("resourceReceipts", []) + attempt["receipts"]
    need([r["stage"] for r in receipts] == expected and all(r["run"] == attempt["id"] for r in receipts)
         and len({r["id"] for r in receipts}) == effects and case["stock"] == before, "receipt chain or stock mismatch")
    sent, packets = client_proof(root, case, job, before, after, start, case["end"], axe)
    frames = list(inventories(root, worker, case, sent, case["stopped" if name == "blocked" else "end"]))
    evidence = journey(root, job, attempt, axe, predecessor, frames)
    if axe:
        evidence["companion"] = axe_companion(frames, read(root/"seed.json")["subjects"])
        if name == "blocked":
            evidence["restart"] = check_restart(root, case, job, before)
    else:
        if choice:
            path = evidence["navigation"]
            need(math.floor(path["start"][0]) == 65 and [c[0] for _,c in path["crossings"]] == list(range(66,98))
                 and all(c[2] == choice["row"] for _,c in path["crossings"]), "wrong boundary geometry")
        marker = case["view"]["marker"]
        need(marker["modelCalls"] == 0 and marker["artifactSha256"] == METHOD
             and marker["id"] == attempt["id"] and marker["outcome"] == attempt["terminal"]["status"]
             and marker.get("reason") == evidence["reason"], "harvest receipt disagrees")
    need(frames and not frames[-1][1]["controlled"] and frames[-1][1]["inventory"] == held,
         "worker unavailable after work")
    changes = verify_axe(frames, effects) if axe else verify_wheat(frames, params, effects, not choice)
    return {**evidence, "disposition":disposition, "job":job["id"], "state":job["state"], "submission":job["submission"],
            "attempt":attempt["id"], "generation":attempt["generation"], "owner":case["players"][A],
            "objective":inputs, "delivered":delivered, "effects":expected, "remaining":inputs["amount"]["value"]-delivered,
            "released":release(world, job, 3 if axe else 2), "saved":saved(world, after, worker, held),
            "client":packets, "submitted":sent, "changes":changes}


def verify(folder, profile, report, audit=False):
    root = folder/profile
    lock = read(folder.parent/"freeze.json")
    predecessor = folder.name == "ek03"
    need(lock["predecessor"] == PREDECESSOR and lock["predecessorTree"] == TREE and
         lock["axeArchive"] == "96cd126d4a98c24f5bc862716fcb6f1195a4d918cc67339d6f0f9d0343187f10" and
         lock["wheatArchive"] == "b6009b960ac2ad29057907c122004b4e16874cb0c4073d1bc9880c0563f1fc73" and
         (predecessor or folder.name == "candidate"), "wrong saved worlds")
    axe = profile == "progress"
    choice = None
    if axe:
        need(digest(root/"seed.json") == "2b56989cec4fdf40a07564839228081bd7b803465e8093fd85f4a78b7f36e26d",
             "wrong axe fixture")
        names = ["detour", "blocked"]
    else:
        need(digest(root/"original.json") == "2707dd2d5865a256aed41f98b0989c2ad41148d13241e11810f3c26b08c5a93b",
             "wrong historical inputs")
        if profile == "boundary":
            need(not predecessor, "boundary runs on the candidate")
            report["selection"] = selected(folder, audit)
            choice = report["selection"]["selected"]
            names = ["exact", "beyond"]
        else:
            need(profile == "wheat", "unknown profile")
            names = ["probe-control-W1-001-"+c+suffix for suffix in ("","-wall")
                     for c in ("q1-stock3","q2-stock3","q2-stock3-near")]
    report["traffic"] = runtime(root, lock, folder.name, len(names)+1+int(axe),
                                "production-activity" if axe else "harvest")
    report["cases"] = {}
    for name in names:
        world = (root/name if name != names[-1] else root/"server/game")/"world"
        report["cases"][name] = case_proof(root, name, world, predecessor, choice)
    result = one(r for r in read(root/"results.json")["results"] if r["status"] != "NOT_EXECUTED")
    need(result["id"] == ("W04-PUBLIC" if axe else "W04-BOUNDARY" if choice else "W04-WHEAT")
         and result["status"] == "PASS", "runner failure")


if __name__ == "__main__":
    operation, path = sys.argv[1:]
    lane = Path(path).resolve(strict=True)
    if operation == "draw":
        draw(lane)
    elif operation == "audit":
        for mode in (("progress", "wheat") if lane.name == "ek03" else ("progress", "wheat", "boundary")):
            evidence = {}
            verify(lane, mode, evidence, True)
            need(canonical(read(lane/(mode+"-review.json"))) == canonical({"passed":True, "evidence":evidence}),
                 "archive replay differs")
    else:
        evidence, passed = {}, False
        try:
            verify(lane, operation, evidence)
            passed = True
        finally:
            retain(lane/(operation+"-review.json"), {"passed":passed, "evidence":evidence})
