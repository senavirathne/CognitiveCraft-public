"""W04. Reuse the original admitted axe in a stopped world, with two ordinary players."""
import json
import re
import shutil
from zipfile import ZipFile

from ek00 import A, B, check_identity, ordinary
from ek03 import TERMINAL, actor
from runtime import digest
from suite import UUID_PATTERN, atomic, read, require

ARCHIVE = "96cd126d4a98c24f5bc862716fcb6f1195a4d918cc67339d6f0f9d0343187f10"
SOURCE, DEST, TABLE = [70, 208, 69], [76, 208, 69], [72, 208, 69]
AXE = "minecraft:wooden_axe"


def separate_companion(h, companion):
    # Blocks can be visible before the entities in their chunk. Wait for
    # the second resident, then confirm its position before the twins fork.
    require(companion != h.entities[A], "Expected a distinct idle resident")

    def resident():
        return next((v for v in h.snapshot()["actors"] if v["uuid"] == companion), None)

    other = h.wait(resident, "Original second resident loaded")
    require(other["alive"] and not other["noAI"] and not other["controlled"]
            and not other["inventory"], "Second resident is not idle")
    h.console([f"tp {companion} 81.5 208 64.5"])

    def across_divider():
        current = resident()
        if not current:
            return False
        x, y, z = current["pos"]
        return 75 <= x < 85 and 208 <= y < 210 and 63 <= z < 65

    h.wait(across_divider, "Idle resident visible behind the north glass divider")


def load_world(h):
    require(digest(h.seed) == ARCHIVE, "Changed EK03 I00 archive")
    with ZipFile(h.seed) as z:
        seed = json.loads(z.read("seed/walkthrough-seed.json"))
        (h.root/"assessment-language.json").write_bytes(z.read("seed/assessment-language.json"))
        h.citizens[A], h.entities[A] = seed["subjects"][0]
        world = h.root/"server/game/world"
        for row in seed["worldHashes"]:
            path = world/row["path"]
            require(path.resolve().is_relative_to(world), "Invalid seed path")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(z.read("seed/server/game/world/"+row["path"]))
    require(h.world_hashes() == seed["worldHashes"], "Saved world changed")
    atomic(h.root/"seed.json", seed)
    atomic(h.root/"observation-area.json", dict(minX=63, footY=208, minZ=62, maxX=85, maxZ=79))
    for name in ("ek-custody", "ek-trace", "ek-movement", "ek-progress"):
        (h.root/name).touch()
    h.env["EK_ACTIVITY"] = "true"
    h.start("server")
    # Build the divider before the first player loads the citizen. Do not
    # teleport the worker, change its AI, or keep any fixture ticket in play.
    h.console(["forceload add 63 62 85 79"])
    h.wait(lambda: "74,208,74" in h.snapshot()["blocks"], "Load the original arena")
    h.console(["fill 63 207 62 85 207 79 stone", "fill 63 208 62 85 210 62 glass",
               "fill 63 208 79 85 210 79 glass", "fill 63 208 63 63 210 78 glass",
               "fill 85 208 63 85 210 78 glass", "fill 74 208 63 74 210 78 stone",
               "fill 75 208 65 84 210 65 glass", "fill 75 208 74 84 210 74 glass"])
    h.start(A)
    # Save the original inventory, deposit verification and actor. No actor pose is set here.
    original = seed["acquisitionDeposit"]
    def verified():
        path = world/"data/cognitivecraft/deposit-evidence/v1/state.jsonl"
        return any(e["intent"] == original["intent"] and e["result"] == original["result"]
                   and (e.get("verification") or {}).get("outcome") == "SAVED_COMPLETE"
                   for e in map(json.loads, path.read_text().splitlines()[1:]))
    h.wait(verified, "Previous oak acquisition is settled")
    separate_companion(h, seed["subjects"][1][1])
    h.console(["forceload remove 63 62 85 79", "setblock 76 208 69 chest",
               "setblock 72 208 69 crafting_table", "tp PlayerA 68.5 208 69.5"])
    h.start(B)
    h.console(["gamemode survival PlayerA", "gamemode survival PlayerB",
               "tp PlayerB 76.5 208 67.5", "deop PlayerA", "deop PlayerB"])
    ordinary(h)
    check_identity(h)
    h.quiet(20)
    require(not actor(h, h.snapshot())["noAI"], "No natural navigation")
    h.save_checkpoint()


def run(h, name):
    ordinary(h)
    check_identity(h)
    h.quiet(10)
    h.menu_count(A, SOURCE, "minecraft:oak_planks")
    h.menu_count(B, DEST, AXE)
    if name == "detour":
        h.console(["fill 74 208 77 74 210 78 air", "fill 75 208 74 76 210 74 air"])
        h.wait(lambda: "minecraft:air" in h.snapshot()["blocks"]["74,208,77"], "Open path")
    h.actions_active = True
    before = h.snapshot()
    worker = actor(h, before)
    require(worker["pos"][0] >= 75, "Worker must still approach the source from beyond the wall")
    require(worker["alive"] and not worker["noAI"] and not worker["inventory"], "Worker unavailable")
    text = f"/aivillage kernel production-activity {h.citizens[A]} wooden-axe 1 70 208 69 76 208 69 72 208 69"
    reply = h.command(A, text, "activity=|[Uu]navailable|[Dd]enied")
    require("accepted=true" in reply, reply)
    root = re.search("activity=("+UUID_PATTERN+")", reply)[1]
    evidence = dict(case=name, actor=worker, citizen=h.citizens[A], begin=before["time"], tick=before["gameTick"],
                    stock=before["containerSlots"], root=root, request=text)
    path = h.root/"cases"/h.family/(name+".json")
    atomic(path, evidence)
    def terminal():
        row = h.job_view(A, root)
        if row and (row["state"] in TERMINAL or row["attempts"] and row["attempts"][-1].get("terminal")
                    and row["attempts"][-1]["terminal"]["status"] != "SUCCEEDED"):
            return row
    result = h.wait(terminal, "Original production attempt reached its disposition", 135)
    evidence.update(observed=result, stopped=h.snapshot()["time"], players=h.players)
    atomic(path, evidence)
    if name == "blocked":
        require(result["state"] == "WAITING", str(result.get("state")))
        h.command(A, "/aivillage kernel activity "+root, "activity="+root)
        h.save_checkpoint()
        h.stop("server")
        shutil.copytree(h.root/"server/game/world", h.root/"waiting/world")
        h.start("server")
        for player in (A, B):
            h.start(player)
        ordinary(h)
        check_identity(h)
        restored = h.wait(lambda: h.job_view(A, root), "Original waiting request recovered")
        evidence.update(recovered=restored, recovery=h.snapshot()["time"])
        atomic(path, evidence)
        require(restored["state"] == "WAITING", "Changed waiting job on restart")
    if result["state"] not in TERMINAL:
        h.cancel_job(A, root)
        h.wait(lambda: h.job_view(A, root)["state"] in TERMINAL, "Cancelled original job")
    h.quiet(20)
    evidence.update(job=h.job_view(A, root), end=h.snapshot()["time"], after=h.snapshot()["containerSlots"])
    atomic(path, evidence)
    h.menu_count(A, SOURCE, "minecraft:oak_planks")
    h.menu_count(B, DEST, AXE)
    h.command(A, "/aivillage kernel activity "+root, "activity="+root)
    h.save_checkpoint()
    return dict(root=root, state=result["state"], travel=result["usage"].get("TRAVEL_BLOCKS", 0),
                ticks=result["usage"].get("ELAPSED_TICKS", 0), axes=h.container(DEST, AXE))


def public(h):
    load_world(h)
    game = h.root/"server/game"
    results = {}
    for name, prior in (("detour", "prepared"), ("blocked", "detour")):
        h.stop("server")
        game.rename(h.root/prior)
        shutil.copytree(h.root/"prepared", game)
        h.actions_active = False
        h.start("server")
        for p in (A, B):
            h.start(p)
        results[name] = run(h, name)
    if h.profile != "ek04-base":
        require(results["detour"]["state"] == "SUCCEEDED" and results["detour"]["axes"] == 1, str(results))
    require(results["blocked"]["axes"] == 0, "Unreachable source supplied the job")
    return results
