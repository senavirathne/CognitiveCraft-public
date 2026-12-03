"""Real players exercise assistance through the established Minecraft inventory driver."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess

from no_coordinate_registration import BARREL, CHEST, HERE, NoCoordinateRegistrationClient, suite, write_properties

A, B = "PlayerA", "PlayerB"
ID = suite.UUID_PATTERN
PREFIX = "/aivillage kernel assistance "
PLANKS = ("acacia", "bamboo", "birch", "cherry", "crimson", "dark_oak", "jungle", "mangrove",
          "oak", "pale_oak", "spruce", "warped")


class PlayerAssistanceClient(NoCoordinateRegistrationClient):
    def __init__(self, root, skills, mode):
        super().__init__(root, "compose", None)
        self.skills = skills
        self.project = f"cc-j-{os.getenv('GITHUB_RUN_ID', 'local')}-{os.getenv('GITHUB_RUN_ATTEMPT', '1')}"
        self.env.update(CC_J01_STORAGE_REGISTRATION="true",
                        CC_J03_PLAYER_ASSISTANCE="true" if mode == "candidate" else "false")

    def start(self, component):
        if component == "server" and not (self.root / "server/game/server.properties").exists():
            write_properties(self)
            shutil.copytree(self.skills, self.root / "server/game/world/data/cognitivecraft/skills/v1")
        super().start(component)

    def compose(self, *args):
        if args[0] == "up":
            args = ("up", "--no-build", *args[1:])
        result = subprocess.run(["docker", "compose", "-p", self.project, "-f", str(suite.ROOT / "e2e/compose.yml"),
                                 "-f", str(HERE / "native/compose.registration.yml"),
                                 "-f", str(HERE / "native/j03/compose.yml"), *args],
                                cwd=suite.ROOT, env=self.env, text=True, capture_output=True)
        with (self.root / "docker.log").open("a") as log:
            log.write(result.stdout + result.stderr)
        suite.require(result.returncode == 0, "Compose " + " ".join(args) + ": " + result.stderr[-2000:])
        return result

    def job_file(self):
        return self.root / "server/game/world/data/cognitivecraft/jobs/v1/state.jsonl"

    def job(self, root):
        if self.job_file().is_file():
            return next((row for row in suite.completed_jsonl(self.job_file())[1:] if row["id"] == root), None)

    def capture(self, label, root):
        shutil.copyfile(self.job_file(), self.root / (label + "-jobs.jsonl"))
        self.snapshot_file(label + "-server.json")
        suite.atomic(self.root / (label + "-client.json"), self.client_snapshot(A))
        print(label, self.job(root)["state"], flush=True)

    def feedback(self, offset, pattern):
        return next((row["data"]["text"] for row in self.events(A)[offset:] if row["kind"] == "feedback"
                     and re.search(pattern, row["data"]["text"])), None)


def submit(h, citizen):
    coords = " ".join(map(str, CHEST + BARREL))
    reply = h.command(A, f"/aivillage kernel production-activity {citizen} sticks 4 {coords}",
                      r"^activity=" + ID + r" accepted=true")
    return re.search(r"activity=(" + ID + ")", reply)[1]


def collect(h, mode):
    h.family = "J03-CL01" if mode == "candidate" else "J03-BASELINE"
    h.fresh(two=True)
    citizen = h.enroll(A, "Ada")
    h.console(["fill 0 200 0 16 200 12 minecraft:stone",
               "fill 0 201 0 16 203 12 minecraft:glass",
               "fill 1 201 1 15 203 11 minecraft:air",
               "setblock 2 201 8 minecraft:chest", "setblock 15 201 8 minecraft:barrel",
               "tp PlayerA 2.5 201 10.5 180 0", "tp PlayerB 15.5 201 10.5 180 0",
               *(f"give PlayerA minecraft:{plank}_planks 2" for plank in PLANKS)])
    h.wait(lambda: h.snapshot()["blocks"].get("2,201,8","").startswith("Block{minecraft:chest}")
           and suite.player_inventory(h,A,"minecraft:oak_planks")==2, "Native setup containers and carried material")
    h.console(["deop PlayerA","deop PlayerB"], lifecycle=True)
    h.wait(lambda: all("enroll" not in h.client_snapshot(p)["tree"]["kernel"] for p in (A,B)), "Ordinary principals")
    h.actions_active = True
    storage = h.register(A,CHEST,"register chest materials Work materials",r"^Storage selection=.*type=chest")
    for permission in ("withdraw","deposit"):
        h.storage(A,f"share {storage} {permission} player {h.players[A]}",r"^Storage GRANT="+storage)
    h.collect_ticks("common-ticks.json")
    suite.atomic(h.root / "participants.json", {"player":h.players[A],"other":h.players[B],"citizen":citizen,
                 "entity":h.entities[A],"storage":storage,"source":CHEST,"destination":BARREL})
    offset = len(h.events(A))
    root = submit(h,citizen)
    if mode == "baseline":
        suite.require("assistance" not in h.client_snapshot(A)["tree"]["kernel"], "Qualified baseline command tree changed")
        h.wait(lambda: (r := h.job(root)) and r["state"]=="WAITING", "Baseline original missing-stock Job")
        h.collect_ticks("waiting-ticks.json")
        h.capture("baseline-waiting",root)
        return

    prompt = h.wait(lambda: h.feedback(offset,r"^Assistance WAITING_FOR_PLAYER root="+root), "Original assistance question")
    question = re.search(r"question=("+ID+r") revision=(\d+)",prompt)
    item = re.search(r"missing=2 item=(minecraft:[a-z_]+_planks)",prompt)[1]
    check = PREFIX+f"{root} {question[1]} {question[2]} done"
    h.command(B,check,suite.DENIED_PATTERN)
    h.wait(lambda: (r := h.job(root)) and r["state"]=="WAITING" and r.get("assistance"), "Original durable waiting Job")
    h.capture("waiting",root)
    h.collect_ticks("waiting-ticks.json")
    h.screenshot(A,"original-root-assistance",chat=True)

    h.walk(A,CHEST)
    h.action(A,"open",pos=CHEST)
    menu = h.wait(lambda: (s if (s := h.client_snapshot(A))["menu"]>0 else None), "Ordinary native chest menu")
    carrying = [x for x in menu["slots"] if x["playerInventory"] and x["item"]==item]
    suite.require(len(carrying)==1 and carrying[0]["count"]==2, "Expected two exact planks in the native player inventory")
    slot = carrying[0]["slot"]
    receipt = h.action(A,"menu-click",slot=slot,quick=True)
    h.event("assistance-inventory-input",{"player":A,"menu":menu,"slot":slot,"result":receipt,"item":item})
    h.wait(lambda: h.container(CHEST,item)==2 and suite.player_inventory(h,A,item)==0, "Ordinary input moved two native planks")
    h.capture("supplied",root)
    h.action(A,"close-menu")

    offset = len(h.events(A))
    h.command(A,check,r"^Assistance inventory check pending$")
    h.wait(lambda: h.feedback(offset,r"^Assistance CONTINUING root="+root+r" remaining=4$"), "Original client received continuation")
    h.wait(lambda: (r := h.job(root)) and r["state"]=="SUCCEEDED", "Original native Job completed",60)
    h.wait(lambda: h.container(BARREL,"minecraft:stick")==4, "Original destination received four sticks")
    h.capture("completed",root)
    suite.require(h.model_calls()==h.model_baseline,"Assistance unexpectedly invoked a model")
    h.event("model-counters-final",h.model_calls())
    h.screenshot(A,"same-root-continuation",chat=True)
    h.save_checkpoint()
    h.stop("server")
    world = h.root / "server/game/world"
    raw, = list(world.glob("**/overworld/region/r.0.0.mca"))
    shutil.copyfile(raw,h.root / "region.mca")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--skills", type=Path, required=True)
    parser.add_argument("--mode", choices=("baseline","candidate"), required=True)
    args=parser.parse_args()
    h=PlayerAssistanceClient(args.root,args.skills,args.mode)
    try:
        collect(h,args.mode)
    finally:
        h.finish()


if __name__=="__main__":
    main()
