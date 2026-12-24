"""W05. Select from the installed tag and reconstruct custody independently of the player driver."""
from pathlib import Path
import math
import re
import secrets
import struct
import sys
import time
import uuid
from zipfile import ZipFile

from movement import runtime
from oracle import A, B, action, canonical, decode, key, menus, native_chunk, need, one, read, rows, sha, stack
from review import PREDECESSOR, TREE, digest, pick, retain, seal, software, vault

PUBLIC = "minecraft:clay_ball"
SERVER = "a362163eec5d1612d520772bc16e5b39c09e3b234fdc045f56bf544284ee8ae6"
TAG = "9a39f4299a0b98fd5a0f18aceeb7d66b58011c759ab6fd5c1f270fb14c1f0c51"
EXPOSED = frozenset({
    # Run 51457251094
    "minecraft:cyan_dye",
    # Run 51411636158
    "minecraft:light_blue_dye",
    # Run 51348454034
    "minecraft:magenta_dye",
    # Run 51280045396
    'minecraft:white_dye',
    # Run 51128157012
    'minecraft:brown_dye',
    # Run 51091937487
    'minecraft:pink_dye',
    # Run 51059052990
    'minecraft:yellow_dye',
})
SOURCE, DEST = "2,201,8", "15,201,8"
DIM = "minecraft:overworld"
SITES = ["chest:"+DIM+"/"+p for p in (SOURCE, DEST)]
POSITIVES = ("intact", "edited")
CHALLENGES = ("revoked", "cut", "replacement", "full", "competing")
LOGISTICS = "/aivillage kernel logistics "
STORAGE = "/aivillage kernel storage "
STONE = "minecraft:stone"


def population(tag):
    need(sha(tag) == TAG, "unqualified item tag")
    items = decode(tag)["values"]
    need(len(items) == len(set(items)) == 16 and all(re.fullmatch("minecraft:[a-z_]+_dye", i) for i in items),
         "unsupported family")
    return [{"item": value} for value in sorted(items) if value not in EXPOSED]


def freeze(folder, audit):
    master = folder.parent/"freeze.json"
    lock = read(master)
    if not audit:
        actual, _ = software(folder/"blind")
        need(actual == lock, "changed transfer freeze")
    installed = read(folder/"carry/metadata.json")["binaries"]["officialServer"]
    need(lock["predecessor"] == PREDECESSOR and lock["predecessorTree"] == TREE
         and installed["sha256"] == SERVER, "wrong installation")
    prior = [folder.parent/"ek04/carry-review.json", folder/"boundary-review.json", folder/"carry-review.json"]
    need(all(read(path)["passed"] is True for path in prior), "unfinished public comparison")
    tag = folder/"carry-tag.json"
    if not audit:
        binary = Path(installed["path"])
        need(digest(binary) == SERVER, "changed server")
        with ZipFile(binary) as source:
            need(source.read("data/minecraft/tags/item/dyes.json") == tag.read_bytes(), "uninstalled tag")
    pool = population(tag.read_bytes())
    need(len(pool) >= 2, "missing reserve")
    return {"manifest":digest(master), "prior":[digest(p) for p in prior], "tag":TAG,
            "pool":sha(canonical(pool)), "size":len(pool)}, pool


def draw(folder):
    server = read(folder/"carry/metadata.json")["binaries"]["officialServer"]
    need(digest(Path(server["path"])) == SERVER, "wrong server")
    with ZipFile(server["path"]) as source, (folder/"carry-tag.json").open("xb") as stream:
        stream.write(source.read("data/minecraft/tags/item/dyes.json"))
    facts, pool = freeze(folder, False)
    retain(folder/"carry-freeze.json", {"at":time.time_ns(), "inputs":facts})
    stamp = digest(folder/"carry-freeze.json")
    opening, spare = secrets.token_bytes(32), secrets.token_bytes(32)
    case = pick(pool, opening, b"W05"+bytes.fromhex(stamp))
    reserve = pick([r for r in pool if r != case], spare, b"W05-reserve"+bytes.fromhex(stamp))
    private = vault(folder/"carry-trials")
    private.mkdir(mode=0o700)
    retain(private/"reserve.json", {"case":reserve, "opening":spare.hex()})
    retain(folder/"carry-selection.json", {"freeze":stamp, "at":time.time_ns(), "selected":case,
           "opening":opening.hex(), "id":sha(canonical(case)), "reserve":seal(reserve, spare, stamp)})


def selected(folder, audit):
    facts, pool = freeze(folder, audit)
    path = folder/"carry-freeze.json"
    prior, stamp = read(path), digest(path)
    choice = read(folder/"carry-selection.json")
    case = pick(pool, bytes.fromhex(choice["opening"]), b"W05"+bytes.fromhex(stamp))
    need(prior["inputs"] == facts and choice["freeze"] == stamp and prior["at"] <= choice["at"]
         and choice["id"] == sha(canonical(case)) and case == choice["selected"], "changed draw")
    if not audit:
        spare = read(vault(folder/"carry-trials")/"reserve.json")
        opening = bytes.fromhex(spare["opening"])
        other = pick([r for r in pool if r != case], opening, b"W05-reserve"+bytes.fromhex(stamp))
        need(other == spare["case"] and seal(other, opening, stamp) == choice["reserve"], "changed reserve")
    return choice


def jobs(world, identity):
    path = world/"data/cognitivecraft/jobs/v1/state.jsonl"
    if not path.exists():
        return {}
    header, _, body = path.read_bytes().partition(b"\n")
    meta = decode(header)
    records = [decode(line) for line in body.splitlines()]
    need(meta["schema"] == 5 and meta["world"] == identity and sha(body) == meta["sha256"]
         and meta["records"] == len(records) == len({j["id"] for j in records})
         and all(j["kind"] == "job" and j["request"]["world"] == identity and j["schema"] == 1
                 for j in records), "invalid courier jobs")
    return {j["id"]:j for j in records}


def metadata(world, case):
    envelope = read(world/"data/cognitivecraft/storage/v1/metadata.current.json")
    data = envelope["payload"]
    need(sha(canonical(data)+b"\n") == envelope["checksum_sha256"] and len(data["records"]) == 2
         and len(data["bindings"]) == 2, "unexpected storage registry")
    endpoints = []
    for p, pos, roles in ((A, SOURCE, "MATERIALS"), (B, DEST, "OUTPUT")):
        store = case["stores"][len(endpoints)]
        binding, record = [one(r for r in data[k] if r["storage_id"] == store) for k in ("bindings", "records")]
        member = one(binding["members"])
        need(key([member[k] for k in "xyz"]) == pos and binding["dimension"] == DIM
             and binding["binding_generation"] == record["stamp"]["generation"] == 1
             and binding["world_id"] == data["world_id"] == record["world_id"]
             and record["owner"] == {"id":case["players"][p], "kind":"PLAYER"}
             and record["roles"] == [roles], "changed endpoint, generation or owner")
        endpoints.append((member, record["acl"]))
    return data["world_id"], endpoints


def access(endpoints, case, name):
    for index, (_, acl) in enumerate(endpoints):
        players = (A,B) if name == "competing" else () if index and name == "revoked" else (A,)
        expected = [{"subject":{"id":case["players"][p], "kind":"PLAYER"},
                     "permissions":["DEPOSIT" if index else "WITHDRAW"]} for p in players]
        need(sorted(map(canonical, acl)) == sorted(map(canonical, expected)), "wrong storage permission")


def entity_id(row):
    return str(uuid.UUID(bytes=struct.pack(">4i", *row["UUID"])))


def saved(world, case, name, expected, registry, restored=False):
    level = world/"dimensions/minecraft/overworld"
    chunk = native_chunk(level/"region/r.0.0.mca", 0, 0)
    people = {}
    for index, pos in enumerate((SOURCE, DEST)):
        be = one(r for r in chunk["block_entities"] if key([r[k] for k in "xyz"]) == pos)
        need(be["id"] == ("minecraft:barrel" if index else "minecraft:chest") and "LootTable" not in be,
             "wrong block entity")
        member, _ = registry[index]
        marker = be.get("cognitivecraft_storage_v1", {})
        matches = marker.get("incarnation") == member["incarnation_id"] and marker.get("generation") == member["marker_generation"]
        need(matches == (not index or name != "replacement"), "wrong physical storage identity")
        slots = [s for i in be.get("Items", []) for s in stack(i["id"], i.get("count",1), i["Slot"])]
        need(not any(i.get("components") for i in be.get("Items", []))
             and slots == containers(name, case["item"], expected)[pos], "changed saved stock")
        people[SITES[index]] = be
    villagers = []
    # Search the entire populated entity region around both stores, including the adjacent chunks.
    for path in sorted((level/"entities").glob("r.*.mca")):
        _, rx, rz, _ = path.name.split(".")
        with path.open("rb") as f:
            pages = struct.unpack(">1024I", f.read(4096))
        for page, present in enumerate(pages):
            if not present:
                continue
            cx, cz = int(rx)*32 + page%32, int(rz)*32 + page//32
            frame = native_chunk(path, cx, cz)
            for e in frame["Entities"]:
                if e["id"] == "minecraft:villager":
                    villagers.append((e, [cx,cz]))
                if e["id"] == "minecraft:item":
                    need(e["Item"]["id"] != case["item"], "loose cargo")
    for p, count in ((A, expected[1]), (B, expected[3])):
        identity = case["actors"][p]
        villager, coords = one((v,c) for v,c in villagers if entity_id(v) == identity)
        inventory = villager["Inventory"]
        need(villager["Health"] > 0 and not villager.get("NoAI") and
             [s for slot,i in enumerate(inventory) for s in stack(i["id"], i.get("count",1), slot)]
             == held(case["item"], p, count, restored)
             and not any(i.get("components") for i in inventory), "saved carrier stock")
        if "cognitivecraft_entity_trail" in villager or (
                "cognitivecraft_deposit_evidence" in villager
                and decode(villager["cognitivecraft_deposit_evidence"])["revision"] > 0):
            trail = decode(villager["cognitivecraft_entity_trail"])
            need(trail["complete"] and trail["entity"] == identity and trail["current"] == coords
                 and coords in trail["chunks"], "unresolved carrier trail")
        people["actor:"+DIM+"/"+identity] = villager
    return people


def held(item, player, count, restored=False):
    if player == A:
        need(count >= 3, "spent prior stock")
        # The vanilla villager loader combines compatible stacks. The writer preserved the original slot.
        if not restored:
            return stack(item, 3) + stack(item, count-3, 1)
    return stack(item, count)


def containers(name, item, vector):
    destination = stack(item, vector[2])
    if name == "full":
        need(not destination, "credit into full storage")
        destination = [s for i in range(27) for s in stack(STONE, 1, i)]
    return {SOURCE:stack(item, vector[0]), DEST:destination}


# Order of coordinates is source, Ada, barrel, Bea, PlayerB.
INITIAL = (10, 3, 2, 0, 0)
PICKED = (6, 7, 2, 0, 0)
PLACED = (6, 3, 6, 0, 0)
FILLED = (10, 3, 0, 0, 2)


def participant(row, case, name, restored=False):
    item = case["item"]
    actors = {actor["uuid"]:actor for actor in row["actors"]}
    people = row["players"]
    ids = case["players"]
    need(set(actors) == set(case["actors"].values()) and len(row["actors"]) == 2
         and set(people) == set(ids.values()) and all(p["survival"] for p in people.values()),
         "foreign actor or spectator")
    boxes = row["containerSlots"]
    def quantity(slots):
        return sum(s["count"] for s in slots if s["item"] == item)
    need(not any(quantity(s) for pos,s in boxes.items() if pos not in (SOURCE,DEST))
         and not quantity(row["drops"]) and not quantity(people[ids[A]]["slots"]), "untracked stock")
    carriers = []
    for p in (A, B):
        actor = actors[case["actors"][p]]
        count = quantity(actor["slots"])
        need(actor["slots"] == held(item, p, count, restored) and actor["inventory"] == ({item:count} if count else {})
             and actor["alive"] and not actor["noAI"] and not actor["baby"], "carrier slots or AI changed")
        carriers.append(count)
    b_slots = [s for s in people[ids[B]]["slots"] if s["item"] == item]
    need(all(s["patch"] == "{}" for s in b_slots), "edited components")
    stock = (quantity(boxes[SOURCE]), carriers[0], quantity(boxes[DEST]), carriers[1], quantity(b_slots))
    total = 11 if restored and name == "cut" and stock == (6,3,2,0,0) else 15
    need(sum(stock) == total and {p:boxes[p] for p in (SOURCE, DEST)} == containers(name,item,stock),
         "unbalanced or substituted participant")
    return stock


def trajectory(name, vectors):
    if name == "competing":
        allowed = [[INITIAL, (2,11,2,0,0), (2,3,10,0,0)], [INITIAL, (2,3,2,8,0), (2,3,10,0,0)]]
    elif name == "full":
        allowed = [[FILLED], [FILLED,(6,7,0,0,2)]]
    elif name == "replacement":
        allowed = [[INITIAL]]
    elif name == "revoked":
        allowed = [[INITIAL, PICKED]]
    else:
        need(name in (*POSITIVES, "cut"), "unknown case")
        allowed = [[INITIAL, PICKED, PLACED] + ([(6,3,0,0,6), PLACED] if name == "edited" else [])]
    need(vectors in allowed, "missing, duplicated or reordered physical transfer")


def reconcile(frames, case, name, start, end, restored=None):
    last = None
    changes = []
    for row in frames:
        if not start <= row["time"] <= end:
            continue
        tick = row["gameTick"]
        need(last is None or tick == last + 1, "unobserved custody tick")
        last = tick
        vector = participant(row, case, name, restored is not None)
        if not changes or changes[-1]["stock"] != vector:
            changes.append(dict(tick=tick, time=row["time"], stock=vector,
                                actors={a["uuid"]:a["pos"] for a in row["actors"]}))
    sequence = [c["stock"] for c in changes]
    if restored is not None:
        need(sequence == [restored], "lost stock or repeated movement on restart")
        return changes
    trajectory(name, sequence)
    if len(changes) > 1:
        actor = case["actors"][B if sequence[1][3] else A]
        for event, pos in zip(changes[1:3], (SOURCE, DEST)):
            center = [int(c)+.5 for c in pos.split(",")]
            need(math.dist(event["actors"][actor], center) <= 3.5, "carrier out of reach")
    return changes


def commands(events, readers):
    for player in (A,B):
        submitted = [e["data"]["text"] for e in readers[player] if action(e,"command")]
        replies = [e["data"] for e in events if e["kind"] == "command" and e["data"]["player"] == player]
        need(submitted == [r["text"] for r in replies], "commands differ from client capture")
        feedback = [r["data"]["text"] for r in readers[player] if r["kind"] == "feedback"]
        need(all(r["feedback"] in feedback for r in replies), "missing private reply")


def registration(events, readers, case):
    for p, pos, kind, role, grant, ident in ((A,SOURCE,"chest","materials","withdraw",case["stores"][0]),
                                             (B,DEST,"barrel","output","deposit",case["stores"][1])):
        requests = [e["data"] for e in events if e["kind"] == "command" and e["data"]["player"] == p]
        register, confirm, share = requests
        selection = re.search(r"selection=([0-9a-f-]{36}) ", register["feedback"])[1]
        need(any(action(e, "look") and key(e["data"]["pos"]) == pos for e in readers[p])
             and register["text"] == STORAGE+f"register {kind} {role} Carry {role}"
             and confirm["text"] == STORAGE+"confirm "+selection
             and confirm["feedback"].startswith("Storage registered="+ident+" ")
             and "state=VERIFIED_LIVE" in confirm["feedback"]
             and share["text"] == STORAGE+f"share {ident} {grant} player {case['players'][A]}"
             and share["feedback"].startswith("Storage GRANT="+ident+" "), "missing player registration")


def inspect(root, readers, name, case, vector, start, end):
    result = {}
    for p, (pos, expected) in zip((A,B), containers(name,case["item"],vector).items(), strict=True):
        segment = [e for e in readers[p] if start <= e["time"] <= end]
        check = menus(segment, {pos:expected})[pos]
        path = root/f"clients/{p}/screenshots"/(check["frame"]+".png")
        screenshot = one(s for s in read(root/"screenshots.json")["captures"] if s["path"] == str(path.relative_to(root)))
        need(screenshot["sha256"] == digest(path) and screenshot["screen"] == "ContainerScreen", "missing menu image")
        result[p] = check
    return result


def request(job, order, case, p):
    principal, args = job["request"], job["request"]["request"]["arguments"]
    citizen, entity = case["citizens"][p], case["actors"][p]
    logistics = args["logistics"]
    need(job["id"] == order["job"] and job["submission"] == order["proposal"]
         and principal["principal"] == principal["domain"] == case["players"][p]
         and principal["request"]["capability"] == "cognitivecraft:transfer_existing"
         and args["amount"] == {"type":"INT", "value":case["requested"]}
         and args["actor"] == {"type":"ACTOR", "dimension":DIM, "citizen":citizen, "entity":entity}
         and logistics["mode"] == "TRANSFER_EXISTING" and logistics["item"] == case["item"]
         and logistics["maxTicks"] == 1200 and logistics["actorGeneration"] > 0
         and [logistics[k] for k in ("source","destination")] == [
             {"storage":s, "generation":1} for s in case["stores"]], "wrong principal, stock, generation or endpoint")
    for attempt in job["attempts"]:
        need(attempt["worker"] == {"citizen":citizen, "entity":entity, "dimension":DIM}
             and attempt["credited"] == 0, "substituted worker or early credit")


def native_log(world, identity, job, attempt, phases, refused=False):
    base = world/"data/cognitivecraft"
    path = base/"recipe-evidence/phases.jsonl"
    raw = path.read_bytes() if path.exists() else b""
    lines = raw.splitlines(keepends=True)
    need(len(lines) == len(phases)*2, "unexpected physical journal")
    if not phases:
        return {}, []
    head = read(base/"recipe-evidence-required.json")
    need(head["world"] == identity and head["bytes"] == len(raw) and head["head"] == sha(lines[-1]),
         "unacknowledged journal")
    prev = sha(identity.encode())
    markers, hashes = {}, []
    tokens, operations = set(), set()
    carrier = None
    for index, phase in enumerate(phases):
        first, second = lines[index*2:index*2+2]
        intent, result = decode(first), decode(second)
        need(first.endswith(b"\n") and second.endswith(b"\n") and intent.pop("previous") == prev
             and result.pop("previous") == sha(first), "broken effect ancestry")
        prev = sha(second)
        token = intent["token"]
        need(intent["kind"] == "prepare" and intent["phase"] == phase and intent["root"] == job["id"]
             and intent["attempt"] == attempt["id"] and intent["generation"] == attempt["generation"]
             and intent["choice"] == sha(canonical(job["request"]["request"]))
             and intent["method"] == "7c9604bfbdf0514b6409aeee229e792973213e5088122ecb721e456853703a42"
             and intent["step"] and token not in tokens and intent["operation"] not in operations,
             "unrelated effect or method change")
        tokens.add(token)
        operations.add(intent["operation"])
        need(result["kind"] == "result" and result["status"] == ("NO_EFFECT" if refused else "APPLIED") and result["token"] == token
             and result["intent"] == sha(canonical(intent)), "wrong result")
        hashes.append(sha(canonical(result)))
        before, after = intent["before"], result["after"]
        addresses = ["actor:"+DIM+"/"+attempt["worker"]["entity"], SITES[index]]
        need([p["address"] for p in before] == [p["address"] for p in after] == addresses
             and (carrier is None or before[0] == carrier), "changed participant custody")
        carrier = after[0]
        for old, new in zip(before, after, strict=True):
            changed = (old["incarnation"] == new["incarnation"] and old["revision"] < new["revision"]
                       and old["slots"] != new["slots"])
            need(old == new if refused else changed, "participant revision or slots contradict result")
            markers[new["address"]] = (new, {"effect":sha(token.encode()), "intent":result["intent"],
                                             "result":hashes[-1], "phase":"RESULT", "schema":1})
    return markers, hashes


def pending(people, markers, actor, vector):
    # Confirm the saved prefix from native markers. The source and barrel share one region page.
    source_saved = vector[0] == 6
    need(vector in (INITIAL, (6,3,2,0,0), PICKED)
         and "cognitivecraft_deposit_evidence" not in people[SITES[1]], "deposit already saved")
    if vector[1] == 3:
        need("cognitivecraft_deposit_evidence" not in people[actor], "carrier image contradicts old inventory")
    else:
        state = decode(people[actor]["cognitivecraft_deposit_evidence"])
        need(state["incarnation"] == markers[actor][0]["incarnation"]
             and 0 < state["revision"] < markers[actor][0]["revision"]
             and decode(state["marker"]) == markers[SITES[0]][1], "unlinked pickup")
    if source_saved:
        return revisions(people, {SITES[0]:markers[SITES[0]]}, False)
    need("cognitivecraft_deposit_evidence" not in people[SITES[0]], "unrelated source effect")
    return {}


def revisions(people, markers, edited):
    mismatched = []
    observed = {}
    for address,(participant, proof) in markers.items():
        state = decode(people[address]["cognitivecraft_deposit_evidence"])
        need(state["incarnation"] == participant["incarnation"] and decode(state["marker"]) == proof,
             "substituted participant or token")
        revision = participant["revision"]
        observed[address] = [revision, state["revision"]]
        if state["revision"] != revision:
            need(state["revision"] > revision, "rolled back participant")
            mismatched.append(address)
    need(mismatched == ([SITES[1]] if edited else []), "unexpected participant edit")
    return observed


def settlement(job, settled, attempt, latest, hashes, count):
    need(job["state"] == "SUCCEEDED" and not attempt["uncertain"] and not latest["uncertain"]
         and attempt["terminal"]["completion"]["id"] == "journal-awaiting-saves:"+hashes[-1],
         "missing durable effect acknowledgement")
    if not count:
        need(settled == job, "unconfirmed transfer earned credit or replayed")
        return
    identity = job["request"]["world"]
    proof = sha("|".join(("native-logistics-saves/1",identity,job["id"],attempt["id"],str(job["generation"]),
                          sha(canonical(job["request"]["request"])),",".join(hashes))).encode())
    completion = {"id":"journal-saved:"+proof, "scope":job["id"]+":"+attempt["id"],
                  "validatorVersion":"native-logistics-saves/1"}
    need(settled["revision"] == job["revision"]+1 and latest["credited"] == count
         and latest["terminal"]["completion"] == completion
         and all(job[k] == settled[k] for k in job if k not in ("attempts","events","revision"))
         and all(attempt[k] == latest[k] for k in attempt if k not in ("terminal","credited")),
         "wrong settlement, generation, usage or attempt")


def killed_trace(raw, *, first, fresh):
    """The container and tracer died together. Verify startup and every captured child without a clean exit."""
    from ek_evidence import startup_probe
    need(not fresh and "detached" not in raw and raw.endswith("\n"), "detached trace")
    pid = first["pid"]
    exits, children = {}, {}
    for index, line in enumerate(raw.splitlines()):
        record = re.fullmatch(r"\s*(\d+)\s+(\d+\.\d+)\s+(.+)", line)
        need(record, "unidentified syscall")
        process, timestamp, call = int(record[1]), float(record[2]), record[3]
        if not index:
            need(process == pid and call.startswith('execve("/opt/java/openjdk/bin/java", ')
                 and call.endswith("= 0") and timestamp < first["time"]/1000, "unidentified JVM")
        elif "execve" in call:
            need(process != pid and timestamp < first["time"]/1000, "post-boot child")
            children.setdefault(process, []).append(call)
        elif "connect(" in call:
            need("htons(11434)" not in call and "htons(11435)" not in call, "inference attempt during cut")
        elif match := re.fullmatch(r"\+\+\+ exited with (\d+) \+\+\+", call):
            need(process != pid, "unexpected JVM exit")
            exits[process] = int(match[1])
    probes = [startup_probe(p, calls, exits) for p,calls in children.items()]
    return {"pid":pid, "traceSha256":sha(raw.encode()), "children":len(probes), "startupProbes":probes,
            "exit":"SIGKILL", "firstSample":first["time"], "connectAttempts":0, "connections":[]}


def windows(root):
    supervisor = list(rows(root/"supervisor.jsonl"))
    clients = {p:list(rows(root/f"clients/{p}/events.jsonl")) for p in (A,B)}
    frames = list(rows(root/"server/custody.jsonl"))
    starts = [e["time"]*1000 for e in supervisor if e["kind"] == "ordinary-players"]
    ends = [e["time"]*1000 for e in supervisor if e["kind"] == "process-stop-witness"
            and e["data"]["component"] == "server"]
    need(not any(e["time"]*1000 >= starts[0] and (e["kind"] == "fixture-setup" or
             e["kind"] == "console-lifecycle" and e["data"]["commands"] != ["save-all flush"])
             for e in supervisor), "privileged input after handoff")
    result = []
    for begin,end in zip(starts, ends, strict=True):
        events = [e for e in supervisor if begin <= e["time"]*1000 <= end]
        people = {p:[e for e in clients[p] if begin <= e["time"] <= end] for p in clients}
        commands(events, people)
        hard = events[-1]["data"]["hard"]
        saves = [e["time"]*1000 for e in events if e["kind"] == "acknowledged-world-checkpoint"]
        active = [r for r in frames if begin <= r["time"] < end]
        if hard:
            need(not saves and not any(e["kind"] == "console-lifecycle" for e in events)
                 and 0 <= end-active[-1]["time"] < 5000, "missed physical interruption")
        cutoff = active[-1]["time"] if hard else one(saves)
        need(begin < cutoff < end, "missing custody interval")
        result.append((events, people, [f for f in active if f["time"] <= cutoff], begin, cutoff))
    return result


def connected(case, name, window):
    events, people, frames, begin, end = window
    orders = case["orders"] if name in CHALLENGES else {A:case}
    need(set(orders) == ({A,B} if name == "competing" else {A}), "missing competing actor")
    sent = {}
    for p, order in orders.items():
        text = LOGISTICS+"transfer-existing "+' '.join((order["proposal"], case["citizens"][p],
               *case["stores"], '"'+case["item"]+'"', str(case["requested"])))
        sent[p] = one(e["time"] for e in people[p] if action(e,"command") and e["data"]["text"].startswith(
                      LOGISTICS+"transfer-existing ") and e["data"]["text"] == text)
        admission = one(e["data"]["feedback"] for e in events if e["kind"] == "command" and e["data"]["text"] == text)
        if order["job"]:
            need(admission == "Logistics admitted=true job="+order["job"]+" reason=null", "wrong admission")
        else:
            need((name == "replacement" and admission == "Registered storage unavailable")
                 or (name == "competing" and p == B and admission.startswith("Logistics admitted=false job=-")),
                 "unverified refusal")
    need(sum(action(e,"command") and e["data"]["text"].startswith(LOGISTICS+"transfer-existing ")
             for data in people.values() for e in data) == len(orders), "repeated submission")
    changes = reconcile(frames,case,name,sent[A],end)
    clicks = [e for e in people[B] if action(e,"menu-click")]
    if name in POSITIVES:
        need(any(e["kind"] == "command" and e["data"] == {"player":B, "text":LOGISTICS+"status "+case["job"],
                 "feedback":"Job unavailable in your scope"} for e in events), "missing owner control")
        if name == "edited":
            c1, c2 = clicks
            need(changes[2]["time"] <= c1["time"] <= changes[3]["time"] < c2["time"] <= changes[4]["time"]
                 and c1["data"]["slot"] == 0 and c2["data"]["slot"] >= 27
                 and all(c["data"]["quick"] for c in clicks), "unattributed destination edit")
        else:
            need(not clicks, "edited positive")
    if name == "revoked":
        revoke = STORAGE+"revoke "+case["stores"][1]+" deposit player "+case["players"][A]
        at = one(e["time"] for e in people[B] if action(e,"command") and e["data"]["text"] == revoke)
        need(changes[1]["time"] <= at < end, "missed in-flight revocation")
    if name == "replacement":
        remove, replace = [e for e in people[B] if action(e,"break") or action(e,"place")]
        need(len(clicks) == 2 and clicks[0]["time"] < remove["time"] < replace["time"] < clicks[1]["time"] < sent[A]
             and action(remove, "break") and key(remove["data"]["pos"]) == DEST and action(replace,"place")
             and replace["data"]["pos"] == [15,200,8], "unwitnessed replacement")
    if name == "full":
        need(len(clicks) == 29 and clicks[-1]["time"] < sent[A] and
             [c["data"]["slot"] for c in clicks if c["data"].get("right")] == list(range(27)),
             "last slot not filled by PlayerB")
    if name == "competing":
        need(sent[A] < sent[B] < changes[-1]["time"], "no competing order")
    return orders, changes, sent[A]


def visible(events, p, job):
    response = one(e["data"]["feedback"] for e in events if e["kind"] == "command" and e["data"]["player"] == p
                   and e["data"]["text"] == LOGISTICS+"status "+job["id"])
    fields = dict(x.split("=",1) for x in response.split()[1:])
    attempt = one(job["attempts"])
    need(fields["job"] == job["id"] and fields["owner"] == job["request"]["principal"]
         and fields["state"] == job["state"] and fields["mode"] == "TRANSFER_EXISTING"
         and fields["settled"] == fields["fulfilled"] == str(attempt["credited"])
         and fields["attempt"] == attempt["id"] and fields["generation"] == str(attempt["generation"]),
         "player status disagrees with saved attempt")
    return fields["custody"]


def interrupted_image(frames, case):
    vector = participant(frames[0], case, "cut", True)
    # Region and entity pages save independently. The two boxes share a single chunk.
    need(vector in (INITIAL, (6,3,2,0,0), PICKED), "fully saved, duplicated or unrelated interrupted stock")
    return vector


def outcome(root, case, name, live, restart, identity, registry):
    orders, changes, sent = connected(case,name,live)
    before, after = [root/(name+suffix)/"world" for suffix in ("-saved","-settled")]
    cut = name == "cut"
    need(live[0][-1]["data"]["hard"] == cut and not restart[0][-1]["data"]["hard"]
         and not any(e["kind"] == "command" and not e["data"]["text"].startswith(LOGISTICS+"status ")
                     for e in restart[0]), "wrong cut or work after restart")
    vector = interrupted_image(restart[2],case) if cut else changes[-1]["stock"]
    reconcile(restart[2],case,name,restart[3],restart[4],vector)
    panels = [inspect(root,restart[1],name,case,vector,restart[3],restart[4])]
    if not cut:
        panels.append(inspect(root,live[1],name,case,vector,max(sent,changes[-1]["time"])+1,live[4]))
    images = []
    journals = []
    for w in (before, after):
        world, endpoints = metadata(w,case)
        need(world == identity and [m for m,_ in endpoints] == [m for m,_ in registry], "different world or stores")
        access(endpoints,case,name)
        images.append(saved(w,case,name,vector,registry,w==after))
        path = w/"data/cognitivecraft/recipe-evidence/phases.jsonl"
        journals.append(path.read_bytes() if path.exists() else b"")
    old, new = jobs(before,identity), jobs(after,identity)
    need(set(old) == set(new) == {o["job"] for o in orders.values() if o["job"]}
         and journals[0] == journals[1], "different jobs or repeated effect")
    witness = {}
    phases = ["WITHDRAW","DEPOSIT"] if len(changes) >= 3 else ["WITHDRAW"] if len(changes) == 2 else []
    refused = name == "full" and not phases
    if refused:
        phases = ["WITHDRAW"]
    winner = B if len(changes) > 1 and changes[1]["stock"][3] else A
    need(bool(journals[0]) == bool(phases) and (not phases or orders[winner]["job"]), "unattributed effect")
    for p, order in orders.items():
        if order["job"] is None:
            witness[p] = {"refusal":order["response"]}
            continue
        job, settled = old[order["job"]], new[order["job"]]
        request(job, order, case, p)
        attempt, latest = one(job["attempts"]), one(settled["attempts"])
        live_state = visible(live[0],p,job)
        custody = visible(restart[0],p,settled)
        markers, hashes, revisions_seen = {}, [], {}
        if p == winner:
            markers, hashes = native_log(before,identity,job,attempt,phases,refused)
            if cut:
                revisions_seen = pending(images[0],markers,"actor:"+DIM+"/"+case["actors"][p],vector)
            else:
                revisions_seen = revisions(images[0], markers, name=="edited")
        if len(hashes) == 2:
            count = case["requested"] if name in ("intact","competing") else 0
            need(live_state == "AWAITING_PARTICIPANT_SAVES" and custody == ("NONE" if count else live_state),
                 "wrong pending or confirmed custody")
            settlement(job,settled,attempt,latest,hashes,count)
        else:
            need(settled == job and job["state"] in ("FAILED","INTERRUPTED") and not latest["credited"],
                 "unsafe refusal")
            if hashes and not refused:
                need(attempt["uncertain"] and custody == "RECONCILIATION_REQUIRED", "unfenced cargo")
        witness[p] = {"job":job["id"], "attempt":attempt["id"], "generation":attempt["generation"],
                      "credit":latest["credited"], "state":job["state"], "custody":custody, "hashes":hashes,
                      "revisions":revisions_seen, "usage":attempt["usage"]}
    return {"orders":witness, "changes":changes, "restored":vector, "panels":panels,
            "unconfirmedUnits":15-sum(vector), "journal":sha(journals[0])}


def gameplay(root, names, item, report):
    family = "W05-TRIALS" if "cut" in names else "W05-PUBLIC"
    segments = windows(root)
    need(len(segments) == 1+2*len(names), "missing stopped copy")
    events, people, _, begin, end = segments[0]
    cases = {n:read(root/f"cases/{family}/{n}.json") for n in names}
    first = cases[names[0]]
    world = root/"prepared/world"
    identity, registry = metadata(world,first)
    access(registry,first,"prepared")
    registration(events,people,first)
    saved(world,first,"prepared",INITIAL,registry)
    need(not jobs(world,identity) and len(set(first["stores"]+list(first["players"].values())
         +list(first["citizens"].values())+list(first["actors"].values()))) == 8, "changed preparation")
    report.update(world=identity, stores=first["stores"], item=item,
                  before=inspect(root,people,"prepared",first,INITIAL,begin,end), cases={})
    for index, (name,case) in enumerate(cases.items()):
        need(case["item"] == item and case["name"] == name and case["requested"] == (8 if name=="competing" else 4)
             and all(case[k] == first[k] for k in ("players","actors","citizens","stores")), "twin changed")
        live, restart = segments[index*2+1:index*2+3]
        report["cases"][name] = outcome(root,case,name,live,restart,identity,registry)
    result = one(r for r in read(root/"results.json")["results"] if r["status"] != "NOT_EXECUTED")
    need(result["id"] == family and result["status"] == "PASS", "runner failure")


def verify(folder, profile, report, audit=False):
    lock = read(folder.parent/"freeze.json")
    need(lock["predecessor"] == PREDECESSOR and lock["predecessorTree"] == TREE
         and lock["ek04Archive"] == "ae10a62fc02c32b5d45e8ef64b1f8a0c9e00aa85ac0169f4c5a6799861d25500"
         and folder.name in ("candidate","ek04"), "missing EK04 release")
    names, item = POSITIVES, PUBLIC
    if profile == "carry-trials":
        need(folder.name == "candidate", "wrong trial lane")
        choice = report["selection"] = selected(folder, audit)
        names, item = CHALLENGES+POSITIVES, choice["selected"]["item"]
    else:
        need(profile == "carry", "unknown profile")
    root = folder/profile
    gameplay(root,names,item,report)
    report["traffic"] = runtime(root,lock,folder.name,1+len(names)*2,
                                crash=(1+names.index("cut")*2, killed_trace) if "cut" in names else None)


if __name__ == "__main__":
    operation, path = sys.argv[1:]
    lane = Path(path).resolve(strict=True)
    if operation == "draw":
        draw(lane)
    elif operation == "audit":
        for mode in (("carry",) if lane.name == "ek04" else ("carry","carry-trials")):
            evidence = {}
            verify(lane, mode, evidence, True)
            need(canonical(read(lane/(mode+"-review.json"))) == canonical({"passed":True, "evidence":evidence}),
                 "archive replay differs")
    else:
        evidence, passed = {}, False
        try:
            verify(lane,operation,evidence)
            passed = True
        finally:
            retain(lane/(operation+"-review.json"), {"passed":passed, "evidence":evidence})
