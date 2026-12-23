"""W03 ordinary courier to follow handover on a fresh connected survival installation."""
import json
import math
import re
import shutil
import uuid

from ek00 import A, B, check_identity, key, ordinary
from ek01 import LOG, supply
from fixtures import ARENA
from suite import DENIED_PATTERN, UUID_PATTERN, atomic, read, require


SOURCE = [16, 201, 11]
DESTINATION = [3, 201, 11]
TERMINAL = {"SUCCEEDED", "CANCELLED", "FAILED", "INTERRUPTED"}


def register(h, point, role, permission):
    h.walk(A, point, reach=2)
    h.action(A, "look", pos=point)
    h.quiet(10)
    prefix = "/aivillage kernel storage "
    selection = h.command(A, prefix+"register chest "+role+" Waypoint", r"^Storage selection=.*type=chest")
    token = re.search("selection=(" + UUID_PATTERN + ")", selection)[1]
    confirmed = h.command(A, prefix+"confirm "+token, r"^Storage registered=.*state=VERIFIED_LIVE")
    store = re.search("registered=(" + UUID_PATTERN + ")", confirmed)[1]
    h.command(A, prefix+f"share {store} {permission} player {h.players[A]}", "^Storage GRANT="+store)
    return store


def setup(h):
    h.env.update(EK_LOGISTICS="true", EK_STORAGE_REGISTRATION="true")
    for name in ("ek-custody", "ek-trace", "ek-movement"):
        (h.root/name).touch()
    h.fresh(two=True)
    check_identity(h)
    h.enroll(A, "Ada")
    h.enroll(B, "Mira")
    h.console(["fill 4 200 6 8 200 12 minecraft:stone", "fill 4 201 6 8 201 12 minecraft:air",
               "fill 11 201 9 11 202 10 minecraft:air", "setblock 16 201 11 minecraft:chest",
               "setblock 3 201 11 minecraft:chest", "setblock 14 201 5 minecraft:oak_log"])
    h.console(["deop PlayerA", "deop PlayerB"], lifecycle=True)
    ordinary(h)
    h.actions_active = True
    require(all(h.snapshot()["containerSlots"].get(key(p)) == [] for p in (SOURCE, DESTINATION)),
            "Expected two empty chests")
    supply(h, [14, 201, 5], SOURCE)
    source = register(h, SOURCE, "materials", "withdraw")
    destination = register(h, DESTINATION, "output", "deposit")
    h.walk(B, [13,201,6], reach=1)
    h.walk(A, ARENA["gateA"], reach=2)
    return [source, destination]


def submit(h, stores, kind):
    args = "600" if kind == "follow" else f'{stores[0]} {stores[1]} "{LOG}" 1'
    command = f"/aivillage kernel logistics {kind} {uuid.uuid4()} {h.citizens[A]} {args}"
    result = h.command(A, command, "^Logistics admitted=|unavailable|denied")
    require("admitted=true" in result, result)
    return re.search("job=(" + UUID_PATTERN + ")", result)[1]


def actor(h, frame):
    return next(a for a in frame["actors"] if a["uuid"] == h.entities[A])


def observed(h):
    worker = h.entities[A]
    with (h.root/"server/stdout.log").open() as f:
        for line in f:
            if "EK_NAV " in line and worker in line and line.endswith("\n"):
                yield json.loads(line.split("EK_NAV ",1)[1])


def motion(h, job, low, high):
    row = h.job_view(A, job)
    if not row:
        return None
    require(row["state"] not in TERMINAL, f'Premature {row["state"]} {row.get("reason")}')
    if row["state"] != "ACTIVE" or not row["attempts"]:
        return None
    latest = list(observed(h))[-1]
    if (latest.get("controller") == row["attempts"][-1]["id"] and latest.get("path")
            and not latest["done"] and low < latest["feet"][0] < high):
        return latest


def moving(h, job, low, high):
    return h.wait(lambda: motion(h, job, low, high), "Live native travel before interruption", 25)


def finish(h, job, state):
    def terminal():
        row = h.job_view(A, job)
        if not row or row["state"] not in TERMINAL:
            return None
        require(row["state"] == state, f'Unexpected terminal {row["state"]} {row.get("reason")}')
        return row
    return h.wait(terminal, "Terminal movement job " + job, 60)


def cancel(h, job):
    h.cancel_job(A, job)
    return finish(h, job, "CANCELLED")


def start_record(h, stores):
    return {"citizen": h.citizens[A], "actor": h.entities[A], "stores": stores,
            "players": dict(h.players), "entities": dict(h.entities), "begin": h.snapshot()["time"]}


def vanilla(h, since):
    def walking():
        path = None
        for r in observed(h):
            if r["time"] <= since or r.get("controller") or r["occupied"]:
                continue
            if r["call"] == "start" and r["accepted"] and "MoveToTargetSink" in r["caller"][0]:
                path = r
            if (path and r["call"] == "tick" and r.get("path") == path.get("path")
                    and math.dist(r["feet"], path["feet"]) > .5):
                return [path, r]
    return h.wait(walking, "Ordinary autonomous navigation after release", 30)


def outbound(h, evidence, foreign, case):
    """Observe the citizen while the player walks, including when the citizen is faster."""
    first = evidence["first"]
    challenged = not foreign

    def intervene():
        nonlocal challenged
        if "stopped" in evidence:
            return True
        require(h.container(SOURCE, LOG) == 1, "Missed outbound intervention before withdrawal")
        if not challenged:
            if not motion(h, first, 2.4, 10):
                return None
            prefix = "/aivillage kernel "
            h.command(B, prefix+f"logistics come {uuid.uuid4()} {h.citizens[A]}", DENIED_PATTERN)
            h.command(B, prefix+"job-cancel "+first, DENIED_PATTERN)
            require(not h.snapshot()["knownPlayers"][B]["jobs"], "Foreign movement job was created")
            challenged = True
        crossing = motion(h, first, case["cancelAt"], 13)
        if not crossing:
            return None
        require(h.container(SOURCE, LOG) == 1, "Missed outbound cancellation before withdrawal")
        evidence["during"] = crossing
        evidence["stopped"] = cancel(h, first)
        return True

    h.walk(A, case["endpoint"], reach=.75, on_step=intervene)
    h.wait(intervene, "Live outbound travel before interruption", 25)


def handover(h, evidence, trial, case):
    stores = evidence["stores"]
    reverse = trial == "reverse"
    first_kind, second_kind = ("follow", "transfer-existing") if reverse else ("transfer-existing", "follow")
    h.release_gate()
    first = evidence["first"] = submit(h, stores, first_kind)
    if trial in ("foreign", "reconnect"):
        outbound(h, evidence, trial == "foreign", case)
    else:
        if reverse:
            h.action(A, "move", yaw=-90, ticks=case["steps"])
        evidence["during"] = moving(h, first, 5 if reverse else 9, 13)
        evidence["stopped"] = cancel(h, first)
    second = evidence["second"] = submit(h, stores, second_kind)
    evidence["replacement"] = moving(h, second, 3, 13)
    h.cancel_job(A, first)
    if trial == "reconnect":
        h.disconnect(A)
        evidence["away"] = h.snapshot()["time"]
        h.start(A)
        evidence["resumed"] = moving(h, second, 2, 13)
    if reverse:
        evidence["released"] = finish(h, second, "SUCCEEDED")
        destination = [x+.5 for x in DESTINATION]
    else:
        destination = h.client_snapshot(A)["pos"]
        h.wait(lambda: math.dist(actor(h, h.snapshot())["pos"], destination) <= 4,
               "Follow returned to the requesting player", 30)
        h.quiet(12)
    evidence["target"] = destination
    seen = next(e for e in h.client_snapshot(B)["entities"] if e["uuid"] == h.entities[A])
    require(math.dist(seen["pos"], destination) <= 4.3, "Second player did not see arrival")
    evidence["observer"] = seen
    h.screenshot(B, trial+"-arrival")
    if not reverse:
        evidence["released"] = cancel(h, second)
    h.quiet(40)
    require(h.container(SOURCE, LOG) == int(not reverse) and h.container(DESTINATION, LOG) == int(reverse)
            and not actor(h, h.snapshot())["inventory"], "Unexpected transfer after cancellation")
    evidence["vanilla"] = vanilla(h, evidence["replacement"]["time"])
    require(h.menu_count(B, DESTINATION, LOG) == int(reverse), "Destination menu disagreement")
    require(h.menu_count(A, SOURCE, LOG) == int(not reverse), "Source menu disagreement")
    require(h.model_calls() == h.model_baseline, "Movement invoked inference")
    evidence["end"] = h.snapshot()["time"]
    return {"old":first, "new":second, "arrived":True}


def run(h, stores, name, case=None):
    directory = h.root/"cases"/h.family
    evidence = start_record(h, stores)
    try:
        return handover(h, evidence, name, case)
    finally:
        atomic(directory/(name+".json"), evidence)


def public(h):
    return run(h, setup(h), "public")


def trials(h):
    # One genuine player-prepared stopped world. Each intervention gets its own copy.
    case = read(h.root.parent/"movement-selection.json")["selected"]
    stores = setup(h)
    h.save_checkpoint()
    game = h.root/"server/game"
    stopped = h.root/"stopped"
    stopped.mkdir()
    results = {}
    for name, previous in (("reverse", "prepared"), ("reconnect", "reverse"), ("foreign", "reconnect")):
        h.stop("server")
        for player in (A, B):
            h.wait(lambda: not h.action(player, "snapshot")["play"], "World closed")
        game.rename(stopped/previous)
        shutil.copytree(stopped/"prepared", game)
        h.start("server")
        for player in (A, B):
            h.start(player)
        check_identity(h)
        ordinary(h)
        results[name] = run(h, stores, name, case)
        h.save_checkpoint()
    return results
