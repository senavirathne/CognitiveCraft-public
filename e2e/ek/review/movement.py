"""Independent W03 draw and offline reconstruction from stopped installations."""
import itertools
import math
from pathlib import Path
import re
import secrets
import sys
import time

from oracle import (A, B, LOG, action, canonical, decode, key, menus, native_chunk, need,
                    one, read, rows, saved, sha, stack)
from review import PREDECESSOR, TREE, digest, pick, retain, seal, software, vault

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ek_evidence import connections

SRC, DST = [16, 201, 11], [3, 201, 11]
TRIALS = ("reverse", "reconnect", "foreign")
EXPOSED = frozenset({
    # Run 51457251094
    (1, 13, 44, 11),
    # Run 51411636158
    (2, 11, 42, 9),
    # Run 51348454034
    (0, 13, 42, 10),
    # Run 51280045396
    (1, 9, 47, 10),
    # Run 51254330638
    (2, 9, 46, 10),
    # Run 51230021310
    (0, 12, 48, 9),
    # Run 51128157012
    (0, 11, 42, 10),
    # Run 51091937487
    (2, 11, 46, 9),
    # Run 51059052990
    (1, 9, 47, 11),
    # Run 51024603353
    (0, 12, 44, 9),
    # Run 50931186584
    (0, 12, 50, 9),
    # Run 50852264927
    (2, 11, 45, 11),
    # Run 50825619798
    (2, 8, 47, 10),
    # Run 50806151786
    (2, 9, 42, 11),
    # Run 50760125932
    (2, 10, 47, 11),
    # Run 50739145458
    (1, 8, 48, 10),
    # Run 50723620007
    (2, 12, 49, 11),
    (1, 10, 46, 10),
})


def population():
    return [{"endpoint": [x, 201, z], "steps": n, "cancelAt": plane}
            for x, z, n, plane in itertools.product(range(3), range(8, 14), range(42, 51), range(9, 12))
            if (x, z, n, plane) not in EXPOSED]


def freeze(folder, audit):
    lock = read(folder.parent/"freeze.json")
    if not audit:
        actual, _ = software(folder/"blind")
        need(lock == actual, "changed software freeze")
    need(lock["predecessor"] == PREDECESSOR and lock["predecessorTree"] == TREE
         and read(folder/"address-review.json")["passed"] is True, "incomplete W02")
    pool = population()
    need(len(pool) >= 2, "no distinct movement reserve")
    return {"manifest": digest(folder.parent/"freeze.json"), "w02": digest(folder/"address-review.json"),
            "pool": sha(canonical(pool)), "size": len(pool)}, pool


def draw(folder):
    frozen, pool = freeze(folder, False)
    retain(folder/"movement-freeze.json", {"at": time.time_ns(), "inputs": frozen})
    stamp = digest(folder/"movement-freeze.json")
    secret, spare = secrets.token_bytes(32), secrets.token_bytes(32)
    case = pick(pool, secret, b"W03"+bytes.fromhex(stamp))
    reserve = pick([r for r in pool if r != case], spare, b"reserve"+bytes.fromhex(stamp))
    private = vault(folder/"trials")
    private.mkdir(mode=0o700)
    retain(private/"reserve.json", {"case": reserve, "opening": spare.hex()})
    retain(folder/"movement-selection.json", {"freeze": stamp, "at": time.time_ns(), "selected": case,
           "opening": secret.hex(), "id": sha(canonical(case)), "reserve": seal(reserve, spare, stamp)})


def selected(folder, audit):
    frozen, pool = freeze(folder, audit)
    prior, stamp = read(folder/"movement-freeze.json"), digest(folder/"movement-freeze.json")
    choice = read(folder/"movement-selection.json")
    case = pick(pool, bytes.fromhex(choice["opening"]), b"W03"+bytes.fromhex(stamp))
    need(prior["inputs"] == frozen and choice["freeze"] == stamp and prior["at"] <= choice["at"]
         and choice["id"] == sha(canonical(case)) and case == choice["selected"], "changed draw")
    if not audit:
        spare = read(vault(folder/"trials")/"reserve.json")
        need(spare["case"] in pool and spare["case"] != case and
             seal(spare["case"], bytes.fromhex(spare["opening"]), stamp) == choice["reserve"], "reserve changed")
    return choice


def movement_traffic(raw, first, validate=connections):
    """Read split strace records without modifying the trace or skipping interleaved calls."""
    if " <unfinished ...>" not in raw:
        return validate(raw, fresh=False, first=first)

    lines = raw.splitlines(keepends=True)
    pending, joins = {}, []
    for index, line in enumerate(lines):
        record = re.fullmatch(r"\s*(\d+)\s+(\d+\.\d+)\s+(.+)", line.rstrip("\n"))
        if not record:
            continue  # The shared reader still checks this line.
        pid, timestamp, call = int(record[1]), float(record[2]), record[3]
        if pid in pending:
            start, opened = pending.pop(pid)
            need(call.startswith("<... execve resumed>)") and opened <= timestamp < first["time"]/1000,
                 "mismatched or late startup continuation")
            lines[start] = (lines[start].rstrip("\n").removesuffix(" <unfinished ...>")
                            + call.removeprefix("<... execve resumed>") + "\n")
            lines[index] = ""
            joins.append({"pid":pid, "start":start+1, "resume":index+1})
        elif call.startswith("execve(") and call.endswith(" <unfinished ...>"):
            need(pid != first["pid"], "split server launch")
            pending[pid] = index, timestamp
    need(not pending, "incomplete startup record")
    proof = validate("".join(lines), fresh=False, first=first)
    if joins:
        proof["joins"] = joins
        proof["joinedTraceSha256"] = proof["traceSha256"]
        proof["traceSha256"] = sha(raw.encode())
    return proof


def runtime(root, lock, lane, boots, command="logistics", *, crash=None):
    meta = read(root/"metadata.json")
    expected = lock["runs"][lane]["sha256"]
    need(meta["sourceCommit"] == lock["source"] and meta["sourceTree"] == lock["tree"]
         and not meta["dirty"] and meta["releaseSha256"] == expected and meta["topology"] == "compose"
         and meta["minecraft"] == "26.3" and meta["loader"] == "0.19.5", "wrong installation")
    events = list(rows(root/"supervisor.jsonl"))
    starts = [r["data"] for r in events if r["kind"] == "container-runtime"]
    stops = [r["data"] for r in events if r["kind"] == "process-stop-witness"]
    servers = [s for s in stops if s["component"] == "server"]
    if crash is not None:
        index, reader = crash
        need(0 <= index < boots and servers[index]["hard"], "missing interruption")
        interrupted = servers[index]
        state = interrupted["state"]
        need(state["Status"] == "exited" and state["Pid"] == 0 and state["ExitCode"] == 137
             and state["FinishedAt"] and not state["OOMKilled"] and not state["Error"]
             and one(e["data"]["process"] for e in events if e["kind"] == "sigkill") == interrupted["process"],
             "unwitnessed server kill")
    need(len(starts) == len(stops) == boots+2 and len({s["id"] for s in starts}) >= 3
         and all(s["imageId"] in lock["images"].values() for s in starts)
         and all((not s["hard"] or (crash is not None and s is interrupted))
                 and not s["state"]["Running"] for s in stops), "incomplete container history")
    for component in ("server", A, B):
        items = [s for s in stops if s["component"] == component]
        tool = "observer.jar" if component == "server" else "client.jar"
        need(len(items) == (boots if component == "server" else 1), "lost process")
        for item in items:
            mods = {m["name"]: m["sha256"] for m in item["process"]["mods"]}
            need(mods["ai-villages-0.1.0.jar"] == expected and mods[tool] == lock["instruments"][tool]
                 and any(s["component"] == component and s["id"] == item["container"] for s in starts),
                 "wrong client or server binary")
    ordinary = [e for e in events if e["kind"] == "ordinary-players"]
    need(len(ordinary) == boots and all(all(command in t and not {"enroll", "inference"} & set(t)
         for t in e["data"]["trees"].values()) for e in ordinary), "privileged command tree")
    traces = [p.read_text() for p in (root/"server").glob("connections-*.log")]
    traces.sort(key=lambda t: float(t.split()[1]))
    first = []
    launches = [float(t.split()[1])*1000 for t in traces]
    for row in rows(root/"server/observations.jsonl"):
        if len(first) < len(launches) and row["time"] > launches[len(first)]:
            first.append(row)
    need(len(first) == len(traces) == boots and not any("htons(11435)" in raw for raw in traces),
         "missing trace or unobserved inference")
    return [movement_traffic(raw, sample, reader if crash is not None and i == index else connections)
            for i,(raw,sample) in enumerate(zip(traces, first, strict=True))]


def job_evidence(job, case, mode, state):
    attempt = one(job["attempts"])
    request = job["request"]["request"]["arguments"]
    worker = attempt["worker"]
    usage, cap, budget = job["usage"], job["allowance"], attempt["allowance"]
    need(job["request"]["principal"] == case["players"][A] and job["request"] == attempt["request"]
         and worker["entity"] == case["actor"] and worker["citizen"] == case["citizen"]
         and job["generation"] == attempt["generation"] == 1 and not job["children"] and not job["dependencies"]
         and job["state"] == state and not attempt["uncertain"] and request["logistics"]["mode"] == mode
         and request["logistics"]["maxTicks"] == (600 if mode == "FOLLOW" else 1200), "wrong movement attempt")
    need(usage == attempt["usage"] and cap["deadline"] == budget["deadline"]
         and 0 < usage["TRAVEL_BLOCKS"] <= budget["maxima"]["TRAVEL_BLOCKS"]
         and all(0 <= v <= budget["maxima"][k] <= cap["maxima"][k] for k, v in usage.items()),
         "renewed or uncharged movement")
    return {"job": job["id"], "submission": job["submission"], "attempt": attempt["id"],
            "generation": attempt["generation"], "actorGeneration": request["logistics"]["actorGeneration"],
            "usage": usage, "allowance": cap, "state": state, "mode": mode, "reason": job.get("reason")}


def navigation(nav, before, after, stale, trial):
    old, new = before["attempt"], after["attempt"]
    live = [r for r in nav if r.get("controller")]
    need(old != new and set(r["controller"] for r in live) == {old, new}
         and len({r["incarnation"] for r in nav}) == 1, "unexpected controller or incarnation")
    prior = [r for r in live if r["controller"] == old]
    successor = [r for r in live if r["controller"] == new]
    need(prior[-1]["tick"] < successor[0]["tick"], "overlap or stale navigation")
    for path, job in ((prior, before), (successor, after)):
        started = [r for r in path if r["call"] == "start" and r["accepted"]]
        adapter = "FollowObservationAdapter" if job["mode"] == "FOLLOW" else "MinecraftNavigationAdapter"
        need(started and all(adapter in s["caller"][0] for s in started), "wrong native issuer")
        need(all(r["occupied"] for r in path if r["call"] == "start"), "movement without assignment")
        need(any(r["call"] == "tick" and not r["done"] and r.get("cursor", 0) > 0 for r in path),
             "no native path progress")
        job["starts"] = started
        job["stops"] = [r for r in path if r["call"] == "stop" and r.get("path")]
        ticks = [r for r in path if r["call"] == "tick"]
        need(all(b["tick"] == a["tick"]+1 for a, b in zip(ticks, ticks[1:]))
             and all(r.get("controller") == job["attempt"] for r in nav
                     if path[0]["time"] < r["time"] < path[-1]["time"])
             and all(adapter in r["caller"][0] for r in job["stops"] if r["time"] >= started[0]["time"]),
             "missing path tick or foreign stop")
        job["distance"] = sum(math.dist(a["feet"], b["feet"]) for a, b in zip(ticks, ticks[1:]))
        job["elapsed"] = path[-1]["tick"] - path[0]["tick"]
        need(job["distance"] > .5 and path[-1]["time"] <= job["allowance"]["deadline"],
             "missing displacement or expired owner")
    stop = before["stops"][-1]
    start = after["starts"][0]
    need(not stop["done"] and stop["path"] in {r["path"] for r in before["starts"]}
         and start["path"] != stop["path"] and start["goal"] != stop["goal"]
         and stop["time"] < start["time"] <= stale, "missing handover during travel")
    def moving(r):
        return r["call"] == "tick" and not r["done"] and r.get("path") == start["path"]
    need(any(moving(r) and r["time"] <= stale for r in successor)
         and any(moving(r) and r["time"] >= stale for r in successor), "stale command missed live replacement")
    if trial == "reconnect":
        need(len(after["starts"]) >= 2 and after["stops"][0]["time"] < after["starts"][-1]["time"],
             "no native stop and resume")
    available = [r for r in nav if r["time"] > successor[-1]["time"] and not r["occupied"] and not r.get("controller")]
    for r in available:
        if r["call"] != "start" or not r["accepted"] or "MoveToTargetSink" not in r["caller"][0]:
            continue
        for step in available:
            if step["time"] > r["time"] and step.get("path") == r["path"] and math.dist(step["feet"], r["feet"]) > .5:
                return [r, step]
    need(False, "no voluntary movement after release")


def jobs(world):
    header, separator, body = (world/"data/cognitivecraft/jobs/v1/state.jsonl").read_bytes().partition(b"\n")
    meta = decode(header)
    values = [decode(line) for line in body.splitlines()]
    # The logistics envelope uses schema 5. Its two ordinary job records are schema 1.
    need(separator and meta["schema"] == 5 and meta["records"] == len(values) == 2
         and sha(body) == meta["sha256"] and body.endswith(b"\n") and all(
             r["schema"] == 1 and r["kind"] == "job" and r["request"]["world"] == meta["world"]
             for r in values), "unexpected logistics journal")
    return {v["id"]: v for v in values}


def stopped(world, entities, delivered):
    proof = saved(world, {key(DST): stack(LOG, int(delivered))}, entities)
    chunk = native_chunk(world/"dimensions/minecraft/overworld/region/r.0.0.mca", 1, 0)
    src = one(b for b in chunk["block_entities"] if [b[c] for c in "xyz"] == SRC)
    need(src["id"] == "minecraft:chest" and "LootTable" not in src
         and [{"slot": s["Slot"], "item": s["id"], "count": s.get("count", 1),
               "patch": str(s.get("components", {}))} for s in src.get("Items", [])] == stack(LOG, int(not delivered)),
         "unreconciled saved source")
    return {**proof, "source": sha(canonical(src))}


def shipment(frames, people, actor, reverse, second):
    phases = []
    previous = None
    for frame in frames:
        need(previous is None or frame["gameTick"] == previous+1, "missing custody tick")
        previous = frame["gameTick"]
        worker = one(r for r in frame["actors"] if r["uuid"] == actor)
        need(worker["alive"] and not worker["noAI"] and not any(d["item"] == LOG for d in frame["drops"])
             and all(r["survival"] and not any(s["item"] == LOG for s in r["slots"])
                     for r in frame["players"].values())
             and all(not any(s["item"] == LOG for s in r["slots"]) for r in frame["actors"] if r != worker),
             "unobserved stock or disabled actor")
        slots = [frame["containerSlots"][key(SRC)], worker["slots"], frame["containerSlots"][key(DST)]]
        vector = [int(bool(i)) for i in slots]
        need(sum(vector) == 1 and slots == [stack(LOG, n) for n in vector], "stock loss, substitution or duplicate")
        if not phases or phases[-1]["stock"] != vector:
            phases.append({"tick": previous, "time": frame["time"], "stock": vector, "feet": worker["pos"]})
    expected = [[1, 0, 0]] + ([[0, 1, 0], [0, 0, 1]] if reverse else [])
    need([p["stock"] for p in phases] == expected and set(frames[0]["players"]) == set(people.values()),
         "incorrect transfer sequence")
    if reverse:
        need(second["starts"][0]["time"] <= phases[1]["time"] < phases[2]["time"] <= second["allowance"]["deadline"],
             "transfer outside replacement")
        for change, point in zip(phases[1:], (SRC, DST)):
            need(math.dist(change["feet"], [v+.5 for v in point]) < 4, "remote writer")
    return phases


def trial_proof(root, name, draw=None):
    public, reverse = name == "public", name == "reverse"
    directory = root/"cases"/("W03-PUBLIC" if public else "W03-TRIALS")
    case = read(directory/(name+".json"))
    world = (root/"server/game" if name in ("foreign", "public") else root/"stopped"/name)/"world"
    job = jobs(world)
    modes = ["TRANSFER_EXISTING", "FOLLOW"]
    before = job_evidence(job[case["first"]], case, modes[int(reverse)], "CANCELLED")
    after = job_evidence(job[case["second"]], case, modes[int(not reverse)], "SUCCEEDED" if reverse else "CANCELLED")
    registry = read(world/"data/cognitivecraft/citizens/v1/state.json")["citizens"]
    citizen = one(c for c in registry if c["entityId"] == case["actor"])
    carrier = job[case["second" if reverse else "first"]]["request"]["request"]["arguments"]
    route = carrier["logistics"]
    need(carrier["amount"]["value"] == 1 and route["item"] == LOG
         and [route[p]["storage"] for p in ("source", "destination")] == case["stores"], "wrong shipment")
    need(before["actorGeneration"] == after["actorGeneration"] == citizen["lifecycle"]["generation"]
         and citizen["principal"] == case["players"][A] and citizen["citizenId"] == case["citizen"]
         and case["entities"][A] == case["actor"], "worker generation changed")
    start, end = case["begin"], case["end"]
    events = list(rows(root/"supervisor.jsonl"))
    finish = next(e["time"]*1000 for e in events if e["kind"] == "process-stop-witness" and e["time"]*1000 > end)
    need(not any(e["kind"] in ("fixture-setup", "console-lifecycle") and start <= e["time"]*1000 <= end
                 for e in events), "console during measured play")
    clients = {p: [r for r in rows(root/f"clients/{p}/events.jsonl") if start <= r["time"] < finish] for p in (A, B)}
    owner, other = clients[A], clients[B]
    commands = [e for e in owner if action(e, "command")]
    need(any(action(e, "use") and e["data"]["pos"] == [2,201,4] for e in owner), "gate never opened")
    for entry in (before, after):
        kind = entry["mode"].lower().replace("_", "-")
        args = "600" if kind == "follow" else " ".join(case["stores"]) + ' "minecraft:oak_log" 1'
        text = f'/aivillage kernel logistics {kind} {entry["submission"]} {case["citizen"]} {args}'
        entry["submitted"] = one(e["time"] for e in commands if e["data"]["text"] == text)
    cancel = "/aivillage kernel job-cancel "+before["job"]
    stale = next(e["time"] for e in commands if e["time"] > after["submitted"] and e["data"]["text"] == cancel)
    nav = []
    with (root/"server/stdout.log").open() as stream:
        for line in stream:
            if "EK_NAV " in line and case["actor"] in line:
                row = decode(line.split("EK_NAV ", 1)[1])
                if start <= row["time"] <= end and row["actor"] == case["actor"]:
                    nav.append(row)
    vanilla = navigation(nav, before, after, stale, name)
    stop = before["stops"][-1]
    need(any(e["data"]["text"] == cancel and before["starts"][0]["time"] <= e["time"] <= stop["time"]
             for e in commands) and stop["time"] <= after["submitted"], "no live cancellation")
    native = [r for r in rows(root/"server/custody.jsonl") if start <= r["time"] <= end]
    changes = shipment(native, case["players"], case["actor"], reverse, after)
    target = [x+.5 for x in DST] if reverse else case["target"]
    seen = next(
        r for r in rows(root/f"clients/{B}/observations.jsonl") if stale <= r["time"] <= end
        and r["state"].get("uuid") == case["players"][B] and case["observer"] in r["state"]["entities"])
    observed = case["observer"]
    frame = min(native, key=lambda r: abs(r["time"]-seen["time"]))
    worker = one(a for a in frame["actors"] if a["uuid"] == case["actor"])
    need(observed["uuid"] == case["actor"] and observed["networkId"] == stop["incarnation"]
         and math.dist(observed["pos"], target) <= 4.3 and math.dist(observed["pos"], worker["pos"]) < 1
         and abs(frame["time"]-seen["time"]) < 500, "no independent arrival")
    if not reverse:
        need(math.dist(frame["players"][case["players"][A]]["pos"], target) < .2
             and any(r["time"] >= stale and r.get("controller") == after["attempt"]
                     and math.dist(r["feet"], target) <= 4 for r in nav), "wrong follow endpoint")
    if not public:
        need(draw["at"] < start*1000000, "late selection")
        setting = draw["selected"]
        if reverse:
            need(any(action(e, "move") and e["data"]["ticks"] == setting["steps"] and e["data"]["yaw"] == -90
                     for e in owner), "wrong east walk")
        else:
            need(stop["feet"][0] >= setting["cancelAt"] and math.dist(target, [v+.5 if i!=1 else v
                 for i,v in enumerate(setting["endpoint"])]) <= 1, "wrong return cell or plane")
    if name == "foreign":
        intrusions = [e for e in other if action(e, "command")]
        need(len(intrusions) == 2 and all(before["starts"][0]["time"] < e["time"] < stop["time"] for e in intrusions)
             and "logistics come " in intrusions[0]["data"]["text"] and intrusions[0]["data"]["text"].endswith(case["citizen"])
             and intrusions[1]["data"]["text"] == cancel and sum(
                 e["kind"] == "feedback" and bool(re.search("unauthor|author|private|unknown|not found|owner required|another principal|unavailable in your scope",
                     e["data"]["text"], re.I)) for e in other) >= 2, "missing foreign refusal")
    if name == "reconnect":
        lost = one(e["time"] for e in owner if action(e, "disconnect"))
        returned = next(e["time"] for e in owner if e["time"] > lost and e["kind"] == "play"
                        and e["data"]["uuid"] == case["players"][A])
        need(stale <= lost <= after["stops"][0]["time"] <= returned < seen["time"]
             and any(case["players"][A] not in r["players"] for r in native), "no interrupted owner")
    inspections = {}
    for who, store, count in ((A, SRC, int(not reverse)), (B, DST, int(reverse))):
        inspection = menus(clients[who], {key(store): stack(LOG, count)})[key(store)]
        path = root/"clients"/who/"screenshots"/(inspection["frame"]+".png")
        need(path.stat().st_size > 1024 and inspection["packet"] > stale, "missing final inventory")
        inspections[who] = {**inspection, "sha256": digest(path)}
    return {"first": before, "second": after, "stale": stale, "actor": case["actor"], "target": target,
            "observer": observed, "vanilla": vanilla, "changes": changes, "menus": inspections,
            "saved": stopped(world, case["entities"], reverse)}


def verify(folder, report, audit=False, public=False):
    lock = read(folder.parent/"freeze.json")
    root = folder/("movement" if public else "trials")
    choice = None if public else selected(folder, audit)
    report["traffic"] = runtime(root, lock, folder.name, 1 if public else 4)
    if choice:
        report["selection"] = choice
        original = root/"stopped/prepared/world"
        identity = read(root/"cases/W03-TRIALS/reverse.json")
        report["prepared"] = stopped(original, identity["entities"], False)
        for trial in TRIALS:
            case = read(root/"cases/W03-TRIALS"/(trial+".json"))
            need(all(case[k] == identity[k] for k in ("players", "entities", "actor", "citizen", "stores")),
                 "different participants in stopped-world copies")
    for name in (("public",) if public else TRIALS):
        report[name] = trial_proof(root, name, choice)
    result = one(r for r in read(root/"results.json")["results"] if r["status"] != "NOT_EXECUTED")
    need(result["id"] == ("W03-PUBLIC" if public else "W03-TRIALS") and result["status"] == "PASS",
         "runner failure")


if __name__ == "__main__":
    operation, path = sys.argv[1:]
    folder = Path(path).resolve(strict=True)
    if operation == "draw":
        draw(folder)
    else:
        report, passed = {}, False
        public = operation == "public"
        try:
            verify(folder, report, operation == "audit", public)
            passed = True
        finally:
            if operation != "audit":
                names = ("public",) if public else TRIALS
                retain(folder/("public-movement.json" if public else "movement-review.json"),
                       {"evidence": report, "passed": passed, "dispositions": {
                           k: "demonstrated positive" if k in report else "inconclusive attempt" for k in names}})
