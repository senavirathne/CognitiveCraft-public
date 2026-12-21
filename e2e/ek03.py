"""W03 ordinary courier to follow handover on a fresh connected survival installation."""
import json
import math
import re
import uuid

from ek00 import A, B, check_identity, key, ordinary
from ek01 import LOG, supply
from fixtures import ARENA
from suite import UUID_PATTERN, atomic, require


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


def moving(h, job, low, high):
    def live():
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
    return h.wait(live, "Live native travel before interruption", 25)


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


def public(h):
    directory = h.root/"cases"/h.family
    stores = setup(h)
    evidence = {"citizen":h.citizens[A], "actor":h.entities[A], "stores":stores}
    try:
        h.release_gate()
        first = evidence["courier"] = submit(h, stores, "transfer-existing")
        evidence["during"] = moving(h, first, 9, 13)
        evidence["stopped"] = cancel(h, first)
        follow = evidence["follow"] = submit(h, stores, "follow")
        evidence["replacement"] = moving(h, follow, 3, 13)
        h.cancel_job(A, first)
        destination = h.client_snapshot(A)["pos"]
        evidence["target"] = destination
        h.wait(lambda: math.dist(actor(h, h.snapshot())["pos"], destination) <= 4,
               "Follow returned to the requesting player", 30)
        h.quiet(12)
        seen = next(e for e in h.client_snapshot(B)["entities"] if e["uuid"] == h.entities[A])
        require(math.dist(seen["pos"], destination) <= 4.3, "Second player did not see arrival")
        evidence["observer"] = seen
        h.screenshot(B, "arrival")
        evidence["released"] = cancel(h, follow)
        h.quiet(40)
        require(h.container(SOURCE, LOG) == 1 and not h.container(DESTINATION, LOG)
                and not actor(h, h.snapshot())["inventory"], "Late transfer after cancellation")
        return {"old":first, "new":follow, "arrived":True}
    finally:
        atomic(directory/"movement.json", evidence)
