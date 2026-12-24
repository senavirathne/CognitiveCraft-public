"""W06 independent draw, native grid and custody review. No driver or production imports."""
from collections import Counter
from pathlib import Path
from zipfile import ZipFile
import math
import re
import secrets
import struct
import sys
import time
import uuid

from carry import SERVER
from movement import runtime
from oracle import (A, B, action, canonical, catalog, decode, key, menus, native_chunk, need, one, read,
                    rows, saved_slots, sha, stack, traffic)
from review import PREDECESSOR, TREE, digest, pick, retain, seal, software, vault

ARCHIVE = "1413ffd1a3b2ea30816010be5c3f80f104e39548bed36b05e79556c12dbc4d3a"
FAMILY = "cognitivecraft:craft_installed"
DIR = "cases/W06-CRAFT"
TOOL_DIGEST = "66dfe12c029224962052c37168d600b2df38426c5dc9ec5bd477b2a7c75d806c"
EXPOSED = frozenset({
    # Run 51457251094
    "minecraft:diamond_shovel",
    "minecraft:black_glazed_terracotta",
    # Run 51411636158
    "minecraft:golden_sword",
    "minecraft:green_glazed_terracotta",
    # Run 51348454034
    "minecraft:golden_pickaxe",
    "minecraft:cyan_glazed_terracotta",
})
FROM, TO, OTHER, TABLE = "4,201,7", "9,201,7", "6,201,7", "7,201,10"
FIRST, LAST = "4,201,10", "9,201,10"
IRON, GOLD, STICK, HONEY = ("minecraft:"+s for s in ("iron_ingot","gold_ingot","stick","honey_bottle"))


def tool_data(jar):
    need(digest(jar) == SERVER, "unexpected server")
    data = {}
    with ZipFile(jar) as source:
        for tier in ("copper", "diamond", "gold"):
            prefix = "golden" if tier == "gold" else tier
            for kind in ("axe", "hoe", "pickaxe", "shovel", "sword"):
                item = prefix+"_"+kind
                data["minecraft:"+item] = decode(source.read("data/minecraft/recipe/"+item+".json"))
            tag = tier+"_tool_materials"
            data["#minecraft:"+tag] = decode(source.read("data/minecraft/tags/item/"+tag+".json"))
    return data


def population(data):
    shaped = []
    for item, definition in sorted(data.items()):
        if item.startswith("#") or item in EXPOSED:
            continue
        pattern = definition["pattern"]
        need(definition["type"] == "minecraft:crafting_shaped" and definition["result"] == {"id":item}
             and len(pattern) == 3 and len({len(line) for line in pattern}) == 1 and 1 <= len(pattern[0]) <= 3,
             "nonstandard tool")
        symbols = {" ":""}
        for k, name in definition["key"].items():
            symbols[k] = one(data[name]["values"]) if name.startswith("#") else name
        grid = [symbols[c] for line in pattern for c in line.ljust(3)]
        needs = dict(Counter(i for i in grid if i))
        need(len(needs) == 2 and STICK in needs and item not in needs, "unexpected material")
        shaped.append(dict(recipe=item, output=item, demand=1, grid=grid, supplies=needs))
    materials = "granite diorite andesite tuff basalt blackstone packed_mud end_stone".split()
    colors = "white orange magenta light_blue yellow lime pink gray light_gray cyan purple blue brown green red black".split()
    fresh = [dict(output="minecraft:"+c+"_glazed_terracotta", left="minecraft:"+a, right="minecraft:"+b, count=n)
             for c in colors if "minecraft:"+c+"_glazed_terracotta" not in EXPOSED
             for a in materials for b in materials if a != b for n in range(3,9)]
    need(len(shaped) >= 2 and len({c["output"] for c in fresh}) >= 2, "no independent reserve")
    return {"table":shaped, "inventory":fresh}


def sample(pool, secret, frozen, exclude=None):
    ctx = bytes.fromhex(frozen)
    def choose(stratum):
        allowed = [c for c in pool[stratum] if not exclude or c["output"] != exclude[stratum]["output"]]
        return pick(allowed, secret, b"W06/"+stratum.encode()+ctx)
    tool, case = choose("table"), choose("inventory")
    a, b, count = case["left"], case["right"], case["count"]
    ingredients = [a,a,b]
    recipe = "workshop:r"+sha(b"native-key/"+ctx+secret)[:32]
    fresh = dict(recipe=recipe, output=case["output"], demand=2*count-1, supplies={a:4,b:2}, grid=ingredients+[""],
                 data={"type":"minecraft:crafting_shapeless","ingredients":ingredients,
                       "result":{"id":case["output"],"count":count}})
    return dict(table=tool, inventory=fresh)


def freeze(root, audit):
    folder = root.parent
    master = folder.parent/"freeze.json"
    lock = read(master)
    need(folder.name == "candidate" and lock["predecessor"] == PREDECESSOR and lock["predecessorTree"] == TREE
         and lock["ek05Archive"] == ARCHIVE, "missing accepted EK05 release")
    meta = read(root/"metadata.json")
    need(meta["sourceCommit"] == lock["source"] and meta["sourceTree"] == lock["tree"] and not meta["dirty"]
         and meta["releaseSha256"] == lock["runs"]["candidate"]["sha256"], "changed candidate")
    prior = [folder.parent/"ek05/base-review.json", folder/"carry-trials-review.json"]
    need(all(read(p)["passed"] is True for p in prior), "unfinished comparisons")
    official = meta["binaries"]["officialServer"]
    data = read(root/"review/tools.json")
    need(official["sha256"] == SERVER and sha(canonical(data)) == TOOL_DIGEST, "unrecognized tool definitions")
    if not audit:
        live, _ = software(folder/"blind")
        need(live == lock and data == tool_data(Path(official["path"])), "changed installation")
        for entry in meta["binaries"].values():
            need(digest(Path(entry["path"])) == entry["sha256"], "changed W06 binary")
    pool = population(data)
    fact = lesson(root)
    world = root/"stopped/lesson"
    files = {p.relative_to(root).as_posix():digest(p) for p in world.rglob("*") if p.is_file()}
    return dict(master=digest(master), metadata=digest(root/"metadata.json"), prior=[digest(p) for p in prior],
                lesson=fact, snapshot=sha(canonical(files)), pool=sha(canonical(pool)),
                excluded=sorted(EXPOSED), sizes={k:len(v) for k,v in pool.items()}), pool


def draw(root):
    directory = root/"review"
    directory.mkdir()
    retain(directory/"tools.json", tool_data(Path(read(root/"metadata.json")["binaries"]["officialServer"]["path"])))
    inputs, pool = freeze(root, False)
    retain(directory/"freeze.json", {"at":time.time_ns(),"inputs":inputs})
    stamp = digest(directory/"freeze.json")
    opening, spare = secrets.token_bytes(32), secrets.token_bytes(32)
    chosen = sample(pool, opening, stamp)
    backup = sample(pool, spare, stamp, chosen)
    private = vault(root)
    private.mkdir(mode=0o700)
    retain(private/"reserve.json", {"case":backup,"opening":spare.hex()})
    retain(directory/"selection.json", dict(at=time.time_ns(), freeze=stamp, opening=opening.hex(),
           selected=chosen, id=sha(canonical(chosen)), reserve=seal(backup, spare, stamp)))
    sys.stdout.buffer.write(canonical(chosen))


def selected(root, audit):
    directory = root/"review"
    stamp = digest(directory/"freeze.json")
    pre = read(directory/"freeze.json")
    choice = read(directory/"selection.json")
    inputs, pool = freeze(root, audit)
    chosen = sample(pool, bytes.fromhex(choice["opening"]), stamp)
    need(pre["inputs"] == inputs and choice["at"] > pre["at"] and choice["freeze"] == stamp
         and choice["selected"] == chosen and choice["id"] == sha(canonical(chosen)), "changed challenge")
    if not audit:
        reserve = read(vault(root)/"reserve.json")
        secret = bytes.fromhex(reserve["opening"])
        need(sample(pool, secret, stamp, chosen) == reserve["case"]
             and seal(reserve["case"], secret, stamp) == choice["reserve"], "missing reserve")
    return choice


def events(root, player):
    return rows(root/"clients"/player/"events.jsonl")


def window(root, span):
    start, end = span["start"], span["end"]
    frames = [s for s in rows(root/"server/custody.jsonl") if start <= s["time"] <= end]
    need(len(frames) >= 2 and frames[0]["time"] == start and frames[-1]["time"] == end
         and all(b["gameTick"] == a["gameTick"]+1 for a,b in zip(frames,frames[1:])), "incomplete custody interval")
    for row in rows(root/"supervisor.jsonl"):
        if start <= row["time"]*1000 <= end:
            need(row["kind"] != "fixture-setup" and (row["kind"] != "console-lifecycle"
                 or row["data"]["commands"] == ["save-all flush"]), "privileged effect")
    return frames


def counts(slots, tracked=None):
    result = Counter()
    for row in slots:
        item = row["item"]
        if tracked is None or item in tracked:
            need(row["count"] > 0 and row["patch"] == "{}", "nondefault component or empty slot")
            result[item] += row["count"]
    return result


def actor(frame, worker, people):
    a = one(c for c in frame["actors"] if c["uuid"] == worker)
    need(set(frame["players"]) == set(people.values()) and all(p["survival"] for p in frame["players"].values())
         and len(frame["actors"]) == 2 and a["alive"] and not a["baby"] and not a["noAI"]
         and a["inventory"] == counts(a["slots"]), "missing participant")
    return a


def feedback(root, text, reply, start, end):
    need(any(r["kind"] == "command" and start <= r["time"]*1000 <= end and r["data"]["player"] == A
             and r["data"]["text"] == text and r["data"]["feedback"] == reply for r in rows(root/"supervisor.jsonl"))
         and any(e["kind"] == "feedback" and start <= e["time"] <= end and e["data"]["text"] == reply
                 for e in events(root,A)), "missing command feedback")


def baseline(root):
    record = read(root/"public-request.json")
    need(re.fullmatch(r"/aivillage kernel production-activity [0-9a-f-]{36} iron-ingot 8 4 201 7 9 201 7",
                      record["command"]) and record["reply"].endswith(" accepted=false reason=REQUEST_INVALID"),
         "unexpected baseline")
    feedback(root, record["command"], record["reply"], record["start"], record["end"])
    frames = window(root, record)
    for frame in frames:
        worker = actor(frame, record["worker"], record["players"])
        need(not worker["slots"] and frame["containerSlots"][FROM] == stack("minecraft:iron_block",1)
             and not frame["containerSlots"][TO] and counts(frame["players"][record["players"][B]]["slots"])[IRON] == 9,
             "baseline changed physical stock")
    clicks = [e["data"] for e in events(root,B) if action(e,"menu-click") and e["time"] < record["start"]]
    need(any(r["slot"] == 0 and r.get("quick") for r in clicks) and len(clicks) >= 5, "no player craft and stock")
    boxes = saved_slots(root/"server/game/world", (FROM, TO))
    need(boxes[FROM] == stack("minecraft:iron_block",1) and not boxes[TO], "unexpected baseline saves")
    return dict(request=record, frames=len(frames), menus=menus(events(root,A),{TO:[]}))


def loaded_grid(vanilla, case, expected, remain=None):
    cell = one(r for r in vanilla["grids"] if r["key"] == case["recipe"])
    recipe = vanilla[case["recipe"]]
    need(cell["grid"] == case["grid"] and cell["output"] == case["output"] == recipe["result"]["id"]
         and cell["count"] == expected == recipe["result"].get("count",1)
         and cell["remainders"] == (remain or []), "native manager disagrees with recipe or grid")
    if len(cell["grid"]) == 9 and case["output"] != "minecraft:bread":
        need(cell["stack"] == 1 and recipe["type"] == "minecraft:crafting_shaped", "not an unstackable tool")
    return cell


def near(pos, site):
    return math.dist(pos, [int(n)+.5 for n in site.split(",")]) <= 2.5


def custody(root, ticket, people, native):
    """Infer each transition only from slot deltas and the independently matched grid."""
    frames = window(root, ticket)
    case, worker = ticket["case"], ticket["worker"]
    result = native["output"]
    table = len(native["grid"]) == 9
    qty = Counter(c for c in native["grid"] if c)
    tracked = set(qty) | {result}
    n = math.ceil(case["demand"]/native["count"])
    primary, target = (FIRST, LAST) if result == GOLD else (FROM,TO)
    first = frames[0]
    sources = {primary:Counter(qty)}
    if table:
        sources[OTHER] = Counter({STICK:sources[primary].pop(STICK)})
    for loc, units in sources.items():
        need(counts(first["containerSlots"][loc],tracked) == {i:k*n for i,k in units.items()}, "incorrect initial stock")
    initial = {site:counts(values) for site,values in first["containerSlots"].items()}
    held = counts(actor(first,worker,people)["slots"])
    need(not any(held[i] or initial[target][i] for i in tracked), "preexisting product or material")
    stock = {k:v.copy() for k,v in initial.items()}
    owners = {uid:counts(row["slots"], tracked) for uid,row in first["players"].items()}
    changes, taken, batches, made, delivered = [], set(), 0, False, 0
    for frame in frames:
        a = actor(frame, worker, people)
        need(not any(counts(c["slots"],tracked) for c in frame["actors"] if c["uuid"] != worker)
             and not counts(frame["drops"],tracked)
             and owners == {uid:counts(p["slots"],tracked) for uid,p in frame["players"].items()},
             "external stock change")
        boxes = {loc:counts(slots) for loc,slots in frame["containerSlots"].items()}
        now = counts(a["slots"])
        if boxes == stock and now == held:
            continue
        moved = {loc for loc in stock if stock[loc] != boxes[loc]}
        need(batches < n and set(boxes) == set(stock), "extra transformation or changed participants")
        if moved and moved <= sources.keys():
            need(not made and not moved & taken, "duplicate or late withdrawal")
            for loc in moved:
                need(near(a["pos"],loc), "source out of reach")
                stock[loc] -= sources[loc]
                held += sources[loc]
            taken.update(moved)
            phase = "withdraw"
        elif not moved:
            need(not made and taken == set(sources) and near(a["pos"],TABLE if table else primary)
                 and (not table or "minecraft:crafting_table" in frame["crops"][TABLE]), "missing inputs or worksite")
            held -= qty
            held[result] += native["count"]
            made, phase = True, "craft"
        else:
            need(made and moved == {target} and near(a["pos"],target), "unearned or distant deposit")
            give = min(native["count"],case["demand"]-delivered)
            held[result] -= give
            stock[target][result] += give
            delivered += give
            batches += 1
            taken, made, phase = set(), False, "deposit"
        need(now == held and boxes == stock, "native loss, output, carrier or surplus mismatch")
        changes.append(dict(phase=phase, tick=frame["gameTick"], time=frame["time"], pos=a["pos"],
                            slots=a["slots"], sites={loc:frame["containerSlots"][loc] for loc in sorted(moved)}))
    need(delivered == case["demand"] and batches == n and held[result] == n*native["count"]-delivered,
         "incomplete batch or retained surplus")
    packets = menus((e for e in events(root,A) if changes[-1]["time"] <= e["time"] <= ticket["end"]),
                    {target:frames[-1]["containerSlots"][target]})
    return dict(frames=len(frames), changes=changes, menus=packets, delivered=delivered, retained=held[result])


def load_log(world):
    base = world/"data/cognitivecraft"
    header, separator, body = (base/"jobs/v1/state.jsonl").read_bytes().partition(b"\n")
    meta = decode(header)
    records = [decode(line) for line in body.splitlines()]
    need(separator and body.endswith(b"\n") and sha(body) == meta["sha256"] and meta["records"] == len(records)
         and all(r["kind"]=="job" and r["schema"] in (2,4) and r["request"]["world"]==meta["world"]
                 for r in records) and len({r["id"] for r in records}) == len(records), "invalid job snapshot")
    head = sha(meta["world"].encode())
    data = (base/"recipe-evidence/phases.jsonl").read_bytes()
    pending, completed = {}, {}
    for line in data.splitlines(keepends=True):
        row = decode(line)
        need(canonical(row)+b"\n" == line and row.pop("previous") == head, "discontinuous recipe journal")
        head = sha(line)
        token = row["token"]
        if row["kind"] == "prepare":
            need(token not in pending and token not in completed, "duplicate recipe intent")
            pending[token] = row
        else:
            request = pending.pop(token)
            need(row["kind"] == "result" and row["status"] == "APPLIED"
                 and row["intent"] == sha(canonical(request)), "missing native result")
            completed[token] = (request,row)
    need(not pending and read(base/"recipe-evidence-required.json") ==
         dict(schema=1, world=meta["world"], bytes=len(data), head=head), "unconfirmed or missing recipe suffix")
    return {r["id"]:r for r in records}, completed


def credit(root, world, ticket, identity, method, native):
    orders, results = load_log(world)
    job = orders[ticket["job"]["id"]]
    need(ticket["id"] == (job["id"] if ticket["planned"] else one(job["attempts"])["id"]),
         "unrelated public job or direct run")
    request = job["request"]
    args = request["request"]["arguments"]
    case = ticket["case"]
    target, count, demand = native["output"], native["count"], case["demand"]
    batches = math.ceil(demand/count)
    source, dest = (FIRST,LAST) if target == GOLD else (FROM,TO)
    order = args["order"]
    table = len(native["grid"]) == 9
    def point(k):
        return key([args[k][i] for i in "xyz"])
    need(job["state"] == "SUCCEEDED" and not job["children"] and not job["dependencies"]
         and (job["schema"] == 4) == ticket["planned"] and job["events"][-1]["revision"] == job["revision"]
         and request["principal"] == identity["players"][A] and request["request"]["capability"] == FAMILY
         and args["actor"]["entity"] == identity["entities"][A] == ticket["worker"]
         and args["actor"]["citizen"] == identity["citizens"][A] and args["amount"]["value"] == demand
         and point("source") == source and point("destination") == dest and point("worksite") == (TABLE if table else source)
         and order["output"] == target and order["table"] == table and order["recipe"] == native["key"]
         and order["units"] == count and order["inputs"] == sum(map(bool,native["grid"]))
         and args["batches"]["value"] == batches, "changed owner, goal or grid")
    if table:
        need(key([order["second"][i] for i in "xyz"]) == OTHER, "changed second source")
    attempt = one(job["attempts"])
    execution = one(attempt["executions"])
    ident = execution["artifact"]["sha256"]
    deadline = job["allowance"]["deadline"]
    need(execution["artifact"]["capability"] == FAMILY and ident == method and attempt["credited"] == demand
         and not attempt["uncertain"] and attempt["allowance"]["deadline"] == deadline
         and attempt["terminal"]["status"] == "SUCCEEDED", "incorrect execution, credit or deadline")
    receipts = attempt["resourceReceipts"]
    need(len(receipts) == 3*batches == len({r["operation"] for r in receipts})
         and {k for k,(p,_) in results.items() if p["root"] == job["id"]} ==
            {r["choice"]["journal"] for r in receipts}, "lost or repeated recipe phase")
    for i, row in enumerate(receipts):
        proof = row["choice"]
        prepare, result = results[proof["journal"]]
        batch, index = divmod(i,3)
        units = [order["inputs"],count,min(count,demand-batch*count)][index]
        need(row["stage"] == prepare["phase"] == ("WITHDRAW","CRAFT","DEPOSIT")[index]
             and row["quantity"] == units and row["operation"] == prepare["operation"]
             and proof["index"] == prepare["batch"] == batch and prepare["choice"] == proof["digest"] == order["digest"]
             and proof["root"] == prepare["root"] == job["id"] and proof["step"] == prepare["step"]
             and proof["attempt"] == prepare["attempt"] == attempt["id"] and proof["generation"] == prepare["generation"]
             and prepare["deadline"] == deadline and prepare["method"] == ident
             and proof["before"] == prepare["before"][0]["slots"] and proof["after"] == result["after"][0]["slots"]
             and proof["before"] != proof["after"], "invalid attribution of recipe event")
    feedback(root,ticket["text"],ticket["response"],ticket["start"],ticket["end"])
    return dict(pin=ident, job=job["id"], attempt=attempt["id"], revision=job["revision"], deadline=deadline,
                credited=demand, recipe=order, tokens=[r["choice"]["journal"] for r in receipts])


def saved_custody(world, frame, worker, sites=(FIRST,LAST,FROM,TO,OTHER)):
    boxes = saved_slots(world, sites)
    need(all(boxes[k] == frame["containerSlots"][k] for k in sites), "stopped chest mismatch")
    live = one(a for a in frame["actors"] if a["uuid"] == worker)
    villagers = []
    for path in (world/"dimensions/minecraft/overworld/entities").glob("r.*.mca"):
        _, rx, rz, _ = path.name.split(".")
        with path.open("rb") as f:
            pages = struct.unpack(">1024I", f.read(4096))
        for page, present in enumerate(pages):
            if not present:
                continue
            chunk = native_chunk(path,int(rx)*32+page%32,int(rz)*32+page//32)
            villagers.extend(e for e in chunk["Entities"] if e["id"] == "minecraft:villager"
                             and str(uuid.UUID(bytes=struct.pack(">4i", *e["UUID"]))) == worker)
    actor_state = one(villagers)
    inventory = actor_state["Inventory"]
    saved = Counter()
    for slot in inventory:
        need(not slot.get("components"), "changed saved components")
        saved[slot["id"]] += slot.get("count",1)
    need(actor_state["Health"] > 0 and saved == counts(live["slots"]), "saved carrier differs")
    return dict(worker=worker, carried=dict(saved), slots=inventory, boxes={k:boxes[k] for k in sites})


def evidence(root, ticket, identity, method, case, count, lane):
    need(ticket["case"] == case and ticket["planned"] == (lane == "planned"), "changed request")
    frame = one(s for s in rows(root/"server/observations.jsonl") if s["time"] == ticket["start"])
    need(frame["installedRecipes"] == identity["installed"], "wrong native registry")
    grid = loaded_grid(identity["installed"], case, count)
    world = root/"stopped"/lane
    return dict(grid=grid, custody=custody(root,ticket,identity["players"],grid),
                credit=credit(root,world,ticket,identity,method,grid))


def link(ir, observed):
    check, repeat, result = ir["body"]
    need(observed["status"] == 200 and observed["preflight"] == check["id"]
         and repeat["op"] == "repeat" and repeat["count"] == {"param":"batches"}
         and result == {"op":"result","value":{"param":"amount"}}
         and [c["id"] for c in repeat["body"]] == observed["cycle"]
         and sorted(observed["cycle"]) == sorted(observed["choices"]) and len(set(observed["choices"])) == 6,
         "generated proposal differs from the executable")
    for call in [check,*repeat["body"]]:
        need(call["kind"] == "primitive" and call["op"] == "call"
             and all(binding == {"param":name} for name,binding in call["args"].items()),
             "nonparametric craft operation")
    return dict(response=observed["outputSha256"], cycle=observed["cycle"], ir=sha(canonical(ir)))


def lesson(root):
    directory = root/DIR
    proof = read(directory/"lesson.json")
    world = root/"stopped/lesson"
    methods = catalog(world)
    need(set(methods) == {FAMILY}, "wrong number of admitted variants")
    entry, ir = methods[FAMILY]
    pin = entry["ref"]["sha256"]
    ticket = proof["ticket"]
    calls = list(rows(directory/"calls.jsonl"))
    marker = ticket["marker"]
    need(marker["outcome"] == "ADMITTED" and marker["artifactSha256"] == pin
         and 1 <= marker["modelCalls"] == len(calls) <= 2, "missing live admission")
    expected = dict(output=GOLD, demand=9, grid=["minecraft:gold_block","","",""],
                    recipe="minecraft:gold_ingot_from_gold_block")
    fact = evidence(root,ticket,proof,pin,expected,9,"lesson")
    last = window(root,ticket)[-1]
    return dict(delivery=fact, admission=entry["evidence"], pin=pin, variants=len(methods), cap=8, page=16,
                proposal=link(ir,calls[-1]), traffic=traffic(directory,"lesson",len(calls)),
                saved=saved_custody(world,last,ticket["worker"]))


def negative(root, info, label, reason, output):
    r = info[label]
    feedback(root, r["text"], r["response"], r["start"], r["end"])
    need(" "+output.split(":")[-1].replace("_","-")+" " in r["text"]
         and r["response"].endswith(" accepted=false reason="+reason), "wrong negative disposition")
    frames = window(root,r)
    for f in frames:
        need(f["containerSlots"] == frames[0]["containerSlots"]
             and actor(f,info["entities"][A],info["players"])["slots"]
             == actor(frames[0],info["entities"][A],info["players"])["slots"], "refusal had effects")
    return dict(reason=reason, frames=len(frames))


def lane_proof(root, lane, draw, pin):
    info = read(root/DIR/(lane+".json"))
    world = root/"stopped"/lane
    planned = lane == "planned"
    need(catalog(world) == catalog(root/"stopped/lesson") and "craftCatalog=["+pin+"/ADMITTED/COMPATIBLE]" in info["catalog"]
         and "inference=false" in info["catalog"], "hidden or changed method")
    public = dict(output=IRON, demand=8, grid=["minecraft:iron_block","","",""], recipe="minecraft:iron_ingot_from_iron_block")
    tool = dict(draw["table"], points=[7,201,10,6,201,7])
    custom = draw["inventory"]
    honey = dict(output="minecraft:honey_block",recipe="minecraft:honey_block",grid=[HONEY]*4)
    checks = {
        "public":evidence(root,info["public"],info,pin,public,9,lane),
        "table":evidence(root,info["table"],info,pin,tool,1,lane),
        "inventory":evidence(root,info["inventory"],info,pin,custom,custom["data"]["result"]["count"],lane),
        "noStation":negative(root, info, "missing", "FACILITY_MISSING",tool["output"]),
        "insufficient":negative(root, info, "short", "RESOURCE_MISSING",custom["output"]),
        "remainder":negative(root, info, "remainder", "UNSUPPORTED_PRIMITIVE",honey["output"]),
        "bottles":loaded_grid(info["installed"],honey,1,["minecraft:glass_bottle"]*4),
        "traffic":traffic(root/DIR,lane,0)}
    need("minecraft:air" in window(root,info["missing"])[0]["crops"][TABLE]
         and any(action(e,"place") and e["data"]["pos"] == [7,200,10] and
                 info["missing"]["end"] <= e["time"] <= info["table"]["start"] for e in events(root,B)),
         "station was not player placed")
    for name in ("table","inventory"):
        case = draw[name]
        prefix = "public" if name == "table" else "table"
        start = info[prefix]["end"]
        finish = info[name]["start"]
        supplies = case["supplies"]
        frames = (r for r in rows(root/"server/custody.jsonl") if start <= r["time"] <= finish)
        initial = next(frames)
        donor = info["players"][B]
        need(counts(initial["players"][donor]["slots"],supplies) == supplies, "donor missing material")
        prior = counts(initial["players"][donor]["slots"],supplies)
        for frame in frames:
            current = counts(frame["players"][donor]["slots"],supplies)
            held = sum((counts(frame["containerSlots"][pos],supplies) for pos in (FROM, OTHER)), Counter())
            need(current + held == supplies and current <= prior, "unearned stock")
            prior = current
        need(not prior and sum(action(e,"menu-click") and start <= e["time"] <= finish
                               and e["data"].get("quick",False) for e in events(root,B)) >= len(supplies),
             "missing player deposits")
    checks["saved"] = saved_custody(world,window(root,info["inventory"])[-1],info["entities"][A])
    orders, journal = load_log(world)
    if not planned:
        loser = info["public"]["other"]
        feedback(root,loser["text"],loser["response"],info["public"]["start"],info["public"]["end"])
        need(loser["id"] != info["public"]["id"] and not any(p["root"] == loser["id"] for p,_ in journal.values()),
             "competing writer")
        if loser["accepted"]:
            victim = orders[loser["id"]]
            need(victim["state"] in ("FAILED","CANCELLED","INTERRUPTED") and
                 not any(a["credited"] or a["effects"] for a in victim["attempts"]), "duplicate progress")
        checks["contender"] = dict(id=loser["id"],response=loser["response"])
    need(len(journal) == 15, "unexpected native operation")
    return checks


def legacy_neighbor(frame, neighbor, baker):
    # The original lesson citizen must remain visible but outside the field.
    matches = [a for a in frame["actors"] if a["uuid"] == neighbor]
    need(len(matches) == 1, "missing or duplicated lesson citizen")
    bystander = matches[0]
    x, y, z = bystander["pos"]
    need(neighbor != baker and bystander["alive"] and not bystander["baby"] and not bystander["noAI"]
         and not bystander["controlled"] and not bystander["inventory"] and not bystander["slots"]
         and 1.5 < x < 3.5 and 201 <= y < 202.5 and 1.5 < z < 4.5, "lesson citizen left the pen or acquired stock")


def legacy(root):
    info = read(root/DIR/"legacy.json")
    frames = window(root,info)
    recipe = dict(recipe="minecraft:bread", output="minecraft:bread", grid=["minecraft:wheat"]*3+[""]*6)
    changed = loaded_grid(info["installed"], recipe, 2)
    lesson = read(root/DIR/"lesson.json")
    original = loaded_grid(lesson["installed"], recipe, 1)
    neighbor = lesson["entities"][A]
    stock = []
    for row in frames:
        worker = actor(row,info["actor"],lesson["players"])
        legacy_neighbor(row,neighbor,info["actor"])
        need(not worker["inventory"].get("minecraft:bread") and not counts(row["containerSlots"][TO])["minecraft:bread"],
             "legacy fabricated bread")
        stock.append(worker["inventory"].get("minecraft:wheat",0))
    need(not stock[0] and stock[-1] >= 3 and stock == sorted(stock) and
         any(near(one(c for c in f["actors"] if c["uuid"] == info["actor"])["pos"],"10,201,7")
             for f,q in zip(frames,stock) if q >= 3), "legacy did not reach stocked craft step")
    need(any(e["kind"] == "feedback" and "blocked:CRAFT_BREAD" in e["data"]["text"]
             and info["start"] <= e["time"] <= info["end"] for e in events(root,B)), "wrong legacy outcome")
    return dict(original=original, changed=changed, retained=stock[-1], frames=len(frames), neighbor=neighbor,
                traffic=traffic(root/DIR,"legacy",0), saved=saved_custody(root/"stopped/legacy",frames[-1],info["actor"]))


def verify(folder, profile, report, audit=False):
    root = folder/profile
    lock = read(folder.parent/"freeze.json")
    need(lock["ek05Archive"] == ARCHIVE and lock["predecessor"] == PREDECESSOR
         and lock["predecessorTree"] == TREE, "wrong base")
    if profile == "base":
        need(folder.name == "ek05", "not the EK05 predecessor")
        report.update(traffic=runtime(root,lock,"ek05",1,"production-activity"), public=baseline(root))
        return
    need(profile == "craft" and folder.name == "candidate", "unknown lane")
    report["selection"] = selected(root, audit)
    report["lesson"] = read(root/"review/freeze.json")["inputs"]["lesson"]
    for lane in ("planned","direct"):
        report[lane] = lane_proof(root,lane,report["selection"]["selected"],report["lesson"]["pin"])
    report["legacy"] = legacy(root)
    history = list(rows(root/"supervisor.jsonl"))
    starts = [r["data"] for r in history if r["kind"] == "container-runtime"]
    stops = [r["data"] for r in history if r["kind"] == "process-stop-witness"]
    need(len(starts) == 13 and len(stops) == 12 and all(r["imageId"] in lock["images"].values() for r in starts)
         and len([r for r in starts if r["component"]=="ollama"]) == 1, "incomplete Compose launches")
    for component in ("server",A,B):
        saved = [r for r in stops if r["component"] == component]
        need(len(saved)==4, "missing process restart")
        for stop in saved:
            key = "observer.jar" if component == "server" else "client.jar"
            mods = {m["name"]:m["sha256"] for m in stop["process"]["mods"]}
            need(not stop["hard"] and not stop["state"]["Running"] and stop["state"]["ExitCode"] == 0
                 and any(s["component"] == component and s["id"] == stop["container"] for s in starts)
                 and mods[key] == lock["instruments"][key]
                 and mods["ai-villages-0.1.0.jar"] == lock["runs"]["candidate"]["sha256"], "changed process")
    need(len([r for r in history if r["kind"] == "installed"]) == 4, "incomplete handshakes")
    for record in (r["data"] for r in history if r["kind"] == "ordinary-players"):
        need(all({"craft","production-activity"} <= set(t) and not {"inference","enroll"} & set(t)
                 for t in record["trees"].values()), "unexpected privilege")


if __name__ == "__main__":
    operation, path = sys.argv[1:]
    folder = Path(path).resolve(strict=True)
    if operation == "draw":
        draw(folder)
    elif operation == "audit":
        mode = "base" if folder.name == "ek05" else "craft"
        report = {}
        verify(folder,mode,report,True)
        need(canonical(read(folder/(mode+"-review.json"))) == canonical({"passed":True, "evidence":report}),
             "archive replay differs")
    else:
        report, passed = {}, False
        try:
            verify(folder,operation,report)
            passed = True
        finally:
            retain(folder/(operation+"-review.json"), {"passed":passed, "evidence":report})
