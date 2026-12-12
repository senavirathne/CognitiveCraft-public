"""W01 player requests. The two requested outputs are roles, never method IDs."""
import json
import re

from ek00 import (A, B, ordinary, check_identity, key, no_research, provider, restart,
                  shutdown, stop_service, take_crop, traffic)
from ek.transport import ObservationServer, link
from ek_evidence import inventory
from fixtures import ARENA
from suite import UUID_PATTERN, atomic, player_inventory, require


def request(citizen, source, left, right):
    """An unordered pair of output roles and an input store."""
    def output(role):
        item, target = role
        return [item, *target]
    return " ".join(map(str, ["/aivillage", "kernel", "procedure", citizen,
                              *output(left), *output(right), "from", *source]))


def assert_visible(trees):
    for player in (A, B):
        nodes = set(trees[player])
        require({"make-planks", "make-sticks"} <= nodes and not {"enroll", "inference"} & nodes,
                "Need a player who can already request both individual outcomes")
        require("procedure" in nodes, "The ordinary player has no bounded procedure command")


def public_example(h):
    """Public regression only. Exclude these bindings from the independent draw."""
    trees = {p: sorted(h.client_snapshot(p)["tree"]["kernel"]) for p in (A, B)}
    text = request(h.citizens[A], SUPPLY, ("stick", FINAL), ("oak_planks", RELAY))
    before = h.snapshot()
    response = h.command(A, text, "run="+UUID_PATTERN+"|(?i:unknown or incomplete command|incorrect argument for command)")
    h.quiet(5)
    after = h.snapshot()
    record = {"request": text, "trees": trees, "response": response,
              "before": before["gameTick"], "after": after["gameTick"],
              "stock": [s["containerSlots"] for s in (before, after)],
              "calls": [s["generationCalls"] for s in (before, after)],
              "runs": [sorted(s["players"][A]["runs"]) for s in (before, after)]}
    atomic(h.root / "cases/W01-INGRESS/request.json", record)
    if "procedure" not in trees[A]:
        require(all(record[k][0] == record[k][1] for k in ("stock", "calls", "runs")),
                "Unrecognized procedure changed the world")
    assert_visible(trees)
    require("accepted=true" in response, "Two known actions could not be requested together")
    return re.search("run=("+UUID_PATTERN+")", response).group(1)


def ingress(h):
    (h.root/"ek-custody").touch()
    h.fresh(two=True)
    h.enroll()
    h.enroll(B, "Mira")
    h.console(["deop PlayerA", "deop PlayerB"], lifecycle=True)
    ordinary(h)
    h.actions_active = True
    return public_example(h)


# Public example only. These coordinates are never eligible for blind selection.
SUPPLY, RELAY, FINAL = [17, 201, 7], [7, 201, 9], [9, 201, 7]
LEAF_SOURCE, LEAF_RELAY, LEAF_FINAL = [2, 201, 7], [4, 201, 7], [4, 201, 9]
REUSE_SOURCE, REUSE_RELAY, REUSE_FINAL = [12, 201, 7], [14, 201, 7], [16, 201, 9]
LOGS = [[x, 201, 11] for x in (13, 15, 17)]
LOG, PLANK, STICK = "minecraft:oak_log", "minecraft:oak_planks", "minecraft:stick"


def arrange(h):
    """Unoccupied stores and terrain. No inventory grants, drops, scripts or prepared methods."""
    stores = [LEAF_SOURCE, LEAF_RELAY, LEAF_FINAL, REUSE_SOURCE, REUSE_RELAY, REUSE_FINAL]
    h.console([f"setblock {x} {y} {z} minecraft:chest" for x, y, z in stores] +
              [f"setblock {x} {y} {z} minecraft:oak_log" for x, y, z in LOGS])
    h.wait(lambda: all("minecraft:oak_log" in h.snapshot()["blocks"][key(p)] for p in LOGS)
           and all(h.snapshot()["containerSlots"].get(key(p)) == []
                   for p in stores + [SUPPLY, RELAY, FINAL]), "Empty stores and harvestable terrain")


def supply(h, pos, target):
    """One survival player obtains and moves one real input through the client."""
    require(player_inventory(h, B, LOG) == 0 and h.container(target, LOG) == 0, "Unexpected input stock")
    take_crop(h, B, pos, LOG)
    h.walk(B, target)
    h.action(B, "open", pos=target)
    menu = h.wait(lambda: (s if (s := h.client_snapshot(B))["menu"] > 0 else None), "Opened supply menu")
    stack, = [s for s in menu["slots"] if s["playerInventory"] and s["item"] == LOG]
    require(stack["count"] == 1, "Unexpected harvested quantity")
    h.action(B, "menu-click", slot=stack["slot"], quick=True)
    h.wait(lambda: h.container(target, LOG) == 1 and player_inventory(h, B, LOG) == 0, "Native supply transfer")
    h.action(B, "close-menu")
    require(h.menu_count(A, target, LOG) == 1, "Owner did not see donor's delivery")


def run_id(h, text):
    answer = h.command(A, text, "run=" + UUID_PATTERN)
    require("accepted=true" in answer, "Player submission refused " + answer)
    return re.search("run=(" + UUID_PATTERN + ")", answer).group(1)


def learn_leaf(h, command, source, target, ingredient, consumed, product, quantity):
    before = h.container(source, ingredient)
    require(before >= consumed and h.menu_count(A, target, product) == 0, "Invalid leaf preconditions")
    text = " ".join(map(str, ["/aivillage", "kernel", command, h.citizens[A], quantity, *source, *target]))
    run = run_id(h, text)
    view = h.terminal(A, run, 650)
    atomic(h.root/"cases"/h.family/(command+".json"), {"run": run, "view": view})
    require(view["routing"]["status"] == "MISSING_IMPLEMENTATION" and view["marker"]["outcome"] == "ADMITTED"
            and view["marker"]["modelCalls"] > 0, "Expected genuine first acquisition of " + command)
    require(h.menu_count(A, source, ingredient) == before - consumed
            and h.menu_count(A, target, product) == quantity, "Leaf physical delta mismatch")
    return view["marker"]["artifactSha256"]


def controls(h):
    """Public negative controls run over the same stock and eligible actor."""
    before = h.snapshot()
    foreign = request(h.citizens[A], SUPPLY, ("stick", FINAL), ("oak_planks", RELAY))
    denial = h.command(B, foreign, "accepted=false reason=AUTHORITY_DENIED")
    invalid = request(h.citizens[A], SUPPLY, ("java.lang.Runtime", FINAL), ("oak_planks", RELAY))
    refusal = h.command(A, invalid, "accepted=false reason=REQUEST_INVALID")
    h.quiet(5)
    after = h.snapshot()
    require(all(before[k] == after[k] for k in ("containerSlots", "generationCalls", "needleCalls"))
            and all(before["players"][p]["runs"].keys() == after["players"][p]["runs"].keys()
                    for p in (A, B)), "Unsafe input or foreign player caused work")
    atomic(h.root/"cases"/h.family/"negative.json", {"foreign": denial, "invalid": refusal,
           "start": before["gameTick"], "end": after["gameTick"]})


def check_public_result(h, run, source, relay, target, leaves, parent=None):
    view = h.terminal(A, run, 650 if parent is None else 180)
    label = "learn" if parent is None else "replay"
    atomic(h.root/"cases"/h.family/(label+".json"), {"run": run, "view": view})
    marker = view["marker"]
    require(marker["outcome"] == ("ADMITTED" if parent is None else "SUCCEEDED")
            and view["routing"]["status"] == ("MISSING_IMPLEMENTATION" if parent is None else "RESOLVED"),
            "Procedure failed " + view["description"])
    ident = marker["artifactSha256"]
    require((parent is None and marker["modelCalls"] > 0) or
            (ident == parent and marker["modelCalls"] == 0), "Unexpected procedure identity or inference")
    require(run not in h.snapshot()["players"][B]["runs"], "Private run leaked")
    job = view["responsibility"]
    attempt, = job["attempts"]
    execution, = attempt["executions"]
    rows = view["resourceReceipts"]
    require(job["state"] == "SUCCEEDED" and attempt["credited"] == 2 and not attempt["uncertain"]
            and not job["children"] and not job["dependencies"]
            and {p["sha256"] for p in execution["pinned"]} == leaves | {ident}, "Unexpected job or pins")
    require([r["stage"] for r in rows] == ["WITHDRAW", "CRAFT", "DEPOSIT"] * 2
            and [r["quantity"] for r in rows] == [1, 4, 4, 2, 4, 4]
            and len({r["operationId"] for r in rows}) == 6 and len({r["receiptId"] for r in rows}) == 6
            and all(r["actor"]["entityId"] == h.entities[A] and r["origin"]["principal"]["id"] == h.players[A]
                    and r["runId"] == execution["runId"] for r in rows), "Unattributed transformation")
    require(h.menu_count(A, source, LOG) == 0 and h.menu_count(A, relay, PLANK) == 2
            and h.menu_count(A, target, STICK) == 4, "Unexpected public result or surplus")
    return ident


def public_regression(h):
    """Two matched public lanes. Never used as a generalized result."""
    previous = h.profile == "ek01-public-base"
    require(h.seed is None and not (h.root/"server/game").exists(), "Fresh installation required")
    (h.root/"ek-custody").touch()
    require(h.topology == "compose", "W01 uses the grouped Docker installation")
    (h.root/"ek-trace").touch()
    h.env["EK_INFERENCE_PORT"] = "11435"
    monitor = ObservationServer(h.root/"cases"/h.family/"calls.jsonl")
    try:
        monitor.start()
        provider(h)
        traffic(h, "before", family=h.family)
        h.fresh(two=True)
        check_identity(h)
        world = h.root/"server/game/world"
        require(inventory(world)["count"] == 0, "Fresh world contained methods")
        arrange(h)
        h.enroll()
        h.enroll(B, "Mira")
        require("inference=false" in h.command(A, "/aivillage kernel catalog", "catalog="), "Default changed")
        h.command(A, "/aivillage kernel inference true", "admission=true")
        h.console(["deop PlayerA", "deop PlayerB"], lifecycle=True)
        ordinary(h)
        h.actions_active = True
        for log, target in zip(LOGS, (LEAF_SOURCE, SUPPLY, REUSE_SOURCE), strict=True):
            supply(h, log, target)
        h.walk(B, ARENA["gateB"])
        h.walk(A, ARENA["gateA"])
        h.release_gate()
        planks = learn_leaf(h, "make-planks", LEAF_SOURCE, LEAF_RELAY, LOG, 1, PLANK, 4)
        sticks = learn_leaf(h, "make-sticks", LEAF_RELAY, LEAF_FINAL, PLANK, 2, STICK, 4)
        leaves = {planks, sticks}
        before = inventory(world)
        require(len(leaves) == 2 and set(before["bodies"]) == leaves, "Expected two leaves and no parent")
        atomic(h.root/"cases"/h.family/"before.json", before)
        require(h.menu_count(A, SUPPLY, LOG) == 1 and h.menu_count(A, RELAY, PLANK) == 0
                and h.menu_count(A, FINAL, STICK) == 0, "Bad starting stores")
        if previous:
            try:
                public_example(h)
            except AssertionError as failure:
                if str(failure) != "The ordinary player has no bounded procedure command":
                    raise
                h.screenshot(A, "public-predecessor-refusal", chat=True)
                shutdown(h)
                traffic(h, "leaves", True, family=h.family)
                require(inventory(world) == before, "Predecessor created a method")
                return {"case": "public", "baseline": "observed failure", "leaves": sorted(leaves),
                        "failure": str(failure)}
            raise AssertionError("Unexpected predecessor result")
        start = len(monitor.chats)
        controls(h)
        require(len(monitor.chats) == start, "A refusal reached the generation service")
        run = public_example(h)
        parent = check_public_result(h, run, SUPPLY, RELAY, FINAL, leaves)
        shutdown(h)
        transport = traffic(h, "admission", True, family=h.family)
        require(len(monitor.chats) == transport["requests"], "Service log disagrees with request capture")
        acquired = h.root/"stopped/public"
        acquired.parent.mkdir(parents=True)
        world.rename(acquired)
        after = inventory(acquired)
        require(set(after["bodies"]) == leaves | {parent}
                and set(after["bodies"][parent]["closure"]) == leaves | {parent}, "Saved dependency mismatch")
        atomic(h.root/"cases"/h.family/"after.json", after)
        proposals = monitor.chats[start:]
        require(1 <= len(proposals) <= 2, "Missing or excess provider calls")
        saved = acquired/"data/cognitivecraft/skills/v1/bodies"/(parent+".json")
        proof = link(proposals[-1], json.loads(saved.read_bytes())["ir"], leaves)
        atomic(h.root/"cases"/h.family/"edges.json", proof)
        stop_service(h)
        monitor.stop()
        restart(h, acquired, "public", True)
        require(h.menu_count(A, REUSE_SOURCE, LOG) == 1 and h.menu_count(A, REUSE_RELAY, PLANK) == 0
                and h.menu_count(A, REUSE_FINAL, STICK) == 0, "Bad replay stores")
        replay = run_id(h, request(h.citizens[A], REUSE_SOURCE, ("stick", REUSE_FINAL),
                                   ("oak_planks", REUSE_RELAY)))
        check_public_result(h, replay, REUSE_SOURCE, REUSE_RELAY, REUSE_FINAL, leaves, parent)
        no_research(h)
        shutdown(h)
        traffic(h, "replay", family=h.family)
        require(inventory(world) == after, "Rebinding changed the saved program")
        return {"case": "public", "leaves": sorted(leaves), "parent": parent, "trial": run, "reuse": replay}
    finally:
        monitor.stop()
