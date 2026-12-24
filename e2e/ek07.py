"""W07 player boundary. Keep this public source out of the later log draw."""
import json
from pathlib import Path
import re
import subprocess
import sys

from ek00 import (A, B, WHEAT, check_identity, inventory, key, no_research, ordinary, provider,
                  restart, select, stop_service, traffic)
from ek06 import finish_world
from ek.transport import ObservationServer
from suite import UUID_PATTERN, atomic, require


TARGET, NEIGHBOR, DEST = [6, 201, 5], [7, 201, 5], [9, 201, 7]
MATURE, YOUNG = [7, 201, 12], [7, 201, 10]
PUBLIC = "minecraft:spruce_log"


def gather(citizen, item, first=TARGET, last=NEIGHBOR):
    return " ".join(map(str, ["/aivillage", "kernel", "gather-log", citizen,
                              item.removeprefix("minecraft:"), 1, *first, *last, *DEST]))


def prepare(h, learn=False):
    h.env["EK_ACTIVITY"] = "true"
    for marker in ("ek-custody", "ek-trace", "ek-movement", "ek-harvest"):
        (h.root / marker).touch()
    h.fresh(two=True)
    check_identity(h)
    h.enroll(A)
    # The worker keeps its normal AI during offline boots. Keep the mature field
    # out of reach until the separate farming trial, including while clients join.
    h.console(["setblock 6 201 5 minecraft:spruce_log", "setblock 7 201 5 minecraft:oak_log",
               "fill -1 201 9 21 202 9 minecraft:glass replace minecraft:air"])
    h.command(B, "/aivillage enroll Farmer", "Enrolled Farmer")
    actor = h.wait(lambda: next((p for p in h.client_snapshot(B)["entities"]
                                 if p["name"] == "Farmer"), None), "The legacy worker is visible")
    h.command(B, "/aivillage home Farmer 9 201 7", "Work area set")
    if learn:
        h.command(A, "/aivillage kernel inference true", "admission=true")
    h.console(["deop PlayerA", "deop PlayerB"], lifecycle=True)
    ordinary(h)
    h.actions_active = True
    return actor["uuid"]


def farm(h, actor):
    h.actions_active = False
    h.console(["fill -1 201 9 21 202 9 minecraft:air replace minecraft:glass"])
    h.actions_active = True
    h.release_gate(B)
    start = h.snapshot()
    require("age=7" in start["blocks"][key(MATURE)] and "age=2" in start["blocks"][key(YOUNG)],
            "Need both ages of wheat")
    answer = h.command(B, "/aivillage food Farmer", "food: Farmer")
    h.wait(lambda: any(p["uuid"] == actor and p["inventory"].get(WHEAT) == 1
                       for p in h.snapshot()["actors"]), "One legacy wheat harvest", 120)
    status = h.command(B, "/aivillage status Farmer", "Farmer")
    end = h.snapshot()
    require("wheat=1 " in status and "age=2" in end["blocks"][key(YOUNG)],
            "Farm worker or immature crop changed")
    return dict(actor=actor, start=start["time"], end=end["time"], answer=answer, status=status)


def predecessor(h):
    farmer = prepare(h)
    trees = {p:sorted(h.client_snapshot(p)["tree"]["kernel"]) for p in (A, B)}
    require(all({"gather-oak", "gather-birch"} <= set(t) and "gather-log" not in t for t in trees.values()),
            "Unexpected predecessor log interface")
    text = gather(h.citizens[A], PUBLIC)
    start = h.snapshot()
    reply = h.command(A, text, "run=" + UUID_PATTERN + "|(?i:unknown or incomplete command|incorrect argument for command)")
    h.quiet(10)
    end = h.snapshot()
    for frame in (start, end):
        require(PUBLIC in frame["blocks"][key(TARGET)] and "minecraft:oak_log" in frame["blocks"][key(NEIGHBOR)]
                and not frame["drops"] and not frame["containers"][key(DEST)]
                and all(not p["inventory"] for p in frame["actors"]), "Unexpected harvest on the predecessor")
    require("run=" not in reply and start["players"][A]["runs"] == end["players"][A]["runs"]
            and h.model_calls() == {"needleCalls":0, "generationCalls":0}, "Old route started work")
    ticket = dict(outcome="observed failure", text=text, reply=reply, start=start["time"], end=end["time"],
                  trees=trees, worker=h.entities[A], players=h.players)
    atomic(h.root/"public-request.json", ticket)
    ticket["farm"] = farm(h, farmer)
    h.save_checkpoint()
    atomic(h.root/"public-request.json", ticket)
    return ticket


def submit(h, item, lane):
    text = gather(h.citizens[A], item)
    start = h.snapshot()["time"]
    reply = h.command(A, text, "run="+UUID_PATTERN)
    require("accepted=true" in reply, "Unexpected submission refusal "+reply)
    run = re.search("run=("+UUID_PATTERN+")",reply).group(1)
    return dict(text=text, reply=reply, start=start, run=run, item=item, lane=lane)


def after_tick(h, tick):
    """Use the first fresh server observation after an acknowledged event."""
    return h.wait(lambda: frame if (frame:=h.snapshot())["tick"]>tick else None,
                  "Server snapshot after the acknowledged event")["time"]


def finish(h, ticket, positive=True):
    lesson = ticket["lane"] == "lesson"
    view = h.terminal(A,ticket["run"],650 if lesson else 130)
    marker = view["marker"]
    ticket.update(view=view, worker=h.entities[A], outcome=marker["outcome"])
    atomic(h.root/"cases"/h.family/(ticket["lane"]+"-result.json"),ticket)
    if positive:
        require(marker["outcome"] == ("ADMITTED" if lesson else "SUCCEEDED"),"Undelivered log "+str(marker))
        require(h.container(DEST,ticket["item"])==1, "No fresh log")
    else:
        require(marker["outcome"] not in ("ADMITTED","SUCCEEDED") and not h.container(DEST,ticket["item"]),
                "Unexpected substitute or success")
    if ticket["lane"]=="foreign" or not positive:
        # The survival client can also pick up a drop. Inspect from the far side of the patch.
        h.walk(A,[3,201,8],reach=.55)
        h.walk(A,[8,201,8],reach=.55)
    require(h.menu_count(A,DEST,ticket["item"])==int(positive), "Chest feedback changed")
    # A save acknowledgement can arrive between periodic observations. The
    # previous snapshot may still predate the client closing the chest.
    checkpoint=h.save_checkpoint()
    ticket["end"]=after_tick(h,checkpoint["tick"])
    return ticket


def ready(h, source, lane, draw):
    # Give the second client a chance to react to the new item before vanilla pickup.
    # The independent custody stream already records every tick in every lane.
    h.env["COGNITIVECRAFT_E2E_SNAPSHOT_TICKS"]="1" if lane in ("moved","changed") else "5"
    restart(h, source, lane, False, owners=(A,))
    h.actions_active = False
    # Re-establish the same released start for each twin. No inventory or method changes.
    commands = [f"tp {h.entities[A]} 2.5 201 2.5", "tp PlayerA 2.5 201 5.5 180 0",
                "setblock 2 201 4 minecraft:oak_fence_gate[facing=south,open=false]",
                "tp PlayerB 6.5 201 2.5 0 0"]
    item = draw["target"]
    neighbor = draw["neighbor"]
    if lane == "farm":
        commands += ["tp PlayerB 15.5 201 5.5 180 0"]
    else:
        commands += [f"setblock 6 201 5 {item}", f"setblock 7 201 5 {neighbor}"]
    if lane in ("missing","contest"):
        commands += ["give PlayerB minecraft:diamond_axe 1"]
    if lane == "foreign":
        commands += [f"give PlayerB {item} 2"]
    if lane == "moved":
        # The lift tops out below the source. Keep the native launch velocity and
        # retain the original drop inside a one-block shaft with four solid sides.
        commands += ["setblock 6 200 5 minecraft:air", "setblock 6 199 5 minecraft:piston[facing=up]",
                     "setblock 5 201 5 minecraft:glass", "setblock 6 201 6 minecraft:glass",
                     "setblock 6 201 4 minecraft:glass", "fill 6 199 2 6 200 3 minecraft:air",
                     "fill 6 198 2 6 198 3 minecraft:stone", "setblock 6 199 4 minecraft:stone",
                     "setblock 6 199 3 minecraft:lever[face=wall,facing=north]",
                     "tp PlayerB 6.5 199 2.5 0 0"]
    if lane == "changed":
        commands += ["setblock 6 200 5 minecraft:piston[facing=up]",
                     "setblock 6 201 4 minecraft:stone_button[face=floor,facing=north]"]
    h.console(commands)
    if lane != "farm":
        h.wait(lambda: item in h.snapshot()["blocks"][key(TARGET)] and neighbor in h.snapshot()["blocks"][key(NEIGHBOR)],
               "Two different native materials")
        require(not h.container(DEST,item) and h.container(DEST,PUBLIC)==1, "The lesson's output must still be separate")
    ordinary(h)
    h.actions_active = True


def remove(h):
    select(h,B,"minecraft:diamond_axe")
    h.action(B,"look",pos=TARGET)
    h.action(B,"break",pos=TARGET)
    h.wait(lambda:"minecraft:air" in h.snapshot()["blocks"][key(TARGET)],"Other player broke the target")


def negative(h):
    result=[]
    for material in ("minecraft:iron_ore","minecraft:stripped_oak_log"):
        h.actions_active=False
        h.console(["setblock 6 201 5 "+material])
        h.wait(lambda:material in h.snapshot()["blocks"][key(TARGET)],"Unsupported target present")
        h.actions_active=True
        text=gather(h.citizens[A],material)
        start=h.snapshot()["time"]
        answer=h.command(A,text,"run="+UUID_PATTERN)
        require(answer.endswith(" accepted=false reason=UNSUPPORTED_PRIMITIVE"),"Unsupported mechanic acquired")
        h.quiet(10)
        result.append(dict(item=material,text=text,reply=answer,start=start,end=h.snapshot()["time"]))
    return result


def trial(h, admitted, lane, draw, farmer):
    ready(h,admitted,lane,draw)
    item=draw["target"]
    evidence = dict(lane=lane, players=h.players, entities=h.entities, citizens=h.citizens,
                    catalog=h.command(A,"/aivillage kernel catalog","catalog="))
    if lane=="farm":
        evidence["farm"]=farm(h,farmer)
        evidence["unsupported"]=negative(h)
        h.save_checkpoint()
    else:
        evidence["start"]=after_tick(h,h.snapshot()["tick"])
        if lane=="foreign":
            slot=next(s for s in h.client_snapshot(B)["slots"] if s["playerInventory"] and s["item"]==item)
            h.action(B,"look",pos=TARGET)
            h.action(B,"throw-stack",slot=slot["slot"])
            h.wait(lambda: any(d["item"]==item and d["count"]==2 for d in h.snapshot()["drops"]),
                   "Identical player stack arrived")
        if lane=="missing":
            remove(h)
        h.release_gate(A)
        ticket=submit(h,item,lane)
        if lane=="contest":
            h.wait(lambda:any(v["uuid"]==h.entities[A] and v["controlled"] for v in h.snapshot()["actors"]),
                   "Worker started gathering")
            remove(h)
        if lane=="moved":
            h.wait(lambda: "minecraft:air" in h.snapshot()["blocks"][key(TARGET)] and
                   any(d["item"]==item and d["pos"][1] <= 200.01 for d in h.snapshot()["drops"]),
                   "The harvested item reached the lowered piston")
            h.action(B,"use",pos=[6,199,3])
        if lane=="changed":
            h.wait(lambda:"minecraft:air" in h.snapshot()["blocks"][key(TARGET)] and
                   any(d["item"]==item for d in h.snapshot()["drops"]), "Original drop born")
            h.action(B,"use",pos=[6,201,4])
        evidence["ticket"]=finish(h,ticket,lane not in ("missing","contest","changed"))
    no_research(h)
    atomic(h.root/"cases"/h.family/(lane+".json"), evidence)
    stopped, _=finish_world(h,lane)
    return stopped,evidence


def harvest(h):
    require(h.topology=="compose" and h.seed is None,"Fresh survival installation required")
    h.env.update(EK_ACTIVITY="true", EK_INFERENCE_PORT="11435")
    directory=h.root/"cases"/h.family
    monitor=ObservationServer(directory/"calls.jsonl")
    try:
        monitor.start()
        provider(h)
        traffic(h,"before",family=h.family)
        farmer=prepare(h,learn=True)
        require(inventory(h.root/"server/game/world")["count"]==0,"No preloaded knowledge")
        h.release_gate(A)
        ticket=finish(h,submit(h,PUBLIC,"lesson"))
        admitted, report=finish_world(h,"lesson")
        stop_service(h)
        require(len(monitor.chats)==report["requests"],"Service and external trace disagree")
    finally:
        monitor.stop()
    methods=inventory(admitted)
    require(methods["count"]==1 and ticket["view"]["marker"]["artifactSha256"] in methods["bodies"],
            "A single learned harvest method is required")
    atomic(directory/"lesson.json",dict(ticket=ticket,methods=methods,players=h.players,
                                       entities=h.entities,citizens=h.citizens,farmer=farmer))
    reviewer=Path(__file__).parent/"ek/review/harvest.py"
    draw=json.loads(subprocess.check_output([sys.executable,str(reviewer),"draw",str(h.root)]))
    for lane in ("mixed","missing","foreign","contest","moved","changed","farm"):
        stopped,evidence=trial(h,admitted,lane,draw,farmer)
        if lane=="mixed":
            restore_delivery(h,stopped,evidence)
        if lane=="contest":
            return_material(h,stopped,evidence)
    return dict(methods=methods,draw=draw)


def restore_delivery(h, stopped, evidence):
    restart(h,stopped,"restored",False,owners=(A,))
    start=h.snapshot()["time"]
    item=evidence["ticket"]["item"]
    before=h.command(A,"/aivillage kernel catalog","catalog=")
    require(h.menu_count(A,DEST,item)==1, "Stopped delivery changed")
    h.quiet(80)
    no_research(h)
    h.save_checkpoint()
    atomic(h.root/"cases"/h.family/"restored.json",
           dict(catalog=before,start=start,end=h.snapshot()["time"],run=evidence["ticket"]["run"]))
    finish_world(h,"restored")


def return_material(h, source, contest):
    """Only the other player puts the contested material back. No new request."""
    from suite import player_inventory
    restart(h,source,"returned",False,owners=(A,))
    ticket=contest["ticket"]
    item=ticket["item"]
    root=ticket["view"]["responsibility"]["id"]
    def status():
        return h.command(A,"/aivillage kernel job-status "+root,"job="+root)
    start=after_tick(h,h.snapshot()["tick"])
    before=status()
    require(" state=WAITING delivered=0 reason=RESOURCE_MISSING" in before
            and "minecraft:air" in h.snapshot()["blocks"][key(TARGET)],"Original waiting job or empty source lost")
    if not player_inventory(h,B,item):
        h.walk(B,TARGET,reach=.36)
    h.wait(lambda:player_inventory(h,B,item)==1,"Recovery of original player's log",10)
    h.walk(B,[6,201,2],reach=.44)
    select(h,B,item)
    h.action(B,"look",pos=[6,200,5])
    h.action(B,"place",pos=[6,200,5])
    returned=h.wait(lambda:s["time"] if item in (s:=h.snapshot())["blocks"][key(TARGET)] else None,
                    "Survival placement of the contested log")
    h.wait(lambda:h.container(DEST,item)==1,"Same job after material returns",90)
    after=h.wait(lambda:r if " state=SUCCEEDED delivered=1 " in (r:=status()) else None,
                 "Original job acknowledged the delivery")
    visible=h.menu_count(A,DEST,item)
    require(visible==1,"Missing delivery after recovery")
    no_research(h)
    end=after_tick(h,h.save_checkpoint()["tick"])
    atomic(h.root/"cases"/h.family/"returned.json",
           dict(start=start,end=end,run=ticket["run"],job=root,item=item,before=before,
                returned=returned,after=after,visible=visible))
    finish_world(h,"returned")
