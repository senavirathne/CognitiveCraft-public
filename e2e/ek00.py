"""EK00 first harvest via ordinary, connected survival players."""
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import urllib.request

from fixtures import ARENA
from ek_evidence import inventory, reconcile
from runtime import digest
from suite import UUID_PATTERN, atomic, completed_jsonl, delivery, player_inventory, read, require

A, B = "PlayerA", "PlayerB"
WHEAT, SEED, MEAL = "minecraft:wheat", "minecraft:wheat_seeds", "minecraft:bone_meal"
MODEL = "qwen3:4b-instruct-2507-q4_K_M"
MODEL_DIGEST = "0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0"
CHEST = ARENA["destination"]
FRESH, REPLAY = [6,201,6], [6,201,12]


def service(operation, **body):
    request = urllib.request.Request("http://127.0.0.1:11434/api/" + operation,
            data=json.dumps(body).encode() if body else None, headers={"Content-Type": "application/json"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=120) as response:
        return json.load(response)


def available():
    try:
        return service("version")
    except OSError:
        return None


def provider(h):
    h.env["COGNITIVECRAFT_OLLAMA_MODEL"] = MODEL
    if h.topology == "compose":
        h.compose("--profile", "ai", "up", "-d", "ollama")
        h.pull_generation_model()
    else:
        # Process-only diagnosis uses a separately owned local service.
        require(not available(), "The diagnostic must own its inference endpoint")
        with (h.root/"provider.log").open("wb") as log:
            h.ek_service = subprocess.Popen([os.environ["EK_OLLAMA"], "serve"],
                    env={**os.environ, "OLLAMA_HOST":"127.0.0.1:11434", "OLLAMA_NUM_PARALLEL":"1"},
                    stdout=log, stderr=subprocess.STDOUT)
    require(h.wait(available, "Pinned local inference service")["version"] == "0.12.10", "Service changed")
    tags = service("tags")
    require(any(m["name"] == MODEL and m["digest"] == MODEL_DIGEST for m in tags["models"]),
            "Unexpected local generation asset")
    require(service("generate", model=MODEL, stream=False, keep_alive="30m")["done"], "Prewarm failed")
    h.event("provider-ready", {"tags":tags, "loaded":service("ps")})


def key(pos):
    return ",".join(map(str, pos))


def ordinary(h):
    def commands():
        trees = {p: sorted(h.client_snapshot(p)["tree"]["kernel"]) for p in (A, B)}
        return trees if all("harvest" in t and not {"inference", "enroll"}.intersection(t)
                            for t in trees.values()) else None

    trees = h.wait(commands, "Unprivileged command trees")
    require(read(h.root / "server/game/ops.json") == [], "Operator still active")
    h.event("ordinary-players", {"trees":trees, "players":h.players})


def select(h, player, item):
    state = h.client_snapshot(player)
    slot = next(s for s in state["slots"] if s["item"] == item and s["playerInventory"])
    require(state["menu"] == 0 and 36 <= slot["slot"] <= 44, "Expected survival hotbar item")
    h.action(player, "hotbar", slot=slot["slot"] - 36)


def take_crop(h, player, pos, item):
    before = player_inventory(h, player, item)
    h.walk(player, pos, reach=2)
    h.action(player, "look", pos=pos)
    h.action(player, "break", pos=pos)
    h.wait(lambda: "minecraft:air" in h.snapshot()["blocks"][key(pos)], "Player broke crop")
    h.walk(player, pos, reach=.55)
    if player_inventory(h, player, item) == before:
        loose = [d for d in h.snapshot()["drops"] if d["item"] == item]
        if len(loose) == 1:
            h.walk(player, [math.floor(v) for v in loose[0]["pos"]], reach=.6)
    h.wait(lambda: player_inventory(h, player, item) == before + 1, "Native crop pickup")


def prefill(h):
    take_crop(h, B, [7,201,12], WHEAT)
    h.walk(B, CHEST)
    h.action(B, "open", pos=CHEST)
    menu = h.wait(lambda: (s if (s := h.client_snapshot(B))["menu"] > 0 else None), "Donor menu")
    slot = next(s for s in menu["slots"] if s["playerInventory"] and s["item"] == WHEAT)
    require(slot["count"] == 1 and h.container(CHEST) == 0, "Expected exactly one donor wheat")
    h.action(B, "menu-click", slot=slot["slot"], quick=True)
    h.wait(lambda: h.container(CHEST) == 1 and player_inventory(h, B, WHEAT) == 0, "Player B prefill")
    h.action(B, "close-menu")
    require(h.menu_count(A, CHEST) == 1, "Owner did not see prefill")
    h.walk(B, ARENA["gateB"])


def grow(h, pos, first):
    # Each immature donor drops one seed. Each full composter dispenses
    # one fertilizer. No item, count or age is supplied by the driver.
    take_crop(h, A, pos, SEED)
    select(h, A, SEED)
    soil = [pos[0], pos[1]-1, pos[2]]
    h.action(A, "look", pos=soil)
    h.action(A, "use", pos=soil)
    state = h.wait(lambda: (s if "age=0" in (s := h.snapshot())["blocks"][key(pos)] else None),
                   "Player planted the seed")
    stages = [{"state":state["blocks"][key(pos)], "gameTick":state["gameTick"]}]
    for x in range(first, first+8, 2):
        composter = [x,201,14]
        h.walk(A, [x,201,13], reach=.28)
        before = player_inventory(h, A, MEAL)
        h.action(A, "look", pos=composter)
        h.action(A, "use", pos=composter)
        h.wait(lambda: "level=0" in h.snapshot()["blocks"][key(composter)], "Composter emptied")
        h.wait(lambda: player_inventory(h, A, MEAL) == before+1, "Player collected bone meal", 6)
        # Remove the job site in survival before either villager can take up farming.
        h.action(A, "break", pos=composter)
        h.wait(lambda: "minecraft:air" in h.snapshot()["blocks"][key(composter)], "Player removed job site")
    h.walk(A, pos, reach=2.1)
    select(h, A, MEAL)
    h.action(A, "look", pos=pos)
    for _ in range(4):
        old = stages[-1]["state"]
        if "age=7" in old:
            break
        before = player_inventory(h, A, MEAL)
        h.action(A, "use", pos=pos)
        state = h.wait(lambda: (s if (s := h.snapshot())["blocks"][key(pos)] != old
                               and player_inventory(h, A, MEAL) == before-1 else None), "Fertilized crop")
        stages.append({"state":state["blocks"][key(pos)], "gameTick":state["gameTick"]})
    require("age=7" in stages[-1]["state"] and all("age=7" in h.client_snapshot(p)["blocks"][key(pos)]
            for p in (A,B)), "No synchronized mature plant")
    h.screenshot(A, "grown-" + key(pos))
    h.event("player-grown", {"player":h.players[A], "plot":pos, "stages":stages})


def storage_acl(h):
    prefix = "/aivillage kernel storage "
    h.walk(A, CHEST, reach=2)
    h.action(A, "look", pos=CHEST)
    h.quiet(10)
    offer = h.command(A, prefix+"register chest output Harvest", r"^Storage selection=.*type=chest")
    token = re.search("selection=(" + UUID_PATTERN + ")", offer).group(1)
    reply = h.command(A, prefix+"confirm "+token, r"^Storage registered=.*state=VERIFIED_LIVE")
    storage = re.search("registered=(" + UUID_PATTERN + ")", reply).group(1)
    h.command(A, prefix+f"share {storage} inspect player {h.players[B]}", "^Storage GRANT="+storage)
    h.command(A, prefix+f"share {storage} deposit player {h.players[B]}", "^Storage GRANT="+storage)
    return storage


def stop_service(h):
    if h.topology == "compose":
        h.compose("stop", "ollama")
        require(not h.compose("ps", "--status", "running", "-q", "ollama").stdout.strip(), "Server still running")
    else:
        h.ek_service.terminate()
        h.ek_service.wait(timeout=30)
    require(not available(), "Inference endpoint still reachable")


def check_identity(h):
    expected = read(h.root / "metadata.json")["releaseSha256"]
    witnessed = {}
    for name in ("server", "clients/"+A, "clients/"+B):
        info = read(h.root/name/"process.json")
        installed = h.root/name/"game/mods/ai-villages-0.1.0.jar"
        require(digest(installed) == expected == info["releaseSha256"], "Runtime JAR changed")
        witnessed[name] = {"start":info["start"], "pid":info["pid"], "mods":info["mods"]}
    require(all(h.snapshot()["players"][p]["uuid"] == h.players[p] for p in (A,B)), "Login mismatch")
    h.event("installed", witnessed)


def negative(h):
    request = f"/aivillage kernel harvest {h.citizens[A]} 1 " + " ".join(map(str,FRESH*2+CHEST))
    before = h.snapshot()
    reply = h.command(B, request, "another principal")
    run = h.submit(amount=1,source=[4,201,10]*2)
    blocked = h.terminal(A,run)
    after = h.snapshot()
    require(blocked["routing"]["status"] == "BLOCKED" and blocked["marker"]["reason"] == "RESOURCE_MISSING"
            and blocked["marker"]["effects"] == 0 and not blocked["receipts"], "Incorrect immature-crop outcome")
    require(all(before["players"][B][k] == after["players"][B][k] for k in ("runs","jobs")),
            "Foreign request created work")
    require(all(before[k] == after[k] for k in ("blocks","containerSlots","generationCalls","needleCalls"))
            and h.container(CHEST) == 1, "Refusal changed stock or attempted research")
    atomic(h.root/"cases/W00-LIVE/refusals.json", {"foreign":reply, "immature":blocked,
            "beforeTick":before["gameTick"], "afterTick":after["gameTick"]})


def harvest(h, player, pos, lane, artifact=None):
    before = h.snapshot()
    require(h.menu_count(player, CHEST) == (1 if artifact is None else 2), "Prefill mismatch")
    offset = len(h.events(player))
    result = delivery(h, player, 1, pos*2, CHEST, acquisition=artifact is None)
    after = h.snapshot()
    view = after["players"][player]["runs"][result["run"]]
    require(view["routing"]["status"] == ("MISSING_IMPLEMENTATION" if artifact is None else "RESOLVED"),
            "Wrong resolution path")
    require(result["artifact"] and (artifact is None or artifact == result["artifact"]), "Wrong admitted identity")
    rows = [row for row in completed_jsonl(h.root/"server/custody.jsonl")
            if before["time"] <= row["time"] <= after["time"]]
    evidence = reconcile(rows, h.events(player)[offset:], actor=h.entities[player],
                         principals=h.players.values(), source=pos, destination=CHEST)
    record = {"delivery":result, "native":evidence, "view":view,
              "beforeTick":before["gameTick"], "afterTick":after["gameTick"]}
    atomic(h.root/"cases/W00-LIVE"/(lane+".json"),record)
    return result


def shutdown(h):
    for component in (B,A,"server"):
        h.stop(component)
    require(not h.booted, "Previous JVM still running")


def restart(h, source, lane, enable):
    world = h.root/"server/game/world"
    require(not h.booted and not world.exists(), "Restart requires a clean, stopped installation")
    shutil.copytree(source,world)
    for component in ("server",A,B):
        h.start(component)
    check_identity(h)
    for p in (A,B):
        require(h.citizens[p] in h.command(p,"/aivillage kernel citizens","citizens="), "Lost citizen")
    if enable:
        h.console(["op PlayerA"], lifecycle=True)
        h.wait(lambda: "inference" in h.client_snapshot(A)["tree"]["kernel"], "Administrator setup")
        h.command(A,"/aivillage kernel inference true","admission=true")
        h.console(["deop PlayerA"], lifecycle=True)
    ordinary(h)
    catalog = h.command(A, "/aivillage kernel catalog", "catalog=")
    require("inference="+str(enable).lower() in catalog, "Unexpected inference gate on "+lane)


def run(h):
    h.env["COGNITIVECRAFT_STORAGE_REGISTRATION"] = "true"
    h.env["EK_STORAGE_REGISTRATION"] = "true"
    h.fresh(two=True)
    check_identity(h)
    world = h.root/"server/game/world"
    baseline = inventory(world)
    require(baseline["count"] == 0, "Preloaded fresh world")
    atomic(h.root/"cases/W00-LIVE/baseline.json",baseline)
    h.enroll()
    h.enroll(B, "Mira")
    catalog = h.command(A, "/aivillage kernel catalog", "catalog=")
    require("catalog=[]" in catalog and "inference=false" in catalog, "Preloaded world")
    h.command(A, "/aivillage kernel inference true", "admission=true")
    h.console(["deop PlayerA", "deop PlayerB"], lifecycle=True)
    ordinary(h)
    h.actions_active = True
    prefill(h)
    storage = storage_acl(h)
    grow(h, FRESH, 1)
    grow(h, REPLAY, 9)
    h.walk(A, ARENA["gateA"])
    h.release_gate()
    negative(h)
    acquisition = harvest(h, A, FRESH, "acquisition")
    artifact = acquisition["artifact"]
    shutdown(h)
    base = h.root/"stopped/acquired"
    base.parent.mkdir()
    world.rename(base)
    admitted = inventory(base)
    require(admitted["count"] == 1 and artifact in admitted["bodies"], "Missing saved admission")
    atomic(h.root/"cases/W00-LIVE/admitted.json",admitted)
    result = {"acquisition":acquisition, "storage":storage, "diagnostic":h.topology != "compose"}
    for lane, player in (("public",B), ("disabled",A), ("unloaded",A), ("stopped",A)):
        if lane == "unloaded":
            require(service("generate",model=MODEL,keep_alive=0,stream=False)["done"], "Unload failed")
            h.wait(lambda: not service("ps")["models"], "Inference service empty")
        if lane == "stopped":
            stop_service(h)
        state = None if lane == "stopped" else service("ps")
        h.event("service-condition", {"lane":lane,"state":state})
        if lane in ("public","disabled"):
            require(any(m["digest"] == MODEL_DIGEST for m in state["models"]), "Model was not resident")
        restart(h,base,lane,lane != "disabled")
        if player == B:
            h.release_gate(B)
        result[lane] = harvest(h,player,REPLAY,lane,artifact)
        require(not any(h.model_calls().values()), "Known work invoked a provider")
        shutdown(h)
        saved = base.parent/lane
        world.rename(saved)
        require(inventory(saved) == admitted, "Reload changed admitted bodies, provenance or pins")
    return result


def scenario(h):
    require(h.seed is None and not (h.root/"server/game").exists(), "Fresh empty world required")
    (h.root/"ek-custody").touch()
    if h.topology == "compose":
        (h.root/"ek-trace").touch()
    try:
        provider(h)
        return run(h)
    finally:
        process = getattr(h,"ek_service",None)
        if process is not None and process.poll() is None:
            stop_service(h)
