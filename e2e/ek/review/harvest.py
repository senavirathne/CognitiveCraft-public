"""Independent W07 log draw and physical custody review. No driver or production imports."""
from collections import Counter
import math
from pathlib import Path
import re
import secrets
import sys
import time
from zipfile import ZipFile

from carry import SERVER
from craft import actor, counts, events, feedback, saved_custody, window
from movement import runtime
from oracle import A, B, action, canonical, catalog, decode, menus, need, one, read, rows, sha, traffic
from review import PREDECESSOR, TREE, digest, pick, retain, seal, software, vault

ARCHIVE = "5257de4f7a3c521eb399bf19c014bd05915b41766c00c6170560afb5ca96bbad"
FAMILY = "cognitivecraft:deliver_logs"
DIR = "cases/W07-HARVEST"
TARGET, NEIGHBOR, DEST = "6,201,5", "7,201,5", "9,201,7"
HAY, YOUNG = "7,201,12", "7,201,10"
WHEAT, SEEDS = "minecraft:wheat", "minecraft:wheat_seeds"
PUBLIC, OAK, BIRCH = "minecraft:spruce_log", "minecraft:oak_log", "minecraft:birch_log"
NATIVE_SHA = "e5e89afed8216f13bcf3619d1f73246ad859ef5ed330d95aaac5bc76bc2cfaf2"
EXPOSED = frozenset({PUBLIC, OAK, BIRCH})


def command(citizen, item):
    return f"/aivillage kernel gather-log {citizen} {item.removeprefix('minecraft:')} 1 6 201 5 7 201 5 9 201 7"


def near(pos, xyz):
    return math.dist(pos, [float(n)+.5 for n in xyz.split(",")]) <= 2.501


def farming(root, ticket, people, old):
    frames = window(root, ticket)
    worker = ticket["actor"]
    native = [actor(frame, worker, people) for frame in frames]
    need(not native[0]["slots"] and not frames[0]["drops"] and "age=7" in frames[0]["crops"][HAY]
         and "age=0" in frames[-1]["crops"][HAY] and all("age=2" in f["crops"][YOUNG] for f in frames),
         "need a single mature crop and unchanged young neighbor")
    need(all(not a["controlled"] for a in native) and all(
        any(e["kind"] == "feedback" and e["data"]["text"] == ticket[k] for e in events(root,B))
        for k in ("answer","status")), "legacy caller changed")
    got = next(i for i,a in enumerate(native) if a["inventory"].get(WHEAT))
    cut = next(i for i,f in enumerate(frames) if "age=7" not in f["crops"][HAY])
    need(near(native[cut]["pos"],HAY) and all(not a["slots"] for a in native[:got])
         and all(a["inventory"].get(WHEAT)==1 for a in native[got:]), "unwitnessed wheat")
    result = dict(worker=worker, harvest=frames[cut]["gameTick"], pickup=frames[got]["gameTick"],
                  held=native[got]["inventory"], replanted=1)
    if old:
        need(cut==got and not any(f["drops"] for f in frames), "fused intake did not reproduce")
        return result
    births = {d["uuid"]:d for d in frames[cut]["drops"]}
    need(births and got-cut >= 10 and all(d.get("owner")==worker and d["item"] in (WHEAT, SEEDS)
         and d["patch"]=="{}" and d["delayed"] and near(d["pos"],HAY) for d in births.values()),
         "missing native crop births")
    for i in range(cut,got):
        drops = frames[i]["drops"]
        need("minecraft:air" in frames[i]["crops"][HAY] and {d["uuid"] for d in drops}==set(births)
             and len(drops)==len(births) and all(all(d[k]==births[d["uuid"]][k] for k in ("item","owner","count","patch"))
                 for d in drops), "crop identity changed before pickup")
    loot = counts(births.values())
    need(loot[WHEAT]==1 and loot[SEEDS]>=1 and near(native[got]["pos"],HAY)
         and not frames[got]["drops"] and "age=0" in frames[got]["crops"][HAY]
         and counts(native[got]["slots"])+Counter({SEEDS:1})==loot, "unaccounted seed or wheat")
    return dict(result, entities=sorted(births), loot=loot)


def baseline(root):
    case = read(root/"public-request.json")
    need(re.fullmatch(re.escape(command("CITIZEN", PUBLIC)).replace("CITIZEN","[0-9a-f-]{36}"),case["text"])
         and "run=" not in case["reply"] and all("gather-log" not in t for t in case["trees"].values()),
         "not the original third-material refusal")
    feedback(root,case["text"],case["reply"],case["start"],case["end"])
    frames = window(root, case)
    for frame in frames:
        worker = actor(frame,case["worker"],case["players"])
        need(not worker["inventory"] and not frame["drops"] and not frame["containerSlots"][DEST]
             and PUBLIC in frame["crops"][TARGET] and OAK in frame["crops"][NEIGHBOR], "old request mutated stock")
    return dict(text=case["text"], reply=case["reply"], frames=len(frames),
                farm=farming(root,case["farm"],case["players"],True))


def native_data(jar):
    need(digest(jar)==SERVER,"unrecognized official server")
    with ZipFile(jar) as files:
        tag = decode(files.read("data/minecraft/tags/block/overworld_natural_logs.json"))["values"]
        return {item: decode(files.read("data/minecraft/loot_table/blocks/"+item.split(":")[1]+".json")) for item in tag}


def population(data):
    need(sha(canonical(data))==NATIVE_SHA,"installed native data changed")
    eligible = []
    for item,loot in sorted(data.items()):
        entry = {"type":"minecraft:item", "name":item}
        if item not in EXPOSED and loot["type"]=="minecraft:block" and loot["pools"]==[
                {"entries":[entry], "rolls":1, "condition":{"type":"minecraft:survives_explosion"}}]:
            eligible.append(item)
    need(len(eligible)>=2,"no unseen reserve")
    return eligible


def sample(pool, secret, frozen, exclude=None):
    ctx = bytes.fromhex(frozen)
    return dict(target=pick([item for item in pool if not exclude or item!=exclude["target"]],secret,b"W07/log/"+ctx),
                neighbor=pick([OAK,BIRCH],secret,b"W07/neighbor/"+ctx))


def check_break(frames, people, worker, changed):
    initial = frames[0]["nativeBlocks"][TARGET]
    speed = initial["speed"]
    ticks = math.ceil(speed*30)
    need(math.isfinite(speed) and 1<=ticks<=200 and changed>=ticks and initial["natural"]
         and not initial["requiresTool"] and not initial["blockEntity"],"unsupported or early break")
    for f in frames[changed-ticks:changed]:
        v = actor(f,worker,people)
        need(f["nativeBlocks"][TARGET]==initial and f["mobGriefing"] and f["blockDrops"]
             and v["controlled"] and v["grounded"] and not v["wet"] and v["emptyHands"]
             and not v["effects"] and near(v["pos"],TARGET), "wind-up was not legal throughout")
    return ticks


def delivery(frames, people, worker, item, neighbor, lane):
    """Only native state determines units. Receipts and saved participant logs must agree later."""
    first = frames[0]
    initial = counts(first["containerSlots"][DEST])
    expected = Counter() if lane=="lesson" else Counter({PUBLIC:1})
    need(initial == expected and item!=neighbor and first["nativeBlocks"][TARGET]["block"]==item,
         "unrecognized stock or selected target")
    previous = first["nativeBlocks"][NEIGHBOR]
    need(previous["block"]==neighbor and previous["natural"] and not previous["requiresTool"],
         "unqualified alternative")
    foreign = first["drops"]
    if lane=="foreign":
        tossed = one(foreign)
        need(tossed["item"]==item and tossed["count"]==2 and tossed.get("owner")==people[B]
             and tossed["patch"]=="{}", "no identical foreign stack")
    else:
        need(not foreign, "unexpected loose stock")
    original = None
    states, indices, track = [], [], []
    for index,frame in enumerate(frames):
        blocks = frame["nativeBlocks"]
        villager = actor(frame,worker,people)
        need(previous == blocks[NEIGHBOR] and blocks[TARGET]["block"] in (item,"minecraft:air","minecraft:moving_piston","minecraft:piston_head"),
             "substituted or changed adjacent block")
        need(all(not any(s["item"] in (item,neighbor) for s in player["slots"])
                 for player in frame["players"].values()),"a player touched the harvest")
        other = one(v for v in frame["actors"] if v["uuid"]!=worker)
        need(not other["inventory"], "bystander gained stock")
        for f in foreign:
            current = one(d for d in frame["drops"] if d["uuid"]==f["uuid"])
            need(all(current[k]==f[k] for k in ("owner","count","item","patch")), "foreign item was touched")
        drops = [d for d in frame["drops"] if not any(d["uuid"]==f["uuid"] for f in foreign)]
        if drops:
            d = one(drops)
            if not original:
                original=d["uuid"]
                need(near(d["pos"],TARGET) and d["delayed"], "drop not born at source")
            need(d["uuid"]==original and d.get("owner")==worker and d["count"]==1 and d["item"]==item
                 and d["patch"]=="{}", "changed drop identity")
            track.append(d["pos"])
        carried = counts(villager["slots"])
        chest = counts(frame["containerSlots"][DEST])
        need(carried in (Counter(),Counter({item:1})) and chest in (initial,initial+Counter({item:1})),
             "unexpected material or surplus")
        removed = blocks[TARGET]["block"]!=item
        need(int(removed)==len(drops)+carried[item]+chest[item],"unbalanced harvest")
        stage = len(drops)+2*carried[item]+3*chest[item]
        if not states or states[-1]!=stage:
            indices.append(index)
            states.append(stage)
    need(states==[0,1,2,3],"missing or replayed native custody transition")
    _,birth,pickup,deposit=indices
    length=check_break(frames,people,worker,birth)
    before=frames[pickup-1]
    last=one(d for d in before["drops"] if d["uuid"]==original)
    need(pickup-birth>=10 and math.dist(actor(frames[pickup],worker,people)["pos"], last["pos"])<=2.501
         and near(actor(frames[deposit],worker,people)["pos"],DEST),"pickup or deposit out of reach")
    if lane=="moved":
        lift=frames[birth:pickup]
        low=next((i for i,f in enumerate(lift) if "powered=false" in f["nativeBlocks"]["6,199,3"]["state"]
                 and f["nativeBlocks"]["6,200,5"]["block"]=="minecraft:air" and track[i][1]<=200.01),None)
        need(low is not None, "item never reached the lowered piston")
        high=next((i for i,f in enumerate(lift) if i>low and "powered=true" in f["nativeBlocks"]["6,199,3"]["state"]
                  and f["nativeBlocks"]["6,200,5"]["block"]=="minecraft:piston_head" and track[i][1]>=201),None)
        need(high is not None, "no powered head beneath the raised item")
        need(all(f["nativeBlocks"][TARGET]["block"]=="minecraft:air" for f in frames[birth:])
             and track[high][1]-track[low][1]>=.99, "no separate one-block lift or source changed")
    else:
        low=high=None
    return dict(item=item,neighbor=neighbor,drop=original,foreign=[d["uuid"] for d in foreign],ticks=length,
                changes=[frames[i]["gameTick"] for i in (birth,pickup,deposit)],travel=[track[0],track[-1]],
                apex=max(p[1] for p in track),liftTimes=([lift[low]["time"],lift[high]["time"]] if low is not None else None),
                lift=([track[low],track[high]] if low is not None else None),
                frames=len(frames),destination=frames[-1]["containerSlots"][DEST])


def journal(world, operation):
    path=world/("data/cognitivecraft/"+operation+"-evidence/v1/state.jsonl")
    header,_,body=path.read_bytes().partition(b"\n")
    head=decode(header)
    entries=[decode(line) for line in body.splitlines()]
    need(head["schema"]==1 and head["sha256"]==sha(body) and body.endswith(b"\n")
         and head["records"]==len(entries), "inconsistent native journal")
    return entries


def native_prefix(world, job, lane, stages):
    """Compare the saved native events to an independently observed physical prefix."""
    attempt=job["attempts"][-1] if stages else None
    run=attempt["id"] if lane=="returned" else job["submission"]
    expected=attempt["resourceReceipts"] if stages else []
    execution=catalog(world)[FAMILY][0]["evidence"]["id"] if lane=="lesson" else run
    events,ids=[],[]
    for index,op in enumerate(("harvest","pickup","deposit")):
        entries=journal(world,op)
        active=[e for e in entries if e["intent"]["key"]["attempt"]==run]
        need(len(active)==int(index<stages) and len(entries)==len(active)+int(lane!="lesson"),
             "extra native action or lost prefix")
        if not active:
            continue
        entry=one(active)
        intent,result=entry["intent"],entry["result"]
        key=intent["key"]
        receipt=result["receipt"]
        r=expected[index]
        need(key["root"]==key["step"]==job["id"] and key["ordinal"]==index+1
             and key["generation"]==job["generation"] and key["world"]==receipt["world"]
             and result["intent"]==sha(canonical(intent)) and result["live"]=="COMPLETE"
             and not result["failure"] and receipt["operation"]==intent["operation"]
             and receipt["drops"]==r["dropIds"] and receipt["entity"]==r["actor"]["entity"]
             and receipt["run"]==r["run"]==execution and receipt["sourceBlock"]==[6,201,5] and receipt["destination"]==[9,201,7]
             and all(receipt[k]==r[k] for k in ("principal","domain","id","batch","operation","item","quantity")),
             "saved operation detached from job or native item")
        events.append(entry)
        ids.append(receipt["id"])
    need(len(ids)==len(set(ids))==len(expected)==stages, "lost or repeated native receipt")
    if stages==3:
        cut,take,give=events
        need(take["intent"]["harvest"]==cut and give["intent"]["pickupPrefix"]["pickup"]==take
             and give["intent"]["receiptPrefix"]==[cut["result"]["receipt"],take["result"]["receipt"]],
             "events do not extend the original harvest")
        if lane=="restored":
            proof=give["verification"]
            need(proof["outcome"]=="SAVED_COMPLETE" and all(
                 proof[p]==give["result"][p] for p in ("chest","actor")), "unsettled saved participants")
    if stages and lane!="lesson":
        previous=one(e for e in entries if e["intent"]["key"]["attempt"]!=run)
        need(previous["intent"]["key"]["root"]!=job["id"] and previous["verification"]["outcome"]=="SAVED_COMPLETE"
             and previous["result"]["actor"]==events[0]["intent"]["actorBefore"]
             and previous["result"]["receipt"]["principal"]==job["request"]["principal"]
             and previous["result"]["receipt"]["drops"]!=expected[0]["dropIds"],"unproved participant handoff")
    return dict(receipts=ids,intents=[e["result"]["intent"] for e in events],
                actorRevisions=[e["result"]["actor"]["revision"] for e in events])


def order(root, ticket, identity, pin, lane, item, neighbor):
    from oracle import records
    worker=identity["entities"][A]
    people=identity["players"]
    world=root/"stopped"/lane
    view=ticket["view"]
    marker=view["marker"]
    need(ticket["text"]==command(identity["citizens"][A],item) and ticket["worker"]==worker
         and ticket["reply"]=="run="+ticket["run"]+" accepted=true" and marker["id"]==ticket["run"]
         and marker["artifactSha256"]==pin and view["responsibility"]["state"]=="SUCCEEDED"
         and marker["outcome"]==("ADMITTED" if lane=="lesson" else "SUCCEEDED"),"unexpected order, method or outcome")
    feedback(root,ticket["text"],ticket["reply"],ticket["start"],ticket["end"])
    frames = window(root,ticket)
    fact = delivery(frames, people, worker, item, neighbor, lane)
    current = [e for e in events(root,A) if ticket["start"] <= e["time"] <= ticket["end"]]
    packet = menus(current,{DEST:fact["destination"]})
    job = one(j for j in records(world,"jobs") if j["submission"]==ticket["run"])
    req=job["request"]
    args=req["request"]["arguments"]
    attempt=one(job["attempts"])
    need(req["principal"]==people[A] and args["actor"]["entity"]==worker and args["material"]["item"]==item
         and job["id"]==view["responsibility"]["id"] and job["state"]=="SUCCEEDED" and attempt["credited"]==1
         and not attempt["uncertain"],"saved order lost identity or credit")
    receipts=attempt["resourceReceipts"]
    need([r["stage"] for r in receipts]==["HARVEST","PICKUP","DEPOSIT"] and all(
        r["dropIds"]==[fact["drop"]] and r["item"]==item and r["quantity"]==1
        and r["actor"]["entity"]==worker and r["principal"]==people[A]
        and [r["sourceBlock"][k] for k in "xyz"]==[6,201,5] for r in receipts)
        and len({r["batch"] for r in receipts})==1 and len({r["operation"] for r in receipts})==3,
        "drop or delivery did not match original journal")
    return dict(fact,job=job["id"],attempt=attempt["id"],pin=pin,packet=packet,native=native_prefix(world,job,lane,3),
                saved=saved_custody(world,frames[-1],worker,(DEST,)))


def proposal(ir, row):
    need(row["status"]==200 and row.get("proposalSha256"), "missing external proposal")
    loop,result=ir["body"]
    need(loop["op"]=="repeat" and loop["count"]=={"param":"amount"}
         and result=={"op":"result","value":{"param":"amount"}}, "unbounded collection")
    body=loop["body"]
    wait=body[2]
    need(wait["op"]=="repeat" and wait["count"]=={"int":row["repeats"]} and 20<=row["repeats"]<=30,
         "wrong observation count")
    ops=body[:2]+[one(wait["body"])]+body[3:]
    called=[c["id"] for c in ops]
    need(called==row["prepare"]+[row["observe"]]+row["finish"] and set(called)==set(row["choices"])
         and all(c["op"]=="call" and c["kind"]=="primitive" for c in ops)
         and not any(item in canonical(ir).decode() for item in EXPOSED),"changed proposal or fixed species")
    return dict(order=called, observations=row["repeats"], digest=row["proposalSha256"])


def lesson(root):
    directory=root/DIR
    identity=read(directory/"lesson.json")
    world=root/"stopped/lesson"
    methods=catalog(world)
    need(set(methods)=={FAMILY},"unexpected prior harvest method")
    entry, ir=methods[FAMILY]
    pin=entry["ref"]["sha256"]
    ticket=identity["ticket"]
    calls=list(rows(directory/"calls.jsonl"))
    need(ticket["view"]["routing"]["status"]=="MISSING_IMPLEMENTATION"
         and 1<=ticket["view"]["marker"]["modelCalls"]==len(calls)<=2,"no live acquisition")
    return dict(pin=pin, admission=entry["evidence"], variants=len(methods),
                delivery=order(root,ticket,identity,pin,"lesson",PUBLIC,OAK),
                proposal=proposal(ir,calls[-1]), traffic=traffic(directory,"lesson",len(calls)))


def freeze(root, audit):
    folder=root.parent
    master=folder.parent/"freeze.json"
    lock=read(master)
    need(folder.name=="candidate" and lock["predecessor"]==PREDECESSOR and lock["predecessorTree"]==TREE
         and lock["ek06Archive"]==ARCHIVE,"wrong accepted source")
    meta=read(root/"metadata.json")
    need(meta["sourceCommit"]==lock["source"] and meta["sourceTree"]==lock["tree"] and not meta["dirty"]
         and meta["releaseSha256"]==lock["runs"]["candidate"]["sha256"],"changed release")
    prior=[folder.parent/"ek06/base-review.json",folder/"craft-review.json"]
    need(all(read(p)["passed"] is True for p in prior),"missing predecessor or W06")
    official=meta["binaries"]["officialServer"]
    data=read(root/"review/native.json")
    need(official["sha256"]==SERVER,"unrecognized installation")
    if not audit:
        live,_=software(folder/"blind")
        need(live==lock and data==native_data(Path(official["path"])),"changed installation")
        for entry in meta["binaries"].values():
            need(digest(Path(entry["path"]))==entry["sha256"],"changed W07 binary")
    pool=population(data)
    fact=lesson(root)
    world=root/"stopped/lesson"
    files={p.relative_to(root).as_posix():digest(p) for p in world.rglob("*") if p.is_file()}
    return dict(master=digest(master),metadata=digest(root/"metadata.json"),prior=[digest(p) for p in prior],
                lesson=fact,snapshot=sha(canonical(files)),pool=sha(canonical(pool)),
                excluded=sorted(EXPOSED),size=len(pool)),pool


def draw(root):
    directory = root/"review"
    directory.mkdir()
    retain(directory/"native.json", native_data(Path(read(root/"metadata.json")["binaries"]["officialServer"]["path"])))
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


def intervention(root, lane, case, item):
    key = {"foreign":"throw-stack","moved":"use","changed":"use","missing":"break","contest":"break"}[lane]
    ticket=case["ticket"]
    event=one(e for e in events(root,B) if action(e,key) and case["start"]<=e["time"]<=ticket["end"])
    need((event["time"] < ticket["start"]) == (lane in ("foreign","missing")), "wrong intervention order")
    if lane=="foreign":
        frames=window(root,dict(start=case["start"],end=ticket["start"]))
        before=counts(frames[0]["players"][case["players"][B]]["slots"])
        need(before=={item:2} and not frames[0]["drops"] and not frames[-1]["players"][case["players"][B]]["slots"],
             "no player stack debit")
    else:
        need(event["data"]["pos"]==({"moved":[6,199,3],"changed":[6,201,4]}.get(lane,[6,201,5])),"wrong player target")
    return event["time"]


def check_blocked(lane,job,ticket,player,worker):
    marker=ticket["view"]["marker"]
    view=ticket["view"]["responsibility"]
    need(lane in ("missing","contest") and view["submissionId"]==job["submission"]==ticket["run"]
         and all(job[k]==view[k] for k in ("id","state","reason","generation"))
         and marker["phase"]=="TERMINAL", "different submitted job or stale feedback")
    need(marker["outcome"]=="BLOCKED" and marker["id"]==ticket["run"]
         and marker["effects"]==marker["modelCalls"]==0 and job["reason"]==marker["reason"]
         and job["request"]["principal"]==player[A]
         and not job["usage"].get("COMMITTED_EFFECTS") and not job["children"],"unexpected blocked order")
    if lane=="missing":
        need(job["state"]=="FAILED" and not job["attempts"] and not job["usage"] and job["generation"]==0
             and job["reason"]=="RESOURCE_MISSING","attempt started without its material")
    else:
        # A refusal before dispatch has no assignment. After dispatch the failed
        # physical attempt closes and the original demand waits on the environment.
        need(len(job["attempts"])==1,"expected one closed assignment")
        attempt=one(job["attempts"])
        end=attempt["terminal"]
        need(job["state"]=="WAITING" and attempt["id"]==ticket["run"] and attempt["worker"]["entity"]==worker
             and job["generation"]==attempt["generation"]==1 and job["usage"]==attempt["usage"]
             and job["usage"].get("ELAPSED_TICKS",0)>0 and job["usage"].get("CALLS")==1
             and not attempt["uncertain"] and attempt["credited"]==attempt["effects"]==0
             and not attempt["resourceReceipts"] and end["status"]=="BLOCKED" and end["committedEffects"]==0
             and end["reason"]==job["reason"] and job["reason"] in {
                 "RESOURCE_MISSING","TARGET_UNAVAILABLE","TARGET_INVALID","STALE_OBSERVATION","RESOURCE_CHANGED"},
             "contested work must retain one blocked attempt and no delivery")


def removed(root, lane, case, item, neighbor):
    from oracle import records
    ticket=case["ticket"]
    frame_span=dict(start=case["start"],end=ticket["end"])
    frames=window(root,frame_span)
    player,worker=case["players"],case["entities"][A]
    need(ticket["text"]==command(case["citizens"][A],item) and ticket["reply"]=="run="+ticket["run"]+" accepted=true",
         "wrong twin")
    feedback(root,ticket["text"],ticket["reply"],ticket["start"],ticket["end"])
    at=intervention(root,lane,case,item)
    need(frames[0]["nativeBlocks"][TARGET]["block"]==item and not frames[0]["drops"], "target not originally present")
    change=next(i for i,f in enumerate(frames) if f["nativeBlocks"][TARGET]["block"]=="minecraft:air")
    need(at<=frames[change]["time"] and (frames[change]["time"]<=ticket["start"])==(lane=="missing")
         and (lane=="missing" or any(actor(f,worker,player)["controlled"] for f in frames[:change])),
         "missed target contest")
    for i,f in enumerate(frames):
        stock=counts(f["players"][player[B]]["slots"],{item})
        need(f["nativeBlocks"][TARGET]["block"]==(item if i<change else "minecraft:air")
             and f["nativeBlocks"][NEIGHBOR]==frames[0]["nativeBlocks"][NEIGHBOR]
             and f["nativeBlocks"][NEIGHBOR]["block"]==neighbor and not actor(f,worker,player)["inventory"]
             and counts(f["containerSlots"][DEST])=={PUBLIC:1}
             and all(d["item"]==item and d.get("owner")!=worker for d in f["drops"])
             and stock[item]+sum(d["count"] for d in f["drops"])==int(i>=change),"unbalanced contested source")
    world=root/"stopped"/lane
    job=one(j for j in records(world,"jobs") if j["submission"]==ticket["run"])
    check_blocked(lane,job,ticket,player,worker)
    return dict(job=job["id"],state=job["state"],attempts=len(job["attempts"]),usage=job["usage"],
                native=native_prefix(world,job,lane,0),
                reason=job["reason"],frames=len(frames),removed=frames[change]["gameTick"],
                saved=saved_custody(world,frames[-1],worker,(DEST,)))


def disturbed(root, case, item, neighbor, pin):
    """Moving the item by replacing the source cell must leave its pickup fenced."""
    from oracle import records
    t=case["ticket"]
    v=t["view"]["marker"]
    who=case["entities"][A]
    need(t["text"]==command(case["citizens"][A],item) and t["reply"]=="run="+t["run"]+" accepted=true"
         and v["id"]==t["run"] and v["outcome"]=="INTERRUPTED" and not v["modelCalls"] and v["effects"]==1
         and v["artifactSha256"]==pin, "unexpected response to revision loss")
    feedback(root,t["text"],t["reply"],t["start"],t["end"])
    when=intervention(root,"changed",case,item)
    frames=window(root,t)
    birth=next(i for i,f in enumerate(frames) if f["drops"])
    ticks=check_break(frames,case["players"],who,birth)
    first=frames[birth]
    d=one(first["drops"])
    need(d["item"]==item and d["count"]==1 and d["owner"]==who and d["patch"]=="{}" and d["delayed"]
         and near(d["pos"],TARGET) and first["time"]<=when, "missing original item")
    head=next(f for f in frames[birth:] if f["nativeBlocks"][TARGET]["block"]=="minecraft:piston_head"
              and "powered=true" in f["nativeBlocks"]["6,201,4"]["state"])
    need(when<=head["time"] and frames[-1]["nativeBlocks"][TARGET]["block"]=="minecraft:air", "missing physical replacement")
    for i,f in enumerate(frames):
        need(not actor(f,who,case["players"])["inventory"] and counts(f["containerSlots"][DEST])=={PUBLIC:1}
             and f["nativeBlocks"][NEIGHBOR]["block"]==neighbor and f["nativeBlocks"][NEIGHBOR]==frames[0]["nativeBlocks"][NEIGHBOR]
             and (f["nativeBlocks"][TARGET]["block"]==item)==(i<birth) and all(
             not counts(p["slots"],{item,neighbor}) for p in f["players"].values()),"unexplained stock in revision control")
        if i>=birth:
            still=one(f["drops"])
            need(all(still[k]==d[k] for k in ("uuid","item","count","patch","owner")), "lost custody after revision change")
    world=root/"stopped/changed"
    job=one(j for j in records(world,"jobs") if j["submission"]==t["run"])
    attempt=one(job["attempts"])
    receipt=one(attempt["resourceReceipts"])
    need(job["state"]=="INTERRUPTED" and attempt["uncertain"] and not attempt["credited"]
         and receipt["stage"]=="HARVEST" and receipt["dropIds"]==[d["uuid"]] and receipt["item"]==item
         and receipt["actor"]["entity"]==who and receipt["principal"]==case["players"][A], "unfenced pickup")
    return dict(drop=d["uuid"],ticks=ticks,harvest=first["gameTick"],replacement=head["gameTick"],
                job=job["id"],state=job["state"],credit=attempt["credited"],frames=len(frames),
                native=native_prefix(world,job,"changed",1),
                saved=saved_custody(world,frames[-1],who,(DEST,)))


def legacy(root, case):
    detail=farming(root,case["farm"],case["players"],False)
    need([r["item"] for r in case["unsupported"]]==["minecraft:iron_ore","minecraft:stripped_oak_log"],"missing control")
    refused=[]
    for i,test in enumerate(case["unsupported"]):
        feedback(root,test["text"],test["reply"],test["start"],test["end"])
        need(test["text"]==command(case["citizens"][A],test["item"]) and
             test["reply"].endswith(" accepted=false reason=UNSUPPORTED_PRIMITIVE"), "unexpected unsupported outcome")
        for frame in window(root,test):
            v=actor(frame,case["entities"][A],case["players"])
            witness=frame["nativeBlocks"][TARGET]
            need(witness["block"]==test["item"] and not witness["natural"] and witness["requiresTool"]==(i==0)
                 and v["emptyHands"] and not v["inventory"] and not v["controlled"]
                 and counts(frame["containerSlots"][DEST])=={PUBLIC:1}, "unsupported native effect")
        refused.append(test["item"])
    return dict(detail,refused=refused)


def restored(root, mixed):
    from oracle import records
    info=read(root/DIR/"restored.json")
    frames=window(root,info)
    t=mixed["ticket"]
    need(info["run"]==t["run"] and frames[-1]["gameTick"]-frames[0]["gameTick"]>=80,"no restart observation")
    before=one(j for j in records(root/"stopped/mixed","jobs") if j["submission"]==info["run"])
    after=one(j for j in records(root/"stopped/restored","jobs") if j["submission"]==info["run"])
    need(before==after and after["state"]=="SUCCEEDED","changed original settlement")
    for f in frames:
        need(not actor(f,t["worker"],mixed["players"])["inventory"] and not f["drops"]
             and counts(f["containerSlots"][DEST])=={PUBLIC:1,t["item"]:1}
             and f["nativeBlocks"][TARGET]["block"]=="minecraft:air","lost or duplicated harvest")
    prefix=native_prefix(root/"stopped/restored",after,"restored",3)
    need(prefix==native_prefix(root/"stopped/mixed",before,"mixed",3),"restart changed a native operation")
    return dict(job=before["id"],native=prefix,saved=saved_custody(root/"stopped/restored",frames[-1],t["worker"],(DEST,)),
                packet=menus([e for e in events(root,A) if info["start"]<=e["time"]<=info["end"]],
                             {DEST:frames[-1]["containerSlots"][DEST]}),frames=len(frames))


def resumed(root, case, target, neighbor, pin):
    from oracle import records
    original=read(root/DIR/"contest.json")
    who=original["entities"][A]
    people=original["players"]
    ticket=original["ticket"]
    run=ticket["run"]
    world=root/"stopped/returned"
    before=one(j for j in records(root/"stopped/contest","jobs") if j["submission"]==run)
    after=one(j for j in records(world,"jobs") if j["submission"]==run)
    need(case["job"]==before["id"] and case["run"]==run and case["item"]==target and case["visible"]==1
         and after["state"]=="SUCCEEDED" and after["generation"]==2 and before["state"]=="WAITING"
         and all(before[k]==after[k] for k in ("id","allowance","request","submission","dependencies","children"))
         and len(after["attempts"])==2 and after["attempts"][0]==one(before["attempts"])
         and case["end"]<=before["allowance"]["deadline"], "order replaced, restarted or expired")
    first,last=after["attempts"]
    need(first["worker"]==last["worker"] and last["worker"]["entity"]==who
         and not first["credited"] and last["credited"]==1 and last["effects"]==3 and not last["uncertain"]
         and last["generation"]==2 and last["terminal"]["status"]=="SUCCEEDED" and first["id"]!=last["id"]
         and all(one(a["executions"])["artifact"]["sha256"]==pin for a in (first,last))
         and all(after["usage"].get(k,0)>=n for k,n in
                 (Counter(first["usage"])+Counter(last["usage"])).items()), "worker, method, debit or credit drift")
    frames=window(root,case)
    history=[e for e in events(root,B) if case["start"]<=e["time"]<=case["end"]]
    place=one(e for e in history if action(e,"place"))
    material=next(i for i,f in enumerate(frames) if f["nativeBlocks"][TARGET]["block"]==target)
    need(material>0 and place["data"]["pos"]==[6,200,5]
         and place["time"]<=frames[material]["time"]<=case["returned"]
         and counts(frames[material-1]["players"][people[B]]["slots"],{target})=={target:1},
         "no held survival placement")
    for f in frames[:material]:
        loose=f["drops"]
        held=counts(f["players"][people[B]]["slots"],{target})
        need(f["nativeBlocks"][TARGET]["block"]=="minecraft:air"
             and f["nativeBlocks"][NEIGHBOR]["block"]==neighbor
             and counts(f["containerSlots"][DEST])=={PUBLIC:1}
             and not actor(f,who,people)["inventory"]
             and not counts(f["players"][people[A]]["slots"],{target,neighbor})
             and all(d["item"]==target and d.get("owner")!=who for d in loose)
             and held[target]+sum(d["count"] for d in loose)==1,"lost or duplicated player material")
    delivered=delivery(frames[material:],people,who,target,neighbor,"returned")
    active=[e for e in events(root,A) if case["start"]<=e["time"]<=case["end"]]
    packet=menus(active,{DEST:delivered["destination"]})
    query="/aivillage kernel job-status "+after["id"]
    need(case["before"]=="job="+after["id"]+" state=WAITING delivered=0 reason=RESOURCE_MISSING"
         and case["after"]=="job="+after["id"]+" state=SUCCEEDED delivered=1 reason=null"
         and all(e["data"]["text"]==query for e in rows(root/"supervisor.jsonl")
             if e["kind"]=="command" and case["start"]<=e["time"]*1000<=case["end"]),
         "new demand or wrong feedback after recovery")
    for status in ("before","after"):
        feedback(root,query,case[status],case["start"],case["end"])
    receipts=last["resourceReceipts"]
    need([r["stage"] for r in receipts]==["HARVEST","PICKUP","DEPOSIT"]
         and all(r["dropIds"]==[delivered["drop"]] and r["item"]==target and r["quantity"]==1
                 and r["actor"]["entity"]==who and r["principal"]==people[A] for r in receipts),
         "replacement was not delivered by this worker")
    return dict(delivered,job=after["id"],deadline=after["allowance"]["deadline"],pin=pin,
                attempts=[first["id"],last["id"]],before=before["usage"],after=after["usage"],
                placement=frames[material]["gameTick"],packet=packet,native=native_prefix(world,after,"returned",3),
                saved=saved_custody(world,frames[-1],who,(DEST,)))


def verify(folder,profile,report,audit=False):
    root=folder/profile
    lock=read(folder.parent/"freeze.json")
    need(lock["ek06Archive"]==ARCHIVE and lock["predecessor"]==PREDECESSOR
         and lock["predecessorTree"]==TREE,"wrong release")
    if profile=="base":
        need(folder.name=="ek06","not the EK06 predecessor")
        report.update(traffic=runtime(root,lock,"ek06",1,"gather-birch"),public=baseline(root))
        return
    need(profile=="harvest" and folder.name=="candidate","unknown lane")
    report["selection"]=selected(root,audit)
    draw=report["selection"]["selected"]
    report["lesson"]=read(root/"review/freeze.json")["inputs"]["lesson"]
    pin=report["lesson"]["pin"]
    source=read(root/DIR/"lesson.json")
    for lane in ("mixed","missing","foreign","contest","moved","changed","farm","restored","returned"):
        methods=catalog(root/"stopped"/lane)
        need(set(methods)=={FAMILY} and methods[FAMILY][0]["ref"]["sha256"]==pin,"changed repertoire")
        info=read(root/DIR/(lane+".json"))
        if lane not in ("restored","returned"):
            need(all(info[k]==source[k] for k in ("players","entities","citizens")),"changed identities")
        if lane=="restored":
            fact=restored(root,read(root/DIR/"mixed.json"))
        elif lane=="returned":
            fact=resumed(root,info,draw["target"],draw["neighbor"],pin)
        elif lane=="changed":
            fact=disturbed(root,info,draw["target"],draw["neighbor"],pin)
        elif lane=="farm":
            fact=legacy(root,info)
        elif lane in ("contest","missing"):
            fact=removed(root,lane,info,draw["target"],draw["neighbor"])
        else:
            fact=order(root,info["ticket"],info,pin,lane,draw["target"],draw["neighbor"])
            if lane!="mixed":
                fact["playerAction"]=intervention(root,lane,info,draw["target"])
                if lane=="moved":
                    low,high=fact["liftTimes"]
                    need(low<=fact["playerAction"]<=high,"piston use outside the movement interval")
        report[lane]=dict(fact,traffic=traffic(root/DIR,lane,0))
    history=list(rows(root/"supervisor.jsonl"))
    starts=[r["data"] for r in history if r["kind"]=="container-runtime"]
    stops=[r["data"] for r in history if r["kind"]=="process-stop-witness"]
    need(len(starts)==31 and len(stops)==30 and all(r["imageId"] in lock["images"].values() for r in starts)
         and len([r for r in starts if r["component"]=="ollama"])==1,"missing process starts")
    for component in ("server",A,B):
        saved=[r for r in stops if r["component"]==component]
        need(len(saved)==10,"missing restart")
        for stop in saved:
            key="observer.jar" if component=="server" else "client.jar"
            mods={m["name"]:m["sha256"] for m in stop["process"]["mods"]}
            need(not stop["hard"] and not stop["state"]["Running"] and stop["state"]["ExitCode"]==0
                 and any(s["component"]==component and s["id"]==stop["container"] for s in starts)
                 and mods[key]==lock["instruments"][key]
                 and mods["ai-villages-0.1.0.jar"]==lock["runs"]["candidate"]["sha256"],"changed process")
    ordinary=[r for r in history if r["kind"]=="ordinary-players"]
    need(len([r for r in history if r["kind"]=="installed"])==10 and len(ordinary)>=10,"incomplete handshakes")
    need(all({"gather-log","gather-oak","gather-birch"}<=set(t) and not {"enroll","inference"} & set(t)
             for r in ordinary for t in r["data"]["trees"].values()),"unexpected command tree")


if __name__=="__main__":
    operation,path=sys.argv[1:]
    folder=Path(path).resolve(strict=True)
    if operation=="draw":
        draw(folder)
    elif operation=="audit":
        mode="base" if folder.name=="ek06" else "harvest"
        report={}
        verify(folder,mode,report,True)
        need(canonical(read(folder/(mode+"-review.json")))==canonical({"passed":True,"evidence":report}),
             "archive replay differs")
    else:
        report,passed={},False
        try:
            verify(folder,operation,report)
            passed=True
        finally:
            retain(folder/(operation+"-review.json"),{"passed":passed,"evidence":report})
