"""W01 player requests. The two requested outputs are roles, never method IDs."""
from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
import sys
import re

from ek00 import (A, B, MODEL_DIGEST, ordinary, check_identity, key, no_research, provider, restart,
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


TABLE = "minecraft:crafting_table"
LEAF_TABLE = [2, 201, 9]
# The whole eligible population is prepared before the reviewer's process runs.
SOURCES = [[x, 201, 12] for x in (2, 12)]
DESTINATIONS = [[4, 201, 12], [9, 201, 10], [9, 201, 12], [14, 201, 12], [14, 201, 9], [16, 201, 12]]
BLIND_LOGS = [[x, 201, 5] for x in (8, 10, 12, 14)]
REVIEW = Path(__file__).resolve().parent/"ek/review/review.py"


@dataclass(frozen=True)
class Bindings:
    source: list
    left: tuple
    right: tuple

    def text(self, citizen):
        return request(citizen, self.source, self.left, self.right)

    @property
    def roles(self):
        return {"minecraft:"+k:pos for k,pos in (self.left, self.right)}

    @property
    def product(self):
        item, = self.roles.keys() - {PLANK}
        return item

    def stores(self):
        return [self.source, self.left[1], self.right[1]]


PUBLIC = Bindings(SUPPLY, ("stick", FINAL), ("oak_planks", RELAY))
REPLAY = Bindings(REUSE_SOURCE, ("oak_planks", REUSE_RELAY), ("stick", REUSE_FINAL))


def read_assignment(value):
    """Accept only endpoint bindings and outcome names, never code, actor or method choices."""
    def endpoint(pos, allowed):
        return isinstance(pos, list) and all(type(x) is int for x in pos) and pos in allowed

    require(isinstance(value, dict) and set(value) == {"source", "left", "right", "reuse"}
            and isinstance(value["reuse"], dict)
            and set(value["reuse"]) == {"source", "left", "right"}, "Unexpected reviewer envelope")
    first, second = [Bindings(r["source"], r["left"], r["right"]) for r in (value, value["reuse"])]
    for case in (first, second):
        require(endpoint(case.source, SOURCES) and all(isinstance(role, list) and len(role) == 2
                and isinstance(role[0], str) and endpoint(role[1], DESTINATIONS) for role in (case.left, case.right))
                and PLANK in case.roles and len(case.roles) == 2 and case.product in {STICK,TABLE},
                "Unqualified product or endpoint")
    require(len(set(map(tuple, first.stores()+second.stores()))) == 6
            and (first.left[0], first.right[0]) == (second.right[0], second.left[0]),
            "Rebound request must retain products at fresh endpoints in reversed presentation")
    return first, second


def arrange(h, blind):
    """Unoccupied stores and terrain. No inventory grants, drops, scripts or prepared methods."""
    stores = [LEAF_SOURCE, LEAF_RELAY, LEAF_FINAL]
    stores += [LEAF_TABLE, *SOURCES, *DESTINATIONS] if blind else REPLAY.stores()
    logs = BLIND_LOGS if blind else LOGS
    h.console([f"setblock {x} {y} {z} minecraft:chest" for x, y, z in stores] +
              [f"setblock {x} {y} {z} minecraft:oak_log" for x, y, z in logs])
    h.wait(lambda: all("minecraft:oak_log" in h.snapshot()["blocks"][key(p)] for p in logs)
           and all(h.snapshot()["containerSlots"].get(key(p)) == []
                   for p in stores + ([] if blind else PUBLIC.stores())), "Empty stores and harvestable terrain")


def supply(h, pos, target, previous=0):
    """One survival player obtains and moves one real input through the client."""
    require(player_inventory(h, B, LOG) == 0 and h.container(target, LOG) == previous, "Unexpected input stock")
    take_crop(h, B, pos, LOG)
    h.walk(B, target)
    h.action(B, "open", pos=target)
    menu = h.wait(lambda: (s if (s := h.client_snapshot(B))["menu"] > 0 else None), "Opened supply menu")
    stack, = [s for s in menu["slots"] if s["playerInventory"] and s["item"] == LOG]
    require(stack["count"] == 1, "Unexpected harvested quantity")
    h.action(B, "menu-click", slot=stack["slot"], quick=True)
    h.wait(lambda: h.container(target, LOG) == previous + 1 and player_inventory(h, B, LOG) == 0, "Native supply transfer")
    h.action(B, "close-menu")
    require(h.menu_count(A, target, LOG) == previous + 1, "Owner did not see donor's delivery")


def run_id(h, text, player=A):
    answer = h.command(player, text, "run=" + UUID_PATTERN)
    require("accepted=true" in answer, "Player submission refused " + answer)
    return re.search("run=(" + UUID_PATTERN + ")", answer).group(1)


def learn_leaf(h, command, source, target, ingredient, consumed, product, quantity, player=A):
    before = h.container(source, ingredient)
    require(before >= consumed and h.menu_count(A, target, product) == 0, "Invalid leaf preconditions")
    text = " ".join(map(str, ["/aivillage", "kernel", command, h.citizens[player], quantity, *source, *target]))
    run = run_id(h, text, player)
    view = h.terminal(player, run, 650)
    atomic(h.root/"cases"/h.family/(command+".json"), {"run": run, "view": view})
    require(view["routing"]["status"] == "MISSING_IMPLEMENTATION" and view["marker"]["outcome"] == "ADMITTED"
            and view["marker"]["modelCalls"] > 0, "Expected genuine first acquisition of " + command)
    require(h.menu_count(A, source, ingredient) == before - consumed
            and h.menu_count(A, target, product) == quantity, "Leaf physical delta mismatch")
    return view["marker"]["artifactSha256"]


def acquire_leaves(h, blind):
    targets = [LEAF_SOURCE, LEAF_SOURCE, *SOURCES] if blind else [LEAF_SOURCE, SUPPLY, REUSE_SOURCE]
    supplied = []
    for log, target in zip(BLIND_LOGS if blind else LOGS, targets, strict=True):
        supply(h, log, target, supplied.count(target))
        supplied.append(target)
    h.walk(B, ARENA["gateB"])
    h.walk(A, ARENA["gateA"])
    h.release_gate()
    batches = 2 if blind else 1
    refs = {PLANK:learn_leaf(h, "make-planks", LEAF_SOURCE, LEAF_RELAY, LOG, batches, PLANK, batches*4)}
    if blind:
        h.walk(B, ARENA["gateB"])
        h.release_gate(B)
    refs[STICK] = learn_leaf(h, "make-sticks", LEAF_RELAY, LEAF_FINAL, PLANK, 2, STICK, 4, B if blind else A)
    if blind:
        refs[TABLE] = learn_leaf(h, "make-tables", LEAF_RELAY, LEAF_TABLE, PLANK, 4, TABLE, 1, B)
    return refs


def controls(h, case, refs, actor):
    """A denied actor with otherwise usable bindings may not learn about inaccessible methods."""
    before = h.snapshot()
    denial = h.command(B, case.text(h.citizens[A]), "accepted=false reason=AUTHORITY_DENIED")
    invalid = request(h.citizens[A], case.source, ("java.lang.Runtime", case.left[1]), case.right)
    refusal = h.command(A, invalid, "accepted=false reason=REQUEST_INVALID")
    h.quiet(5)
    after = h.snapshot()
    require(all(before[k] == after[k] for k in ("containerSlots", "generationCalls", "needleCalls"))
            and all(before["players"][p]["runs"].keys() == after["players"][p]["runs"].keys()
                    for p in (A, B)), "Unsafe input or foreign player caused work")
    opt = "/aivillage kernel personal-learning " + h.citizens[actor]
    h.command(actor, opt, "permanent")
    h.command(actor, opt + " confirm", "personal-learning=APPLIED")
    catalog = h.command(actor, "/aivillage kernel catalog", "catalog=")
    retained = {refs[PLANK]} if actor == A else set()
    hidden = set(refs.values()) - retained
    require(all(ref not in catalog for ref in hidden) and all(ref in catalog for ref in retained),
            "Catalog disclosed a foreign method or hid a personal grant")
    attempt = run_id(h, case.text(h.citizens[actor]), actor)
    blocked = h.terminal(actor, attempt)
    require(blocked["routing"]["status"] == "BLOCKED" and blocked["marker"]["reason"] == "KNOWLEDGE_REQUIRED"
            and all(ref not in json.dumps(blocked) for ref in hidden)
            and blocked["marker"]["effects"] == blocked["marker"]["modelCalls"] == 0
            and h.snapshot()["containerSlots"] == before["containerSlots"], "Inaccessible leaf was exposed or used")
    atomic(h.root/"cases"/h.family/"negative.json", {"foreign": denial, "invalid": refusal, "personal": blocked,
           "owner":actor, "personalRun":attempt, "catalog":catalog, "start":before["gameTick"], "end":h.snapshot()["gameTick"]})


def menus(h, case, stock, relay, result):
    require(h.menu_count(A, case.source, LOG) == stock
            and h.menu_count(A, case.roles[PLANK], PLANK) == relay
            and h.menu_count(A, case.roles[case.product], case.product) == result,
            "Unexpected inventory at the requested endpoints")


def check_result(h, run, case, leaves, parent=None):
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
    # Compare to the observed yield of the independently exercised leaf, not a proposed count.
    leaf = "make-sticks" if case.product == STICK else "make-tables"
    sample = json.loads((h.root/"cases"/h.family/(leaf+".json")).read_bytes())["view"]["resourceReceipts"]
    inputs, made, delivered = [r["quantity"] for r in sample]
    require([r["stage"] for r in rows] == ["WITHDRAW", "CRAFT", "DEPOSIT"] * 2
            and [r["quantity"] for r in rows] == [1, 4, 4, inputs, made, delivered]
            and len({r["operationId"] for r in rows}) == 6 and len({r["receiptId"] for r in rows}) == 6
            and all(r["actor"]["entityId"] == h.entities[A] and r["origin"]["principal"]["id"] == h.players[A]
                    and r["runId"] == execution["runId"] for r in rows), "Unattributed transformation")
    menus(h, case, 0, 4-inputs, delivered)
    return ident


def predecessor(h, world, before):
    try:
        public_example(h)
    except AssertionError as failure:
        if str(failure) != "The ordinary player has no bounded procedure command":
            raise
        h.screenshot(A, "public-predecessor-refusal", chat=True)
        shutdown(h)
        traffic(h, "leaves", True, family=h.family)
        require(inventory(world) == before, "Predecessor created a method")
        return {"case":"public", "baseline":"observed failure", "leaves":sorted(before["bodies"]),
                "failure":str(failure)}
    raise AssertionError("Unexpected predecessor result")


def draw(h, monitor, world, before, refs):
    """Commit the stopped, legitimately acquired inventory before the reviewer's separate draw."""
    shutdown(h)
    observed = traffic(h, "leaves", True, family=h.family)
    require(len(monitor.chats) == observed["requests"], "Unmatched leaf requests")
    eligible = h.root/"stopped/eligible"
    eligible.parent.mkdir(parents=True)
    world.rename(eligible)
    require(inventory(eligible) == before, "Admission history changed during shutdown")
    atomic(h.root/"review-input.json", {"sources":SOURCES, "destinations":DESTINATIONS, "players":h.players,
           "citizens":h.citizens, "entities":h.entities, "asset":MODEL_DIGEST})
    assignment = subprocess.check_output([sys.executable, str(REVIEW), "draw", str(h.root)], text=True)
    case, replay = read_assignment(json.loads(assignment))
    restart(h, eligible, "foreign", True)
    menus(h, case, 1, 0, 0)
    controls(h, case, refs, A)
    no_research(h)
    shutdown(h)
    traffic(h, "foreign", family=h.family)
    foreign = eligible.parent/"foreign"
    world.rename(foreign)
    require(inventory(foreign) == before == inventory(eligible), "Refusal changed the acquired programs")
    restart(h, eligible, "admission", True)
    return case, replay


def procedure_scenario(h):
    from ek02 import public_probe
    public_pair = h.profile in {"ek02-public-base", "ek01-public"}
    if public_pair:
        h.env["EK_CONVERSATION"] = "true"
    previous, blind = h.profile == "ek01-public-base", h.profile == "ek01-blind"
    require(h.seed is None and not (h.root/"server/game").exists(), "Fresh installation required")
    require(h.topology == "compose", "W01 uses the grouped Docker installation")
    (h.root/"ek-custody").touch()
    (h.root/"ek-trace").touch()
    h.env["EK_INFERENCE_PORT"] = "11435"
    atomic(h.root/"ek-observe-recipes.json", [PLANK, STICK, TABLE] if blind else [PLANK, STICK])
    directory = h.root/"cases"/h.family
    monitor = ObservationServer(directory/"calls.jsonl")
    try:
        monitor.start()
        provider(h)
        traffic(h, "before", family=h.family)
        h.fresh(two=True)
        check_identity(h)
        world = h.root/"server/game/world"
        initial = inventory(world)
        atomic(directory/"initial.json", initial)
        require(initial["count"] == 0, "Fresh world contained methods")
        arrange(h, blind)
        h.enroll()
        h.enroll(B, "Mira")
        require("inference=false" in h.command(A, "/aivillage kernel catalog", "catalog="), "Default changed")
        h.command(A, "/aivillage kernel inference true", "admission=true")
        h.console(["deop PlayerA", "deop PlayerB"], lifecycle=True)
        ordinary(h)
        h.actions_active = True
        refs = acquire_leaves(h, blind)
        before = inventory(world)
        require(len(refs) == before["count"] and set(before["bodies"]) == set(refs.values()),
                "Expected only the acquired leaves and no parent")
        atomic(directory/"before.json", before)
        if previous:
            menus(h, PUBLIC, 1, 0, 0)
            return predecessor(h, world, before)
        start = len(monitor.chats)
        if blind:
            case, replay = draw(h, monitor, world, before, refs)
        else:
            case, replay = PUBLIC, REPLAY
            controls(h, case, refs, B)
        menus(h, case, 1, 0, 0)
        catalog = h.command(A, "/aivillage kernel catalog", "catalog=")
        require(all(ref in catalog for ref in refs.values()), "An eligible leaf was not visible to the owner")
        require(len(monitor.chats) == start, "A refusal reached the generation service")
        leaves = {refs[item] for item in case.roles}
        if blind:
            text = case.text(h.citizens[A])
            run = run_id(h, text)
            atomic(directory/"request.json", {"request":text, "run":run, "catalog":catalog})
        else:
            if public_pair:
                public_probe(h)
            run = public_example(h)
        parent = check_result(h, run, case, leaves)
        recipes = h.snapshot()["installedRecipes"]
        shutdown(h)
        transport = traffic(h, "admission", True, family=h.family)
        require(len(monitor.chats) - (start if blind else 0) == transport["requests"],
                "Service log disagrees with request capture")
        acquired = h.root/"stopped"/("blind" if blind else "public")
        acquired.parent.mkdir(parents=True, exist_ok=True)
        world.rename(acquired)
        after = inventory(acquired)
        require(set(after["bodies"]) == set(refs.values()) | {parent}
                and set(after["bodies"][parent]["closure"]) == leaves | {parent}, "Saved dependency mismatch")
        atomic(directory/"after.json", after)
        proposals = monitor.chats[start:]
        require(1 <= len(proposals) <= 2, "Missing or excess provider calls")
        saved = acquired/"data/cognitivecraft/skills/v1/bodies"/(parent+".json")
        proof = link(proposals[-1], json.loads(saved.read_bytes())["ir"], leaves)
        proof["trial"] = gateway_trace(h, "learn", proof["selected"])
        atomic(directory/"edges.json", proof)
        service_id = h.compose("--profile", "ai", "ps", "-q", "ollama").stdout.strip()
        stop_service(h)
        info, = json.loads(subprocess.check_output(["docker", "inspect", service_id]))
        h.event("provider-stopped", {"id":info["Id"], "running":info["State"]["Running"],
                                    "exitCode":info["State"]["ExitCode"]})
        require(not info["State"]["Running"], "Provider still running")
        monitor.stop()
        incompatible(h, acquired, recipes, after, replay)
        restart(h, acquired, "reuse", True)
        require(h.snapshot()["installedRecipes"] == recipes, "Original runtime was not restored")
        menus(h, replay, 1, 0, 0)
        if public_pair:
            public_probe(h, parent)
        reuse = run_id(h, replay.text(h.citizens[A]))
        check_result(h, reuse, replay, leaves, parent)
        before_shortage = h.snapshot()
        shortage = run_id(h, replay.text(h.citizens[A]))
        blocked = h.terminal(A, shortage)
        require(blocked["routing"]["status"] == "BLOCKED" and blocked["marker"]["reason"] == "RESOURCE_MISSING"
                and blocked["marker"]["effects"] == blocked["marker"]["modelCalls"] == 0
                and h.snapshot()["containerSlots"] == before_shortage["containerSlots"], "Missing input produced work")
        atomic(directory/"shortage.json", blocked)
        no_research(h)
        shutdown(h)
        traffic(h, "replay", family=h.family)
        proof["reuse"] = gateway_trace(h, "replay", proof["selected"])
        atomic(directory/"edges.json", proof)
        require(inventory(world) == after, "Rebinding changed the saved program")
        return {"case":"blind" if blind else "public", "leaves":sorted(leaves), "parent":parent,
                "trial":run, "reuse":reuse}
    finally:
        monitor.stop()


def gateway_trace(h, label, expected):
    """Corroborate the loaded graph with the exact child used by the physical writer."""
    record = json.loads((h.root/"cases"/h.family/(label+".json")).read_bytes())
    rows = record["view"]["resourceReceipts"]
    trial = rows[0]["runId"]
    pattern = r"PROCEDURE_EFFECT run=" + re.escape(trial) + (
        r" method=([a-f0-9]{64}) receipt=([a-f0-9-]{36}) stage=([A-Z]+) tick=(\d+)")
    trace = re.findall(pattern, h.server_log())
    require(len(trace) == len(rows) == 6, "Missing or duplicate physical calls")
    ticks = [int(tick) for _, _, _, tick in trace]
    require(ticks == sorted(ticks), "Physical calls went backwards in time")
    for i, (method, receipt, stage, _) in enumerate(trace):
        require(rows[i]["runId"] == trial and method == expected[i // 3]
                and receipt == rows[i]["receiptId"] and stage == rows[i]["stage"],
                "Actual gateway use differs from the proposed child")
    return {"run":trial, "effects":trace}


def changed_pack(world, installed, product=STICK):
    """Change only a native recipe on a stopped disposable copy, using the installed codec output."""
    import copy
    pack = world/"datapacks/ek-compatibility"
    require(not pack.exists(), "Unexpected prior recipe challenge")
    require(product in {STICK, TABLE}, "Unknown installed recipe")
    variant = copy.deepcopy(installed[product])
    require(variant["result"]["id"] == product and variant["result"].get("count", 1) == (4 if product == STICK else 1),
            "Incorrect installed recipe")
    variant["result"]["count"] = 3 if product == STICK else 2
    atomic(pack/"pack.mcmeta", {"pack":installed["pack"]})
    atomic(pack/"data/minecraft/recipe"/(product.removeprefix("minecraft:")+".json"), variant)


def incompatible(h, source, original, admitted, case):
    restart(h, source, "changed", True, prepare_copy=lambda world: changed_pack(world, original, case.product))
    before = h.snapshot()
    observed = before["installedRecipes"]
    require("file/ek-compatibility" in observed["selected"] and observed[PLANK] == original[PLANK]
            and observed[case.product]["result"]["count"] == (3 if case.product == STICK else 2),
            "Native recipe change was not actually loaded")
    if h.profile == "ek01-public":
        from ek02 import discover
        row = discover(h, A, "Ada")
        require(not any(label.startswith("oak_planks-stick-") for label in row["suggestions"])
                and "oak_planks-stick-" not in row["reply"], "Incompatible procedure offered")
        atomic(h.root/"cases/W02-PUBLIC/incompatible.json", row)
    menus(h, case, 1, 0, 0)
    run = run_id(h, case.text(h.citizens[A]))
    view = h.terminal(A, run)
    atomic(h.root/"cases"/h.family/"incompatible.json", {"before":original, "changed":observed, "view":view})
    require(view["routing"]["status"] == "INCOMPATIBLE"
            and view["marker"]["reason"] == "DEPENDENCY_INCOMPATIBLE"
            and view["marker"]["effects"] == view["marker"]["modelCalls"] == 0
            and not view.get("resourceReceipts") and before["containerSlots"] == h.snapshot()["containerSlots"],
            "Changed recipe was dispatched, regenerated or misclassified")
    no_research(h)
    h.screenshot(A, "recipe-incompatible", chat=True)
    shutdown(h)
    traffic(h, "changed", family=h.family)
    copy = h.root/"stopped/changed"
    (h.root/"server/game/world").rename(copy)
    require(inventory(copy) == admitted == inventory(source), "Compatibility check modified admission history")
