"""Collect original Job ownership and cargo observations with the two Minecraft clients."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess

from no_coordinate_registration import BARREL, CHEST, NoCoordinateRegistrationClient, HERE, suite

ITEM = "minecraft:iron_ingot"
ROOT_COMMAND = "/aivillage kernel logistics "
ID = suite.UUID_PATTERN
A = "PlayerA"
B = "PlayerB"


class LogisticsOwnerClient(NoCoordinateRegistrationClient):
    def compose(self, *args):
        if args[0] == "up":
            args = ("up", "--no-build", *args[1:])
        result = subprocess.run(["docker", "compose", "-p", self.project, "-f", str(suite.ROOT / "e2e/compose.yml"),
                                "-f", str(HERE / "native/compose.registration.yml"),
                                "-f", str(HERE / "native/j02/compose.yml"), *args],
                                cwd=suite.ROOT, env=self.env, text=True, capture_output=True)
        with (self.root / "docker.log").open("a") as log:
            log.write(result.stdout + result.stderr)
        suite.require(result.returncode == 0, "Compose " + " ".join(args) + ": " + result.stderr[-2000:])
        return result

    def submit(self, player, mode, arguments, proposal):
        text = self.command(player, ROOT_COMMAND + f"{mode} {proposal} {arguments}", r"^Logistics admitted=true job=" + ID)
        return re.search(r"job=(" + ID + ")", text)[1]

    def status(self, player, job):
        text = self.command(player, ROOT_COMMAND + f"status {job}", r"^Logistics job=" + job)
        return dict(field.split("=", 1) for field in text.split()[1:])

    def vector(self, state=None):
        state = state or self.snapshot()
        units = {row["uuid"]: row["inventory"].get(ITEM, 0) for row in state["actors"]}
        return [stock(state, CHEST), units.get(self.entities[A], -1), stock(state, BARREL), units.get(self.entities[B], -1)]

    def capture(self, filename, values=None):
        state = self.snapshot()
        suite.atomic(self.root / filename, {"observed": state, "counts": self.vector(state), "statuses": values or {}})


def stock(state, at):
    return state["containers"].get(",".join(map(str, at)), {}).get(ITEM, 0)


def record(h, mode):
    both = (A, B)
    h.family = "J02-CL01" if mode == "candidate" else "J02-BASELINE"
    h.fresh(two=True)
    actor_a = h.enroll(A, "Ada")
    actor_b = h.enroll(B, "Bea")
    h.console([
        'setblock 2 201 8 minecraft:chest{Items:[{Slot:0b,id:"minecraft:iron_ingot",count:10}]}',
        'setblock 15 201 8 minecraft:barrel{Items:[{Slot:0b,id:"minecraft:iron_ingot",count:2}]}',
        f'data modify entity {h.entities[A]} Inventory set value [{{id:"{ITEM}",count:3}}]',
        "setblock 2 201 4 minecraft:air", "setblock 15 201 4 minecraft:air",
        "tp PlayerA 2.5 201 10.5 180 0", "tp PlayerB 15.5 201 10.5 180 0",
    ])
    h.wait(lambda: h.vector() == [10,3,2,0], "Native baseline stock and separate actors")
    h.console(["deop PlayerA", "deop PlayerB"], lifecycle=True)
    h.wait(lambda: all("enroll" not in h.client_snapshot(p)["tree"]["kernel"] for p in both), "Two ordinary players")
    h.actions_active = True
    h.collect_ticks("common-ticks.json")
    if mode == "baseline":
        suite.require(all("logistics" not in h.client_snapshot(p)["tree"]["kernel"] for p in both),
                      "Baseline unexpectedly accepts J02 commands")
        return

    source = h.register(A, CHEST, "register chest materials Owner's source", r"^Storage selection=.*type=chest")
    destination = h.register(B, BARREL, "register barrel output Owner's destination", r"^Storage selection=.*type=barrel")
    h.storage(A, f"share {source} withdraw player {h.players[A]}", r"^Storage GRANT=" + source)
    h.storage(A, f"share {source} withdraw player {h.players[B]}", r"^Storage GRANT=" + source)
    for player in both:
        h.storage(B, f"share {destination} deposit player {h.players[player]}", r"^Storage GRANT=" + destination)
    h.storage(A, f"inspect {destination}", r"^Storage unavailable$")
    suite.atomic(h.root / "logistics-identities.json", {"players": h.players, "citizens": h.citizens,
                "entities": h.entities, "storage": [source,destination], "item": ITEM, "seed": 20261029})
    h.capture("before.json")

    proposal = "b0200000-0000-4000-8000-000000000001"
    args = f'{actor_a} {source} {destination} "{ITEM}" 4'
    original = h.submit(A, "transfer-existing", args, proposal)
    duplicate = h.submit(A, "transfer-existing", args, proposal)
    suite.require(original == duplicate, "The original proposal created a second root")
    h.command(B, ROOT_COMMAND + f"status {original}", suite.DENIED_PATTERN)
    h.command(B, ROOT_COMMAND + f"come b0200000-0000-4000-8000-000000000002 {actor_a}", suite.DENIED_PATTERN)
    h.command(B, f"/aivillage kernel job-cancel {original}", suite.DENIED_PATTERN)
    competing = h.submit(A, "follow", f"{actor_a} 40", "b0200000-0000-4000-8000-000000000003")

    h.wait(lambda: h.vector() == [6,7,2,0], "Exact live withdrawal held by the original native carrier", 50)
    h.capture("withdrawn.json")
    h.cancel_job(A, original)
    def stopped():
        value = h.status(A, original)
        return value if value["state"] == "INTERRUPTED" and value["custody"] == "RECONCILIATION_REQUIRED" else None
    stopped_row = h.wait(stopped, "Original assignment retained interrupted native cargo", 20)
    same_actor = h.wait(lambda: (s if (s := h.status(A, competing))["state"] == "FAILED" else None),
                        "Competing same-actor assignment refused", 20)
    h.capture("cancelled.json", {"original": stopped_row, "contender": same_actor})
    other = h.submit(B, "transfer-existing", f'{actor_b} {source} {destination} "{ITEM}" 8',
                     "b0200000-0000-4000-8000-000000000004")
    other_actor = h.wait(lambda: (s if (s := h.status(B, other))["state"] == "FAILED" else None),
                         "Independent carrier cannot claim already withdrawn units", 75)
    h.quiet(tick_count=30)
    h.capture("after.json", {"original": h.status(A, original), "contender": same_actor, "other_actor": other_actor})
    suite.require(h.vector() == [6,7,2,0], "Cancellation or competing Jobs changed original custody")
    suite.require(h.model_calls() == h.model_baseline, "Logistics invoked a model")
    h.event("model-counters-final", h.model_calls())
    h.save_checkpoint()
    h.screenshot(A, "original-interrupted-custody", chat=True)
    h.screenshot(B, "competing-claim-refused", chat=True)
    h.stop("server")
    source_root = h.root / "server/game/world/data/cognitivecraft"
    for subdir in ("jobs/v1", "leases/v1", "recipe-evidence"):
        for path in (source_root / subdir).glob("*"):
            if path.is_file() and not path.name.endswith(".lock"):
                target = h.root / "saved-owners" / subdir / path.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
    shutil.copyfile(source_root / "recipe-evidence-required.json", h.root / "saved-owners/recipe-evidence-required.json")
    world = h.root / "server/game/world"
    target = h.root / "saved-participants"
    target.mkdir()
    for kind in ("region", "entities"):
        raw = list(world.glob(f"**/overworld/{kind}/r.0.0.mca"))
        suite.require(len(raw) == 1, f"One native saved {kind} region required")
        shutil.copyfile(raw[0], target / (kind + ".mca"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--mode", choices=("baseline", "candidate"), required=True)
    args = parser.parse_args()
    h = LogisticsOwnerClient(args.root, "compose", None)
    h.project = f"cc-j-{os.getenv('GITHUB_RUN_ID','local')}-{os.getenv('GITHUB_RUN_ATTEMPT','1')}"
    h.env.update(CC_J01_STORAGE_REGISTRATION="true", CC_J02_NATIVE_LOGISTICS="true" if args.mode == "candidate" else "false")
    try:
        record(h, args.mode)
    finally:
        h.finish()


if __name__ == "__main__":
    main()
