"""Read-only W01 oracle. Only Python standard-library dependencies and recorded evidence."""
import hashlib
import io
import json
import math
import re
import struct
import uuid
import zlib

A, B = "PlayerA", "PlayerB"
LOG, BOARD, STICK, TABLE = ("minecraft:" + i for i in ("oak_log", "oak_planks", "stick", "crafting_table"))
# EK00 player contracts for the inventory grid. Material, input units, output units, leaf, ingress.
RECIPES = {
    BOARD: (LOG, 1, 4, "cognitivecraft:produce_oak_planks", "make-planks"),
    STICK: (BOARD, 2, 4, "cognitivecraft:produce_sticks", "make-sticks"),
    TABLE: (BOARD, 4, 1, "cognitivecraft:produce_crafting_tables", "make-tables"),
}
SOURCES = [[2, 201, 12], [12, 201, 12]]
DESTINATIONS = [[4, 201, 12], [9, 201, 10], [9, 201, 12], [14, 201, 12], [14, 201, 9], [16, 201, 12]]
LEAF = [[2, 201, 7], [4, 201, 7], [4, 201, 9], [2, 201, 9]]
CASES = "cases/W01-BLIND"
DIGEST = r"[0-9a-f]{64}"


class Violation(ValueError):
    """Only fixed, public diagnostics can enter the report."""


def need(ok, reason):
    if not ok:
        raise Violation(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode()


def decode(raw):
    def unique(pairs):
        need(len(dict(pairs)) == len(pairs), "duplicate JSON key")
        return dict(pairs)
    return json.loads(raw, object_pairs_hook=unique)


def read(path):
    need(not path.is_symlink(), "symlink in evidence")
    return decode(path.read_bytes())


def rows(path):
    with path.open("rb") as stream:
        for line in stream:
            need(line.endswith(b"\n"), "incomplete capture")
            yield decode(line)


def key(pos):
    return ",".join(map(str, pos))


def one(items):
    found, = items
    return found


def native_chunk(file, x, z):
    """Decode the standard zlib Anvil chunk without loading game or mod code."""
    with file.open("rb") as stream:
        stream.seek(4 * (32 * (z % 32) + x % 32))
        addr = int.from_bytes(stream.read(4), "big")
        need(addr >> 8 >= 2, "missing native chunk")
        stream.seek((addr >> 8) * 4096)
        size = int.from_bytes(stream.read(4), "big")
        need(1 < size <= (addr & 255) * 4096 - 4 and stream.read(1) == b"\2", "unexpected chunk codec")
        decoder = zlib.decompressobj()
        data = io.BytesIO(decoder.decompress(stream.read(size - 1), 16 << 20))
        need(decoder.eof and not decoder.unused_data, "damaged native chunk")

    def scalar(fmt):
        return struct.unpack(">" + fmt, data.read(struct.calcsize(">" + fmt)))[0]

    def string():
        return data.read(scalar("H")).decode("utf-8", errors="surrogatepass")

    def payload(tag):
        if tag in range(1, 7):
            return scalar("bhiqfd"[tag-1])
        if tag == 8:
            return string()
        if tag == 10:
            fields = {}
            while child := scalar("B"):
                name = string()
                need(name not in fields, "duplicate native key")
                fields[name] = payload(child)
            return fields
        child = scalar("B") if tag == 9 else {7: 1, 11: 3, 12: 4}[tag]
        count = scalar("i")
        need(0 <= count <= 1 << 20, "invalid native collection")
        return [payload(child) for _ in range(count)]

    need(scalar("B") == 10 and string() == "", "missing unnamed chunk root")
    result = payload(10)
    need(not data.read(1), "trailing native data")
    return result


def saved_slots(world, sites):
    """Read every chunk containing a measured chest exactly once, including empty destinations."""
    sites = set(sites)
    chunks = set()
    for site in sites:
        x, _, z = map(int, site.split(","))
        chunks.add((x//16, z//16))
    boxes = {}
    folder = world / "dimensions/minecraft/overworld/region"
    for x, z in sorted(chunks):
        chunk = native_chunk(folder / f"r.{x//32}.{z//32}.mca", x, z)
        need((chunk["xPos"], chunk["zPos"]) == (x, z), "displaced native chest chunk")
        for box in chunk["block_entities"]:
            if box["id"] != "minecraft:chest":
                continue
            need((box["x"]//16, box["z"]//16) == (x, z), "misplaced native chest")
            k = key([box[c] for c in "xyz"])
            need(k not in boxes and "LootTable" not in box, "unexpected native chest")
            boxes[k] = []
            for item in box.get("Items", []):
                need(not item.get("components"), "saved stack has unexpected components")
                boxes[k].append({"slot": item["Slot"], "item": item["id"],
                                 "count": item.get("count", 1), "patch": "{}"})
    need(sites <= boxes.keys(), "stopped world stock disagreement: missing chest")
    return boxes


def saved(world, expected, people):
    boxes = saved_slots(world, expected)
    need(all(boxes[k] == slots for k, slots in expected.items()), "stopped world stock disagreement")
    located = {}
    folder = world / "dimensions/minecraft/overworld/entities"
    for x in range(-1, 2):
        for z in range(-1, 2):
            file = folder / f"r.{x//32}.{z//32}.mca"
            if not file.exists():
                continue
            with file.open("rb") as stream:
                stream.seek(4 * (32 * (z % 32) + x % 32))
                if not int.from_bytes(stream.read(4), "big"):
                    continue
            for entity in native_chunk(file, x, z).get("Entities", []):
                if entity["id"] != "minecraft:villager":
                    continue
                uid = str(uuid.UUID(bytes=struct.pack(">4i", *entity["UUID"])))
                need(uid not in located and entity["Health"] > 0, "duplicate or dead saved actor")
                need(not any(i.get("id") in {LOG, *RECIPES} for i in entity["Inventory"]),
                     "unsettled saved actor stock")
                located[uid] = entity["Pos"]
    need(set(located) == set(people.values()), "missing saved citizen")
    return {"chests": sha(canonical(boxes)), "actors": located}


def records(world, name):
    header, separator, body = (world / f"data/cognitivecraft/{name}/v1/state.jsonl").read_bytes().partition(b"\n")
    meta = decode(header)
    values = [decode(line) for line in body.splitlines()]
    need(separator and (not body or body.endswith(b"\n")) and type(meta["records"]) is int
         and len(values) == meta["records"] and sha(body) == meta["sha256"], "invalid saved participant log")
    # EK00's job journal uses schema 2 for resource work. The independent
    # knowledge-access log and older jobs have different envelopes.
    schema = meta["schema"]
    need(type(schema) is int and schema in {"jobs": (1, 2), "knowledge-access": (1,)}[name],
         "unexpected participant schema")
    if name == "jobs":
        need(all(r.get("kind") == "job" and type(r.get("schema")) is int and 1 <= r["schema"] <= schema
                 and (r["schema"] == 2 or not any("resourceReceipts" in a for a in r.get("attempts", ())))
                 for r in values) and max((r["schema"] for r in values), default=1) == schema,
             "job and journal schema mismatch")
    return values


def catalog(world):
    folder = world / "data/cognitivecraft/skills/v1"
    manifest = read(folder / "manifest.json")
    checksum = manifest.pop("checksum")
    need(manifest["schema"] == 1 and sha(canonical(manifest)) == checksum, "admission checksum")
    result = {}
    for entry in manifest["entries"]:
        ref = entry["ref"]
        ident = ref["sha256"]
        need(re.fullmatch(DIGEST, ident) and ref["version"] == 1 and ref["capability"] not in result,
             "ambiguous method")
        path = folder / "bodies" / (ident + ".json")
        body = read(path)
        identity = {"contract": 1, "outcome": body["spec"], "ir": body["ir"]}
        need(body["schema"] == 1 and sha(canonical(identity)) == ident and body["descriptor"]["ref"] == ref
             and sha(path.read_bytes()) == entry["bodySha256"] and path.stat().st_size == entry["bodyBytes"]
             and entry["pinned"] == body["descriptor"]["dependencies"]
             and entry["admission"] == "ADMITTED" and not entry["quarantines"], "changed or unusable method")
        origin = one(entry["origins"])
        proofs = origin["evidence"]
        need(proofs["static"]["id"] == ident and proofs["trial"] == entry["evidence"]
             and len({proofs[k]["id"] for k in ("static", "fixture", "trial")}) == 3,
             "compile, fixture and admission evidence not separate")
        result[ref["capability"]] = (entry, body["ir"])
    need({p.name for p in (folder / "bodies").iterdir()} ==
         {e["ref"]["sha256"] + ".json" for e, _ in result.values()}, "untracked stored program")
    return result


def stack(item, quantity, slot=0):
    return [{"slot": slot, "item": item, "count": quantity, "patch": "{}"}] if quantity else []


def eligible_stock():
    stocks = {key(pos): stack(LOG, 1) for pos in SOURCES}
    stocks.update({key(pos): [] for pos in DESTINATIONS})
    stocks.update(dict(zip(map(key, LEAF), [[], stack(BOARD, 2), stack(STICK, 4), stack(TABLE, 1)], strict=True)))
    return stocks


def resolve(case):
    products = {"minecraft:" + case[k][0]: case[k][1] for k in ("left", "right")}
    last = one(set(products) - {BOARD})
    need(last in (TABLE, STICK) and len({key(pos) for pos in (case["source"], *products.values())}) == 3,
         "unqualified assignment")
    return last, [case["source"], products[BOARD], products[last]]


def after(stock, case):
    last, (source, middle, target) = resolve(case)
    return {**stock, key(source): [], key(middle): stack(BOARD, 4 - RECIPES[last][1]),
            key(target): stack(last, RECIPES[last][2])}


def feasible(snapshot):
    """Check live yields and a connected walkable corridor independently of route receipts."""
    recipes = snapshot["installedRecipes"]
    need("file/ek-compatibility" not in recipes["selected"], "challenge pack installed before selection")
    for item, (_, _, made, _, _) in RECIPES.items():
        result = recipes[item]["result"]
        need(result["id"] == item and result.get("count", 1) == made and not result.get("components"),
             "unqualified installed product")
    blocks = snapshot["blocks"]
    clear = {(x, z) for x in range(18) for z in range(5, 14)
             if "minecraft:air" in blocks[key([x, 201, z])]}
    start = (5, 11)
    need(start in clear, "no open corridor")
    reached, frontier = {start}, [start]
    while frontier:
        x, z = frontier.pop()
        for p in ((x-1, z), (x+1, z), (x, z-1), (x, z+1)):
            if p in clear and p not in reached:
                reached.add(p)
                frontier.append(p)
    for pos in SOURCES + DESTINATIONS:
        state = blocks[key(pos)]
        need("minecraft:chest" in state and "type=single" in state
             and any(math.dist((pos[0], pos[2]), cell) == 1 for cell in reached),
             "unreachable or shared fixture store")
    return sha(canonical(recipes))


def phases(stores, products, qty, batches=1):
    """The only acceptable material transitions, derived from whole batches."""
    state = {key(p): [] for p in stores}
    state[key(stores[0])] = stack(RECIPES[products[0]][0], qty)
    states = [(state.copy(), [])]
    for index, product in enumerate(products):
        ingredient, used, made, _, _ = RECIPES[product]
        source, dest = map(key, stores[index:index+2])
        for batch in range(batches):
            stock = one(state[source])
            need(stock["item"] == ingredient and stock["count"] >= used, "missing physical dependency")
            state[source] = stack(ingredient, stock["count"] - used)
            states.extend([(state.copy(), stack(ingredient, used)), (state.copy(), stack(product, made))])
            state[dest] = stack(product, made * (batch + 1))
            states.append((state.copy(), []))
    return states


def reconcile(samples, people, worker, stores, states):
    """No game API. Read each physical slot at every observed game tick."""
    need(bool(samples), "empty custody window")
    first = samples[0]
    changes = []
    tracked = {LOG, *RECIPES}
    for n, row in enumerate(samples):
        need(row["gameTick"] == first["gameTick"] + n, "gap in custody window")
        actors = {a["uuid"]: a for a in row["actors"]}
        need(len(row["actors"]) == 2 and set(actors) == set(people["entities"].values())
             and all(a["alive"] for a in actors.values()), "unobserved carrier")
        need(set(row["players"]) == set(people["players"].values())
             and all(p["survival"] for p in row["players"].values()), "unobserved survival player")
        outsiders = [*row["players"].values(), *(a for uid, a in actors.items() if uid != worker)]
        need(not any(slot["item"] in tracked for p in outsiders for slot in p["slots"])
             and not any(drop["item"] in tracked for drop in row["drops"]), "foreign stock or drop")
        all_boxes = row["containerSlots"]
        boxes = {key(pos): all_boxes[key(pos)] for pos in stores}
        need(all_boxes == {**first["containerSlots"], **boxes}, "unrelated store changed")
        actor = actors[worker]
        carried = [s for s in actor["slots"] if s["item"] in tracked]
        # Other, unrelated items can occupy lower slots. Preserve the actual
        # carrier slot and reject slot changes between physical transitions.
        need(all(0 <= item["slot"] < 8 for item in carried), "invalid carried slot")
        state = boxes, [dict(item, slot=0) for item in carried]
        if changes and state == states[len(changes)-1]:
            need(carried == changes[-1]["carrier"], "carrier slot substitution")
            continue
        step = len(changes)
        need(step < len(states) and state == states[step], "incorrect or missing native transfer")
        if step and step % 3 != 2:
            pos = stores[step // 3] if len(stores) > 2 else stores[int(step % 3 == 0)]
            need(math.dist(actor["pos"], [v + .5 for v in pos]) <= 2.5, "transfer outside reach")
        changes.append({"tick": row["gameTick"], "time": row["time"], "pos": actor["pos"],
                        "carrier": carried, "stores": boxes})
    need(len(changes) == len(states), "incomplete observations")
    return changes


def command(case, citizen):
    parts = ["/aivillage", "kernel", "procedure", citizen]
    for name in ("left", "right"):
        product, pos = case[name]
        parts += [product, *pos]
    return " ".join(map(str, [*parts, "from", *case["source"]]))


def action(event, kind):
    return event["kind"] == "action" and event["data"]["action"] == kind


def menus(events, expected):
    """Match actual open/close actions to the corresponding chest packet and rendered frame."""
    found = {}
    opened = None
    for event in events:
        if action(event, "open"):
            opened = key(event["data"]["pos"])
            frame = packet = None
        elif opened in expected:
            if event["kind"] == "menu-content" and event["data"]["menu"] > 0:
                slots = event["data"]["slots"]
                need(len(slots) == 63, "unexpected menu size")
                received = [s for i, item in enumerate(slots[:27]) if item["count"]
                            for s in stack(item["item"], item["count"], i)]
                need(received == expected[opened], "client and native slots disagree")
                packet = event["time"]
            elif event["kind"] == "screenshot" and packet:
                frame = event["data"]["name"]
            elif action(event, "close-menu"):
                need(frame and packet, "missing synchronized packet or frame")
                found[opened] = {"packet": packet, "frame": frame}
                opened = None
    need(set(found) == set(expected), "missing player inspection")
    return found


def graph(transmission, entry, ir, leaves, product):
    """Reconstruct wire aliases from the admission set and EK00 material balances."""
    order = [BOARD, product]
    offers = sorted(order, key=lambda item: leaves[item]["sha256"])
    roles = dict(zip(sorted(order, reverse=True), ("destination", "other"), strict=True))
    methods = []
    for n, item in enumerate(offers):
        ingredient, used, made, _, _ = RECIPES[item]
        method = {"choice": f"m{n}", "consumes": ingredient, "requires": used, "produces": item, "yield": made}
        methods.append(sha(canonical(method)))
    goals = [{"store": role, "product": item, "units": RECIPES[item][2]} for item, role in roles.items()]
    need(transmission["status"] == 200 and transmission["methods"] == methods
         and transmission["goals"] == sha(canonical(goals)), "wrong or unauthorized provider choices")
    need(len(transmission["calls"]) == 2 and len(ir["body"]) == 3
         and ir["body"][-1] == {"op": "result", "value": {"param": "amount"}}, "partial or extended graph")
    for pin_set in (entry["pinned"], ir["dependencies"]):
        need(len(pin_set) == 2 and all(leaves[item] in pin_set for item in order), "dependency substitution")
    source = "source"
    for n, item in enumerate(order):
        call = transmission["calls"][n]
        need(call == {"choice": "m" + str(offers.index(item)), "from": source, "to": roles[item]},
             "wrong live order or binding")
        node = ir["body"][n]
        args = {"actor": {"param": "actor"}, "amount": {"int": RECIPES[item][2]},
                "source": {"param": source}, "destination": {"param": roles[item]}}
        need(node["op"] == "call" and node["kind"] == "skill" and node["ref"] == leaves[item]
             and node["args"] == args, "stored call differs from response")
        source = roles[item]
    return [leaves[i]["sha256"] for i in order]


# Accepted EK00 inventory-grid production limits. A resolved execution
# reserves a narrower share of the original root with the same deadline.
RESEARCH_MAXIMA = {"ATTEMPTED_EFFECTS": 300, "CALLS": 512, "CANDIDATES": 2, "COMMITTED_EFFECTS": 300,
                   "ELAPSED_TICKS": 2400, "INPUT_BYTES": 40000, "INSTRUCTIONS": 10000, "OBSERVATIONS": 10000,
                   "OUTPUT_BYTES": 20000, "REPAIRS": 1, "TRAVEL_BLOCKS": 256, "TRIALS": 1}
EXECUTION_MAXIMA = {"ATTEMPTED_EFFECTS": 64, "CALLS": 256, "COMMITTED_EFFECTS": 64,
                    "ELAPSED_TICKS": 1800, "INSTRUCTIONS": 4096, "OBSERVATIONS": 4096, "TRAVEL_BLOCKS": 128}


def check_allowance(job, attempt, acquired):
    usage, cap, reserved = job["usage"], job["allowance"], attempt["allowance"]
    need(cap["maxima"] == RESEARCH_MAXIMA and reserved["deadline"] == cap["deadline"]
         and reserved["maxima"] == (RESEARCH_MAXIMA if acquired else EXECUTION_MAXIMA)
         and usage == attempt["usage"] and usage.get("TRIALS", 0) == int(acquired)
         and all(type(v) is int and k in reserved["maxima"] and 0 <= v <= reserved["maxima"][k] <= cap["maxima"][k]
                 for k, v in usage.items()), "renewed budget or wrong trial")


def job_proof(world, record, person, identities, entry, pins, quantity, acquired):
    """Bind an original player submission to exactly one saved attempt and settlement."""
    run, view = record["run"], record["view"]
    job = one(j for j in records(world, "jobs") if j["submission"] == run)
    attempt = one(job["attempts"])
    execution = one(attempt["executions"])
    ref = entry["ref"]
    actor, principal = identities["entities"][person], identities["players"][person]
    need(job["schema"] == 2 and job["state"] == "SUCCEEDED" and not job["children"] and not job["dependencies"]
         and job["request"]["principal"] == principal and job["request"] == attempt["request"]
         and attempt["worker"]["entity"] == actor and attempt["worker"]["citizen"] == identities["citizens"][person]
         and job["generation"] == attempt["generation"] and run == attempt["id"]
         and attempt["credited"] == quantity and not attempt["uncertain"]
         and execution["artifact"] == ref and len(execution["pinned"]) == len(pins)
         and all(pin in execution["pinned"] for pin in pins), "missing or repeated root credit")
    usage, cap = job["usage"], job["allowance"]
    check_allowance(job, attempt, acquired)
    need(view["routing"]["status"] == ("MISSING_IMPLEMENTATION" if acquired else "RESOLVED")
         and view["marker"]["outcome"] == ("ADMITTED" if acquired else "SUCCEEDED")
         and view["marker"]["artifactSha256"] == ref["sha256"]
         and (view["marker"]["modelCalls"] > 0 if acquired else view["marker"]["modelCalls"] == 0),
         "reported route disagrees with retained result")
    if acquired:
        grant = one(r["value"] for r in records(world, "knowledge-access") if r["kind"] == "grant"
                    and r["value"]["method"]["sha256"] == ref["sha256"])
        need(grant["origin"] == "ACQUISITION" and grant["job"] == job["id"]
             and grant["attempt"] == run and grant["learner"]["actor"]["entityId"] == actor
             and grant["learner"]["owner"]["principal"]["id"] == principal
             and grant["run"] == execution["run"] == entry["evidence"]["id"]
             and entry["origins"][0]["owner"]["principal"] == principal
             and 1 <= usage["CANDIDATES"] <= 2 and usage["OUTPUT_BYTES"] > 0, "no original trial or grant")
    return {"job": job["id"], "generation": job["generation"], "submission": run, "run": execution["run"],
            "credited": quantity, "usage": usage, "allowance": cap, "reserved": attempt["allowance"]}, attempt


def gateway(text, proof, attempt, changes, pins, product):
    pattern = (r"PROCEDURE_EFFECT run=" + re.escape(proof["run"])
               + r" method=([a-f0-9]{64}) receipt=([a-f0-9-]{36}) stage=([A-Z]+) tick=(\d+)")
    events = re.findall(pattern, text)
    receipts = attempt["resourceReceipts"]
    need(len(events) == len(receipts) == len(changes[1:]) == 6
         and len({r["id"] for r in receipts}) == len({r["operation"] for r in receipts}) == 6
         and len({r["batch"] for r in receipts}) == 2, "missing or duplicate physical writer")
    offsets = set()
    for i, ((method, receipt, stage, tick), saved_row, change) in enumerate(
            zip(events, receipts, changes[1:], strict=True)):
        output = [BOARD, product][i//3]
        source, consumed, made, _, _ = RECIPES[output]
        expected = ("WITHDRAW", "CRAFT", "DEPOSIT")[i % 3]
        transformation = saved_row["transformation"]
        recipe = transformation["recipe"]
        need(saved_row["run"] == proof["run"] and receipt == saved_row["id"] and method == pins[i//3]
             and saved_row["stage"] == stage == expected and saved_row["batch"] == receipts[(i//3)*3]["batch"]
             and saved_row["actor"] == attempt["worker"] and saved_row["principal"] == attempt["request"]["principal"]
             and saved_row["quantity"] == (consumed if i % 3 == 0 else made)
             and saved_row["item"] == (source if i % 3 == 0 else output)
             and recipe["key"] == output and (recipe["inputs"], recipe["outputs"]) == (consumed, made)
             and not transformation["remainders"] and not transformation.get("facility"),
             "writer, pin, participant or material mismatch")
        offsets.add(change["tick"] - int(tick))
    # Both callbacks run at END_SERVER_TICK. Their registration order is constant.
    need(offsets in ({0}, {1}), "writer and native ticks disagree")
    first = receipts[2]["transformation"]
    second = receipts[3]["transformation"]
    need(first["destinationIdentity"] == second["sourceIdentity"] and first["after"] == second["before"],
         "custody break at the relay")
    return events


def donor(samples, events, player):
    """Verify four successive survival harvests and menu deposits, including drop identity."""
    logs = [[x, 201, 5] for x in (8, 10, 12, 14)]
    targets = [LEAF[0], LEAF[0], *SOURCES]
    need([e["data"]["pos"] for e in events if action(e, "break")] == logs
         and [e["data"]["pos"] for e in events if action(e, "open")] == targets
         and sum(action(e, "menu-click") and e["data"].get("quick", False) for e in events) == 4,
         "missing survival break or menu deposit")
    drops, previous, index = [], None, 0
    for n, row in enumerate(samples):
        need(row["gameTick"] == samples[0]["gameTick"] + n and row["players"][player]["survival"],
             "donor observation gap")
        loose = [d for d in row["drops"] if d["item"] == LOG]
        held = [s for s in row["players"][player]["slots"] if s["item"] == LOG]
        boxes = row["containerSlots"]
        state = (tuple(d["uuid"] for d in loose), held, [boxes[key(p)] for p in targets])
        if previous == state:
            continue
        previous = state
        banked, phase = divmod(index, 3)
        need(index <= 12 and len(loose) == int(phase == 1)
             and sum(s["count"] for s in held) == int(phase == 2)
             and all(boxes[key(p)] == stack(LOG, targets[:banked].count(p)) for p in targets),
             "unwitnessed input, pickup or donation")
        if phase == 1:
            drop = one(loose)
            need(drop["patch"] == "{}" and drop["count"] == 1
                 and math.dist(drop["pos"], [i + .5 for i in logs[banked]]) < 1
                 and any(e["kind"] == "item-state" and e["data"]["uuid"] == drop["uuid"]
                         and e["data"]["networkId"] == drop["networkId"] and e["data"]["item"] == LOG
                         and e["data"]["count"] == 1 for e in events), "missing donor drop packet")
            drops.append(drop["uuid"])
        index += 1
    need(index == 13 and len(set(drops)) == 4, "incomplete natural supply")
    return drops


def traffic(directory, lane, count):
    report = read(directory / (lane + "-traffic.json"))
    raw = (directory / (lane + "-connections.log")).read_bytes()
    text = raw.decode()
    pid = report["pid"]
    need(sha(raw) == report["traceSha256"] and 'execve("/opt/java/openjdk/bin/java"' in text
         and re.search(rf"(?m)^\s*{pid}\s+\d+\.\d+\s+\+\+\+ exited with 0 \+\+\+", text)
         and "detached" not in text and "htons(11435)" not in text, "unmatched or bypassed network capture")
    calls = sum("connect(" in line and "htons(11434)" in line for line in text.splitlines())
    need(calls == report["connectAttempts"] and bool(calls) == bool(count)
         and report["requests"] == count and bool(report["lookups"]) == bool(count)
         and len(report["accepted"]) >= int(bool(count)), "unexpected inference traffic")
    for line in text.splitlines():
        if "execve" in line:
            stamp = float(line.split()[1])
            need(stamp * 1000 < report["firstSample"], "child process during play")
    return {"connections": calls, "requests": count, "trace": sha(raw)}


class Capture:
    def __init__(self, root, *, admission=None):
        admission = root if admission is None else admission
        self.root = root
        self.directory = admission / CASES
        self.identity = read(admission / "review-input.json")
        self.log = list(rows(root / "supervisor.jsonl"))
        self.clients = {p: list(rows(root / f"clients/{p}/events.jsonl")) for p in (A, B)}
        self.wire = list(rows(self.directory / "calls.jsonl"))
        self.eligible = admission / "stopped/eligible"
        self.catalog = catalog(self.eligible)
        self.leaves = {item: self.catalog[r[3]][0]["ref"] for item, r in RECIPES.items()}
        self.spans = []
        for stamp in self.events("ordinary-players"):
            start = int(1000 * stamp["time"])
            end = int(1000 * next(e["time"] for e in self.events("process-stop-witness")
                                  if e["time"] > stamp["time"]))
            trees = stamp["data"]["trees"]
            need(stamp["data"]["players"] == self.identity["players"] and all(
                {"procedure", "make-sticks", "make-tables", "make-planks"} <= set(trees[p])
                and not {"inference", "enroll"} & set(trees[p]) for p in (A, B)), "privileged player tree")
            need(not any(e["kind"] in ("fixture-setup", "console-lifecycle") and
                         start < e["time"] * 1000 < end for e in self.log), "console action during play")
            self.spans.append((start, end))
        self.native = [[] for _ in self.spans]
        self.snapshots = [None] * len(self.spans)
        for r in rows(root / "server/custody.jsonl"):
            for i, (start, end) in enumerate(self.spans):
                if start <= r["time"] < end and len(r["players"]) == 2:
                    r.pop("crops", None)
                    self.native[i].append(r)
        # Dashboard records are much larger than the lossless slot stream.
        # Decode only the final in-play registry observation from each boot.
        with (root / "server/observations.jsonl").open("rb") as stream:
            for raw in stream:
                stamp = int(re.search(rb'"time":(\d+)', raw[:120])[1])
                for i, samples in enumerate(self.native):
                    if samples and samples[0]["time"] <= stamp <= samples[-1]["time"]:
                        self.snapshots[i] = raw
        self.snapshots = [decode(data) if data else None for data in self.snapshots]

    def events(self, kind):
        return [e for e in self.log if e["kind"] == kind]

    def client(self, index, p=A):
        start, end = self.spans[index]
        return [e for e in self.clients[p] if start <= e["time"] < end]

    def record(self, label):
        return read(self.directory / (label + ".json"))

    def check_runtime(self, lock, boots):
        components = {"server", A, B}
        installed = self.events("installed")
        starts = [e["data"] for e in self.events("container-runtime")]
        stops = [e["data"] for e in self.events("process-stop-witness")]
        need(len(installed) == len(self.spans) == boots and len(stops) == boots * 3
             and all(s["state"]["Running"] is False and not s["hard"] for s in stops),
             "incomplete server or client lifecycle")
        for component in components:
            store = "server" if component == "server" else "clients/" + component
            instrument = "observer.jar" if component == "server" else "client.jar"
            seen = [e for e in stops if e["component"] == component]
            need(len(seen) == boots and len({e["process"]["start"] for e in seen}) == boots,
                 "missing fresh client or server process")
            for started, stopped in zip(installed, seen, strict=True):
                identity = started["data"][store]
                mods = {m["name"]: m["sha256"] for m in identity["mods"]}
                need(identity["start"] == stopped["process"]["start"]
                     and identity["mods"] == stopped["process"]["mods"]
                     and mods["ai-villages-0.1.0.jar"] == lock["runs"]["candidate"]["sha256"]
                     and mods[instrument] == lock["instruments"][instrument], "installed binary mismatch")
        need(len({c["id"] for c in starts}) >= 4 and all(
             c["imageId"] in lock["images"].values() for c in starts), "unfrozen container")
        need(all(len({s["container"] for s in stops[i:i+3]}) == 3
                 for i in range(0, len(stops), 3)), "shared server or client container")
        for player in (A, B):
            ids = [e["data"]["uuid"] for e in self.clients[player] if e["kind"] == "play"]
            need(ids == [self.identity["players"][player]] * boots, "client identity mismatch")

    def prerequisites(self, lock):
        self.check_runtime(lock, 1)
        people = self.identity
        need(people["sources"] == SOURCES and people["destinations"] == DESTINATIONS,
             "unapproved fixture population")
        need(self.record("initial") == {"count": 0, "bytes": 0, "bodies": {}}, "preloaded knowledge")
        before = self.record("before")
        need(before["count"] == len(self.catalog) == 3 and set(before["bodies"]) ==
             {v["sha256"] for v in self.leaves.values()}, "wrong pre-draw admission set")
        need(all(not entry["pinned"] and not ir["dependencies"] for entry, ir in self.catalog.values()),
             "prerequisite program already composite")
        need(not any(action(e, "command") and "kernel procedure " in e["data"]["text"]
                     for events in self.clients.values() for e in events), "procedure requested before selection")
        ready = one(self.events("provider-ready"))["data"]
        need(re.fullmatch(DIGEST, people["asset"]) and all(
             people["asset"] in {r["digest"] for r in ready[which]["models"]} for which in ("loaded", "tags")),
             "unverified service asset")
        commands = [e["data"] for e in self.events("command")]
        need(any("inference=false" in c["feedback"] for c in commands)
             and any(c["text"] == "/aivillage kernel inference true" for c in commands),
             "missing startup profile observations")
        snapshot = self.snapshots[0]
        recipes = feasible(snapshot)
        stock = eligible_stock()
        need(all(snapshot["containerSlots"][k] == v for k, v in stock.items()), "pre-draw stock discrepancy")
        save = saved(self.eligible, stock, people["entities"])
        commands = []
        for i, (item, person, count, batches) in enumerate(((BOARD, A, 2, 2), (STICK, B, 8, 1), (TABLE, B, 6, 1))):
            _, _, made, capability, name = RECIPES[item]
            stores = [LEAF[min(i, 1)], LEAF[i+1]]
            text = " ".join(map(str, ["/aivillage", "kernel", name, people["citizens"][person],
                                      made*batches, *stores[0], *stores[1]]))
            start = one(e["time"] for e in self.client(0, person) if action(e, "command") and e["data"]["text"] == text)
            entry = self.catalog[capability][0]
            proof, _ = job_proof(self.eligible, self.record(name), person, people, entry,
                                 [entry["ref"]], made*batches, True)
            commands.append((start, person, stores, phases(stores, [item], count, batches), proof))
        need([c[0] for c in commands] == sorted(c[0] for c in commands), "leaf order changed")
        initial = [r for r in self.native[0] if r["time"] < commands[0][0]]
        drops = donor(initial, [e for e in self.client(0, B) if e["time"] < commands[0][0]], people["players"][B])
        leaves = []
        for n, (start, person, stores, states, proof) in enumerate(commands):
            end = commands[n+1][0] if n+1 < len(commands) else self.spans[0][1]
            samples = [r for r in self.native[0] if start <= r["time"] < end]
            changes = reconcile(samples, people, people["entities"][person], stores, states)
            need(1 <= sum(start <= w["time"] / 1e6 < end for w in self.wire) <= 2,
                 "missing live leaf research")
            leaves.append({**proof, "changes": changes})
        need(all("calls" not in w for w in self.wire), "parent response before draw")
        return {"recipes": recipes, "admissions": self.leaves, "save": save, "drops": drops,
                "leaves": leaves, "traffic": traffic(self.directory, "leaves", len(self.wire))}

    def unchanged(self, index, stock, world, catalog_before, since=0):
        samples = [s for s in self.native[index] if s["time"] >= since]
        need(samples, "missing refusal window")
        changes = reconcile(samples, self.identity, self.identity["entities"][A],
                            SOURCES + DESTINATIONS + LEAF, [(stock, [])])
        need(catalog(world) == catalog_before, "refusal altered knowledge")
        return {"samples": len(samples), "start": changes[0]["tick"], "end": samples[-1]["gameTick"],
                "saved": saved(world, stock, self.identity["entities"])}

    def check(self, lock, frozen, case, report):
        self.check_runtime(lock, 5)
        product, _ = resolve(case)
        again = case["reuse"]
        child = [self.leaves[BOARD], self.leaves[product]]
        requested = "cognitivecraft:procedure/" + "/".join(sorted(
            (k.split(":")[1] for k in (BOARD, product)), reverse=True))
        people = self.identity
        text, replay = [command(c, people["citizens"][A]) for c in (case, again)]
        stopped = self.root / "stopped"
        saved_world = self.root / "server/game/world"
        root, altered = stopped / "blind", stopped / "changed"
        eligible = eligible_stock()
        actual = after(eligible, case)
        final = after(actual, again)
        for i, stock in ((1, eligible), (2, eligible), (3, actual), (4, actual)):
            need(all(self.native[i][0]["containerSlots"][k] == v for k, v in stock.items()),
                 "a restored twin started with different inputs")
        meta = self.record("request")
        need(meta["request"] == text and all(v["sha256"] in meta["catalog"] for v in self.leaves.values()),
             "unavailable leaf or different request")
        for i in (0, 1, 2, 4):
            need(feasible(self.snapshots[i]) == frozen["eligibility"]["recipes"], "changed normal recipe")
        fresh = [w for w in self.wire if w["time"] >= frozen["at"]]
        need(1 <= len(fresh) <= 2 and all(self.spans[2][0] <= w["time"]/1e6 <= self.spans[2][1] for w in fresh)
             and len(self.wire) == len(fresh) + frozen["eligibility"]["traffic"]["requests"],
             "extra, missing or misplaced live response")
        report["traffic"] = {name: traffic(self.directory, name, len(fresh) if name == "admission" else 0)
                             for name in ("foreign", "admission", "changed", "replay")}
        observed = [line for line in (self.root / "provider.log").read_text().splitlines()
                    if "[GIN]" in line and '"/api/chat"' in line]
        need(len(observed) == len(self.wire), "provider request count mismatch")
        stop = one(self.events("provider-stopped"))
        need(stop["data"]["running"] is False and stop["data"]["id"] == next(
             e["data"]["id"] for e in self.events("container-runtime") if e["data"]["component"] not in (A, B, "server"))
             and self.spans[2][1] < stop["time"] * 1000 < self.spans[3][0], "provider shutdown not witnessed")
        denied = self.record("negative")
        require_denial(denied["personal"], "BLOCKED", "KNOWLEDGE_REQUIRED")
        other = self.client(1, B)
        owner = self.client(1)
        need(denied["owner"] == A and self.leaves[BOARD]["sha256"] in denied["catalog"]
             and any(action(e, "command") and e["data"]["text"] == text for e in other)
             and any(action(e, "command") and e["data"]["text"] == text for e in owner)
             and any(action(e, "command") and "java.lang.Runtime" in e["data"]["text"] for e in owner)
             and any(e["kind"] == "feedback" and e["data"]["text"] == denied["foreign"]
                     and "accepted=false reason=AUTHORITY_DENIED" in denied["foreign"] for e in other)
             and any(e["kind"] == "feedback" and e["data"]["text"] == denied["invalid"]
                     and "accepted=false reason=REQUEST_INVALID" in denied["invalid"] for e in owner),
             "missing paired public refusal")
        applied = one(e["time"] for e in owner if e["kind"] == "feedback"
                      and "personal-learning=APPLIED" in e["data"]["text"])
        scoped = canonical([e for e in owner if e["time"] >= applied] + [denied])
        need(not any(self.leaves[p]["sha256"].encode() in scoped for p in (TABLE, STICK)),
             "foreign descriptor leaked")
        report["foreign"] = self.unchanged(1, eligible, stopped / "foreign", self.catalog)
        admitted = catalog(root)
        need(set(admitted) == set(self.catalog) | {requested} and all(admitted[k] == v for k, v in self.catalog.items()),
             "admission added, removed or altered the wrong body")
        entry, ir = admitted[requested]
        pins = graph(fresh[-1], entry, ir, self.leaves, product)
        parent = entry["ref"]
        report["knowledge"] = {"childPins": pins, "parent": parent["sha256"], "ir": sha(canonical(ir)),
                               "response": fresh[-1]["outputSha256"], "wireCalls": fresh[-1]["calls"],
                               "proposals": [w["outputSha256"] for w in fresh],
                               "addedBodies": 1, "differentRelationFromPublic": product != STICK}
        writer = (self.root / "server/stdout.log").read_text(errors="replace")
        need(writer.count("PROCEDURE_EFFECT run=") == 12, "unexpected number of procedure writer events")
        for i, label, request, world, stock in ((2, "learn", case, root, actual), (4, "replay", again, saved_world, final)):
            _, stores = resolve(request)
            states = phases(stores, [BOARD, product], 1)
            record = self.record(label)
            proof, attempt = job_proof(world, record, A, people, entry, [parent, *child], 2, label == "learn")
            need(label != "learn" or meta["run"] == proof["submission"], "live root mismatch")
            events = self.client(i)
            request_events = [e for e in events if action(e, "command") and e["data"]["text"].startswith(
                "/aivillage kernel procedure ")]
            need(len(request_events) == (1 if i == 2 else 2) and all(
                 e["data"]["text"] == command(request, people["citizens"][A]) for e in request_events),
                 "assignment was not executed as drawn")
            start = request_events[0]["time"]
            need(any(e["kind"] == "feedback" and "run=" + proof["submission"] in e["data"]["text"]
                     and "accepted=true" in e["data"]["text"] for e in events if e["time"] >= start),
                 "no matching client acceptance")
            need(not any(proof["submission"] in str(e["data"]) for e in self.client(i, B)),
                 "private outcome leaked")
            changes = reconcile(self.native[i], people, people["entities"][A], stores, states)
            need(start <= changes[1]["time"] <= changes[-1]["time"] <= proof["allowance"]["deadline"],
                 "pre-request or late effect")
            if i == 2:
                need(start <= fresh[0]["time"] / 1e6 <= fresh[-1]["time"] / 1e6 <= changes[1]["time"] + 1,
                     "the observed proposal did not precede gameplay")
            before = menus([e for e in events if e["time"] < start], states[0][0])
            after_menus = menus([e for e in events if e["time"] > changes[-1]["time"]], states[-1][0])
            for m in [*before.values(), *after_menus.values()]:
                png = self.root / "clients/PlayerA/screenshots" / (m["frame"] + ".png")
                need(png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" and png.stat().st_size > 1024,
                     "missing rendered client frame")
                m["sha256"] = sha(png.read_bytes())
            need(catalog(world) == admitted, "saved program changed")
            report[label] = {**proof, "saved": saved(world, stock, people["entities"]),
                             "changes": changes, "before": before, "after": after_menus,
                             "writer": gateway(writer, proof, attempt, changes, pins, product)}
        need(all(report["learn"][k] != report["replay"][k] for k in ("job", "submission", "run")),
             "same attempt counted twice")
        need(all(action["time"] >= changes[-1]["time"] for action in request_events[1:]),
             "shortage control preceded consumption")
        require_denial(self.record("shortage"), "BLOCKED", "RESOURCE_MISSING")
        report["shortage"] = self.unchanged(4, final, saved_world, admitted, request_events[-1]["time"])
        blocked = self.record("incompatible")
        require_denial(blocked["view"], "INCOMPATIBLE", "DEPENDENCY_INCOMPATIBLE")
        expected = decode(canonical(blocked["before"]))
        expected[product]["result"]["count"] = 3 if product == STICK else 2
        original = blocked["before"]
        changed = blocked["changed"]
        need(changed == self.snapshots[3]["installedRecipes"] and original == self.snapshots[2]["installedRecipes"]
             and all(expected[k] == changed[k] for k in RECIPES)
             and "file/ek-compatibility" in changed["selected"]
             and any(action(e, "command") and e["data"]["text"] == replay for e in self.client(3)),
             "no installed dependency conflict")
        report["incompatible"] = self.unchanged(3, actual, altered, admitted)


def require_denial(view, status, reason):
    need(view["routing"]["status"] == status and view["marker"]["reason"] == reason
         and view["marker"]["effects"] == view["marker"]["modelCalls"] == 0
         and not view.get("resourceReceipts"), "incorrect refusal or unauthorized work")
