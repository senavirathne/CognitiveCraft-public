"""Collect one original native courier across real server restarts."""
import argparse
import os
import math
import re
from pathlib import Path
import shutil
import subprocess

from logistics_owner_client import A, B, CHEST, BARREL, HERE, ROOT_COMMAND, LogisticsOwnerClient, suite
from no_coordinate_registration import write_properties

ITEM = "minecraft:oak_log"
CASES = ("original-saved", "same-count-edited")


class SavedCourierClient(LogisticsOwnerClient):
    fixture_seed = None

    def start(self, component):
        properties = self.root / "server/game/server.properties"
        if component == "server" and self.fixture_seed is not None and not properties.exists():
            write_properties(self)
            properties.write_text(re.sub(r"(?m)^level-seed=.*$", f"level-seed={self.fixture_seed}", properties.read_text()))
        super().start(component)

    def compose(self, *args):
        if args[0] == "up":
            args = ("up", "--no-build", *args[1:])
        result = subprocess.run(["docker", "compose", "-p", self.project, "-f", str(suite.ROOT / "e2e/compose.yml"),
                                 "-f", str(HERE / "native/compose.registration.yml"),
                                 "-f", str(HERE / "native/j02/compose.yml"),
                                 "-f", str(HERE / "native/j04/compose.yml"), *args],
                                cwd=suite.ROOT, env=self.env, text=True, capture_output=True)
        with (self.root / "docker.log").open("a") as log:
            log.write(result.stdout + result.stderr)
        suite.require(result.returncode == 0, "Compose " + " ".join(args) + ": " + result.stderr[-2500:])
        return result

    def conversation_submit(self, player):
        command = '/aivillage kernel chat Ada deliver four oak logs from "Original source" to "Original destination"'
        if player != A:
            raise ValueError("Frozen courier production input belongs to PlayerA")
        offset = len(self.events(player))
        self.command(player, command, r"^Checking authorized storage\.$")
        text = self.wait(lambda: next((row["data"]["text"] for row in self.events(player)[offset:]
                                      if row["kind"] == "feedback" and row["data"]["text"].startswith(
                                          "Conversation logistics admitted=true root=")), None),
                         "Production conversation admitted the original courier")
        root = re.search(r"root=(" + suite.UUID_PATTERN + ")", text)[1]
        original = self.wait(lambda: self.original_job(root), "Original durable courier submission")
        return root, original["submission"]

    def original_job(self, root):
        journal = self.root / "server/game/world/data/cognitivecraft/jobs/v1/state.jsonl"
        if journal.is_file():
            return next((row for row in suite.completed_jsonl(journal)[1:] if row["id"] == root), None)

    def wait_credit(self, player, root, credit, timeout):
        def accounted():
            row = self.original_job(root)
            if not row or row["state"] != "SUCCEEDED" or row["attempts"][-1]["credited"] != credit:
                return False
            # The durable write can finish before the server publishes its current Job view.
            current = self.snapshot()["players"].get(player, {}).get("jobs", {}).get(root)
            return current and current["state"] == "SUCCEEDED" and current["fulfilled"] == credit

        self.wait(accounted, "Durable and live original A Job show credit " + str(credit), timeout)
        result = self.status(player, root)
        suite.require(result["state"] == "SUCCEEDED" and result["settled"] == str(credit),
                      f"Connected status disagrees with original courier credit {credit}: {result}")
        return result

    def vector(self, state=None):
        state = state or self.snapshot()
        actor = next(a for a in state["actors"] if a["uuid"] == self.entities[A])
        return [state["containers"][",".join(map(str, CHEST))].get(ITEM, 0),
                actor["inventory"].get(ITEM, 0),
                state["containers"][",".join(map(str, BARREL))].get(ITEM, 0)]

    def capture_disk(self, name):
        world = self.root / "server/game/world"
        dest = self.root / name
        dest.mkdir()
        for kind in ("region", "entities"):
            regions = list(world.glob(f"**/overworld/{kind}/*.mca"))
            suite.require(regions, "Saved native " + kind + " missing")
            (dest / kind).mkdir()
            for region in regions:
                shutil.copyfile(region, dest / kind / region.name)
        owned = world / "data/cognitivecraft"
        for path in ("jobs/v1/state.jsonl", "recipe-evidence/phases.jsonl", "recipe-evidence-required.json"):
            shutil.copyfile(owned / path, dest / Path(path).name)

    def restart(self):
        self.start("server")
        for player in (A, B):
            self.start(player)


def same_count_edit(h):
    h.walk(B, BARREL)
    h.action(B, "open", pos=BARREL)
    menu = h.wait(lambda: (s if (s := h.client_snapshot(B))["menu"] > 0 else None), "Original native barrel menu")
    units = [x for x in menu["slots"] if not x["playerInventory"] and x["item"] == ITEM]
    suite.require(len(units) == 1 and units[0]["count"] == 6, "Exact original deposited stack")
    h.action(B, "menu-click", slot=units[0]["slot"], quick=True)
    h.wait(lambda: h.vector() == [6, 3, 0], "Regular player withdrawal reached native inventory")
    h.capture("player-removed.json")
    menu = h.client_snapshot(B)
    carrying = [x for x in menu["slots"] if x["playerInventory"] and x["item"] == ITEM]
    suite.require(len(carrying) == 1 and carrying[0]["count"] == 6, "Player custody of the original stack")
    h.action(B, "menu-click", slot=carrying[0]["slot"], quick=True)
    h.wait(lambda: h.vector() == [6, 3, 6], "Regular player restored equal counts by a distinct mutation")
    h.action(B, "close-menu")


def collect(h, case, conversation=False):
    h.family = "J04-CL01-S14" if conversation else "J04-courier-save-review"
    h.fresh(two=True)
    carrier = h.enroll(A, "Ada")
    h.enroll(B, "Bea")
    h.console([
        'setblock 2 201 8 minecraft:chest{Items:[{Slot:0b,id:"minecraft:oak_log",count:10}]}',
        'setblock 15 201 8 minecraft:barrel{Items:[{Slot:0b,id:"minecraft:oak_log",count:2}]}',
        f'data modify entity {h.entities[A]} Inventory set value [{{id:"{ITEM}",count:3}}]',
        "setblock 2 201 4 minecraft:air", "setblock 15 201 4 minecraft:air",
        "tp PlayerA 2.5 201 10.5 180 29", "tp PlayerB 15.5 201 9.8 180 41",
    ])
    h.wait(lambda: h.vector() == [10, 3, 2], "Native starting inventory for the original transfer")
    h.console(["deop PlayerA", "deop PlayerB"], lifecycle=True)
    h.wait(lambda: all("enroll" not in h.client_snapshot(p)["tree"]["kernel"] for p in (A, B)), "Ordinary connected principals")
    h.wait(lambda: math.dist(h.client_snapshot(B)["pos"], (15.5,201,9.8)) < .15,
           "Recipient's client synchronized its clear native approach")
    h.actions_active = True
    source = h.register(A, CHEST, "register chest materials Original source", r"^Storage selection=.*type=chest")
    dest = h.register(B, BARREL, "register barrel output Original destination", r"^Storage selection=.*type=barrel")
    h.storage(A, f"share {source} withdraw player {h.players[A]}", r"^Storage GRANT=" + source)
    h.storage(B, f"share {dest} deposit player {h.players[A]}", r"^Storage GRANT=" + dest)
    h.collect_ticks("common-ticks.json")
    h.capture("before.json")
    proposal = "b0400000-0000-4000-8000-000000000001"
    if conversation:
        root, proposal = h.conversation_submit(A)
    else:
        root = h.submit(A, "transfer-existing", f'{carrier} {source} {dest} "{ITEM}" 4', proposal)
    suite.atomic(h.root / "original.json", {"case": case, "proposal": proposal, "root": root, "players": h.players,
                 "entity": h.entities[A], "citizen": carrier, "storage": [source, dest], "item": ITEM,
                 "ingress": "conversation" if conversation else "typed"})
    h.command(B, ROOT_COMMAND + "status " + root, suite.DENIED_PATTERN)
    h.wait(lambda: h.vector() == [6, 3, 6], "Native transfer preserved the carrier's original inventory", 75)
    live = h.wait_credit(A, root, 0, 30)
    suite.require(live["settled"] == live["fulfilled"] == "0" and live["evidence"].startswith("journal-awaiting-saves:"),
                  "Live result must carry no saved settlement")
    h.capture("live.json", {"original": live})
    if case == "same-count-edited":
        same_count_edit(h)
    h.save_checkpoint()
    h.stop("server")
    h.capture_disk("first-save")
    for player in (A, B):
        h.stop(player)
    h.restart()
    h.wait(lambda: h.vector() == [6, 3, 6], "Saved native stock restored across participants")

    if case == "original-saved":
        settled = h.wait_credit(A, root, 4, 75)
    else:
        h.quiet(tick_count=100)
        settled = h.status(A, root)
        suite.require(settled["settled"] == settled["fulfilled"] == "0", "Equal-count mutation received false credit")
    h.capture("restored.json", {"original": settled})
    h.command(B, ROOT_COMMAND + "status " + root, suite.DENIED_PATTERN)
    h.screenshot(A, case, chat=True)
    h.save_checkpoint()
    h.stop("server")
    h.capture_disk("settlement-save")
    if case == "original-saved":
        for player in (A, B):
            h.stop(player)
        h.restart()
        h.wait(lambda: h.vector() == [6, 3, 6], "Original stock survived the settlement reload")
        repeated = h.status(A, root)
        suite.require(repeated == settled, "Original settlement was repeated or lost during reload")
        h.capture("restored-again.json", {"original": repeated})
        h.stop("server")
        h.capture_disk("repeated-save")

    suite.require(h.model_calls() == h.model_baseline, "Typed logistics invoked a model")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--conversation", action="store_true")
    parser.add_argument("--seed", type=int)
    args = parser.parse_args()
    for case in CASES:
        h = SavedCourierClient(args.root / case, "compose", None)
        h.fixture_seed = args.seed
        h.project = f"cc-j-{os.getenv('GITHUB_RUN_ID','local')}-{os.getenv('GITHUB_RUN_ATTEMPT','1')}"
        h.env.update(CC_J01_STORAGE_REGISTRATION="true", CC_J02_NATIVE_LOGISTICS="true",
                     CC_J04_CONVERSATION="true" if args.conversation else "false")
        try:
            collect(h, case, args.conversation)
        finally:
            h.finish()


if __name__ == "__main__":
    main()
