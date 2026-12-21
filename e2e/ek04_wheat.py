"""Replay the W1-001 fixed-stock public controls with the original world and program."""
import json
import shutil
from zipfile import ZipFile

from ek00 import A, B, check_identity, key, ordinary
from ek03 import actor
from runtime import digest
from suite import atomic, require

HISTORY = "b6009b960ac2ad29057907c122004b4e16874cb0c4073d1bc9880c0563f1fc73"
CERT = "generalization-world/certificates/exact-original-methods/"
WHEAT = "minecraft:wheat"
METHOD = "f3d174ef715b96de725a6a541dc908295033c284453c1cee0a27683115fdcb90"
CONTROLS = ("q1-stock3", "q2-stock3", "q2-stock3-near")


def seed(h):
    require(digest(h.seed) == HISTORY, "Original wheat controls changed")
    with ZipFile(h.seed) as z:
        subject = json.loads(z.read(CERT+"certificate.json"))
        require(subject["methods"]["cognitivecraft:deliver_wheat"] == METHOD, "Unrecognized wheat method")
        h.citizens[A], h.entities[A] = subject["actorPool"][0]
        world = h.root/"server/game/world"
        for row in subject["files"]:
            file = world/row["path"]
            require(file.resolve().is_relative_to(world), "Invalid historical path")
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(z.read(CERT+"world/"+row["path"]))
            require(digest(file) == row["sha256"], "Historical file changed")
        for name in ("observation-area.json", "assessment-language.json"):
            (h.root/name).write_bytes(z.read("generalization-world/"+name))
        controls = {c: json.loads(z.read("generalization-world/cases/probe-control-W1-001-"+c+"/parameters.json"))
                    for c in CONTROLS}
    for flag in ("ek-custody", "ek-trace", "ek-movement", "ek-progress"):
        (h.root/flag).touch()
    atomic(h.root/"original.json", dict(certificate=subject, controls=controls))
    h.start("server")
    h.start(A)
    h.start(B)
    h.console(["tp PlayerA 66.5 208 69.5", "tp PlayerB 80.5 208 69.5",
               "gamemode survival PlayerA", "gamemode survival PlayerB", "deop PlayerA", "deop PlayerB"])
    h.wait(lambda: len(h.snapshot()["actors"]) == 2, "Original enrolled villagers loaded")
    other = subject["actorPool"][1][1]
    h.console(["fill 63 208 63 85 213 79 air", "fill 63 207 63 85 207 79 stone",
               "fill 63 208 63 85 213 63 glass", "fill 63 208 79 85 213 79 glass",
               "fill 63 208 63 63 213 79 glass", "fill 85 208 63 85 213 79 glass",
               "fill 63 214 63 85 214 79 glass", f"tp {other} 65.5 208 76.5",
               "fill 64 208 75 66 210 77 glass", "setblock 65 208 76 air", "setblock 65 209 76 air",
               "setblock 80 208 76 cobblestone", "kill @e[type=minecraft:item]"])
    ordinary(h)
    check_identity(h)
    h.save_checkpoint()
    return controls


def pair(h, case, blocked):
    name = case["id"] + ("-wall" if blocked else "")
    dest = case["destination"]
    slots = ",".join('{Slot:%db,id:"%s",count:%d}' % tuple(item) for item in case["destinationSlots"])
    pos = " ".join(map(str, dest))
    setup = ["setblock "+pos+" chest", "data merge block "+pos+" {Items:["+slots+"]}",
             f"tp PlayerB {dest[0]+.5} 208 {dest[2]-1.5}"]
    for x,y,z in case["positions"]:
        setup.extend([f"setblock {x} {y-1} {z} farmland[moisture=7]", f"setblock {x} {y} {z} wheat[age=7]"])
    if blocked:
        setup.append("fill 69 208 64 69 213 78 stone")
    h.console(setup)
    h.wait(lambda: len(h.snapshot()["containerSlots"].get(key(dest), [])) == 7 and
           all("age=7" in h.snapshot()["blocks"].get(key(p),"") for p in case["positions"]),
           "Original plants and stock")
    require(h.menu_count(B, dest) == 0, "Wheat prefill")
    # The historical initial pose ends preparation. Voluntary movement and
    # all subsequent farmer navigation are live, including command latency.
    h.console(["tp "+h.entities[A]+" 67.5 208 66.5"])
    h.actions_active = True
    return order(h, name, case)


def order(h, name, case):
    dest = case["destination"]
    before = h.snapshot()
    worker = actor(h, before)
    require(not worker["noAI"] and worker["alive"] and not worker["inventory"], "Unusable starting inventory")
    run = h.submit(A, case["quantity"], case["sourceBounds"], dest)
    view = h.terminal(A, run)
    h.quiet(20)
    after = h.snapshot()
    count = h.menu_count(B, dest)
    evidence = dict(case=name, run=run, view=view, start=before["time"], end=after["time"], worker=worker,
                    players=h.players, params=case, stock=before["containerSlots"], final=after["containerSlots"], count=count)
    atomic(h.root/"cases"/h.family/(name+".json"), evidence)
    h.save_checkpoint()
    return dict(run=run, result=view["marker"], delivered=count)


def wheat(h):
    controls = seed(h)
    game = h.root/"server/game"
    results = {}
    prior = "prepared"
    for blocked in (False, True):
        for case in controls.values():
            h.stop("server")
            game.rename(h.root/prior)
            shutil.copytree(h.root/"prepared", game)
            h.actions_active = False
            h.start("server")
            for p in (A, B):
                h.start(p)
            check_identity(h)
            ordinary(h)
            prior = case["id"] + ("-wall" if blocked else "")
            results[prior] = pair(h, case, blocked)
    return results


def boundary(h, selection):
    """One straight aisle. The second chest requires one further block of travel."""
    seed(h)
    game = h.root/"server/game"
    results = {}
    prior = "prepared"
    x, z = selection["cropX"], selection["row"]
    atomic(h.root/"observation-area.json", dict(minX=63, footY=208, minZ=66, maxX=103, maxZ=77))
    for name, end in (("exact", 99), ("beyond", 100)):
        h.stop("server")
        game.rename(h.root/prior)
        shutil.copytree(h.root/"prepared", game)
        h.actions_active = False
        h.start("server")
        for p in (A, B):
            h.start(p)
        ordinary(h)
        check_identity(h)
        dest = [end, 208, z]
        crop = [x, 208, z]
        # Farmland is 15/16 of a block tall. Match its collision height on
        # both sides so a level aisle really has 32 horizontal crossings.
        h.console([f"tp PlayerA 66.5 208 {z+2.5}", f"fill 64 207 {z-1} 102 207 {z+1} stone",
                   f"fill 64 208 {z-1} 102 210 {z+1} glass", f"fill 65 208 {z} {end+1} 209 {z} air",
                   f"fill 65 207 {z} {end-1} 207 {z} dirt_path",
                   f"setblock {end} 208 {z} chest", f"tp PlayerB {end+1.5} 208 {z+.5}",
                   f"setblock {x} 207 {z} farmland[moisture=7]", f"setblock {x} 208 {z} wheat[age=7]",
                   f"fill 66 208 {z} 66 209 {z} glass", f"tp {h.entities[A]} 65.5 208 {z+.5}"])
        h.wait(lambda: key(dest) in h.snapshot()["containers"] and
               "age=7" in h.snapshot()["blocks"].get(key(crop), ""), "Aisle and crop loaded")
        require(h.menu_count(B, dest) == 0, "Unexpected wheat")
        h.console([f"fill 66 208 {z} 66 209 {z} air", f"setblock 66 207 {z} dirt_path"])
        h.actions_active = True
        prior = name
        results[name] = order(h, name, dict(sourceBounds=crop*2, destination=dest, quantity=1, positions=[crop]))
    return results
