#!/usr/bin/env python3
"""Collect the real two-client coordinate-free registration schedule with the existing E2E driver."""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, os.getenv("CC_J01_CHECKOUT_E2E", str(HERE.parent)))
import suite

PREFIX = "/aivillage kernel storage "
CHEST = (2, 201, 8)
BARREL = (15, 201, 8)
SEED = 20261029
PARTICIPANTS = ("PlayerA", "PlayerB")


def stopped(positions, tolerance=0.001):
    """True once the two latest client positions are the same point."""
    return len(positions) >= 2 and all(abs(a - b) <= tolerance for a, b in zip(positions[-1], positions[-2]))


class NoCoordinateRegistrationClient(suite.Harness):
    def start(self, component):
        if component == "server" and not (self.root / "server/game/server.properties").exists():
            write_properties(self)
        super().start(component)

    def compose(self, *args):
        if args[0] == "up":
            args = ("up", "--no-build", *args[1:])
        result = subprocess.run(["docker", "compose", "-p", self.project, "-f", str(suite.ROOT / "e2e/compose.yml"),
                                 "-f", str(HERE / "native/compose.registration.yml"), *args],
                                cwd=suite.ROOT, env=self.env, text=True, capture_output=True)
        with (self.root / "docker.log").open("a") as log:
            log.write(result.stdout + result.stderr)
        suite.require(result.returncode == 0, "Compose " + " ".join(args) + ": " + result.stderr[-2000:])
        return result

    def at(self, player, target):
        # A walk stops the keys but the player still slides; aim only once it stands still.
        positions = []
        def settled():
            positions.append(self.client_snapshot(player)["pos"])
            return stopped(positions) or None
        self.wait(settled, "Ordinary player stopped moving " + player)
        before = self.snapshot()["tick"]
        self.action(player, "look", pos=list(target))
        self.wait(lambda: self.snapshot()["tick"] >= before + 10, "Server received look packets")

    def collect_ticks(self, target, count=32):
        actual = []
        last = self.snapshot()["tick"]
        for _ in range(count):
            snapshot = self.wait(lambda: (s if (s := self.snapshot())["tick"] > last else None),
                                 "Fresh native observer frame")
            last = snapshot["tick"]
            actual.append({"tick": last, "gameTick": snapshot["gameTick"], "time": snapshot["time"],
                           "players": sorted(snapshot["players"]), "pid": snapshot["pid"]})
        suite.atomic(self.root / target, actual)

    def storage(self, player, arguments, expected):
        return self.command(player, PREFIX + arguments, expected)

    def register(self, player, target, arguments, expected_summary):
        self.at(player, target)
        summary = self.storage(player, arguments, expected_summary)
        token = re.search("selection=(" + suite.UUID_PATTERN + ")", summary).group(1)
        reply = self.storage(player, "confirm " + token, r"^Storage registered=" + suite.UUID_PATTERN)
        return re.search("registered=(" + suite.UUID_PATTERN + ")", reply).group(1)

    def snapshot_file(self, name):
        snapshot = self.snapshot()
        suite.atomic(self.root / name, snapshot)
        return snapshot

    def metadata_files(self, name):
        path = self.root / "server/game/world/data/cognitivecraft/storage/v1"
        evidence = self.root / name
        evidence.mkdir()
        for stored in sorted(path.iterdir()):
            if stored.is_file():
                shutil.copyfile(stored, evidence / stored.name)

def write_properties(h):
    game = h.root / "server/game"
    game.mkdir(parents=True)
    (game / "server.properties").write_text(
        "online-mode=false\nenforce-secure-profile=false\nwhite-list=false\nenforce-whitelist=false\nserver-ip=127.0.0.1\n"
        f"server-port={h.port}\nlevel-seed={SEED}\nspawn-protection=0\nview-distance=4\nsimulation-distance=4\n"
        "level-type=minecraft:flat\ngenerate-structures=false\ndifficulty=peaceful\nsync-chunk-writes=true\nmax-players=4\n")


def saved_chunk(h):
    world = h.root / "server/game/world"
    paths = list(world.glob("**/region/r.0.0.mca"))
    path = next(p for p in paths if "overworld" in p.parts)
    region = path.read_bytes()
    sector = int.from_bytes(region[:3], "big")
    require = suite.require
    require(sector >= 2 and region[3] > 0, "Saved registration chunk was not allocated")
    offset = sector * 4096
    length = int.from_bytes(region[offset:offset + 4], "big")
    data = region[offset:offset + 4 + length]
    require(0 < length < region[3] * 4096 and len(data) == length + 4 and data[4] == 2, "Unexpected saved chunk format")
    suite.atomic(h.root / "saved-native-chunk.json", {"chunk_x": 0, "chunk_z": 0,
        "native_region_path": str(path.relative_to(world)), "region_sha256": suite.digest(path),
        "native_chunk_base64": base64.b64encode(data).decode(), "native_chunk_sha256": __import__("hashlib").sha256(data).hexdigest()})


def run(h, mode):
    h.family = "J01-CL01" if mode == "candidate" else "J01-BASELINE"
    h.fresh(two=True)
    citizen = h.enroll("PlayerA", "Ada")
    h.console([
        'setblock 2 201 8 minecraft:chest{Items:[{Slot:0b,id:"minecraft:iron_ingot",count:3}]}',
        'setblock 15 201 8 minecraft:barrel{Items:[{Slot:0b,id:"minecraft:gold_ingot",count:4}]}',
        "tp PlayerA 2.5 201 10.5 180 0",
        "tp PlayerB 15.5 201 10.5 180 0",
    ])
    h.wait(lambda: h.container(CHEST, "minecraft:iron_ingot") == 3 and h.container(BARREL, "minecraft:gold_ingot") == 4,
           "Exact Minecraft chest and barrel stock")
    h.console(["deop PlayerA", "deop PlayerB"], lifecycle=True)
    h.wait(lambda: all("enroll" not in h.client_snapshot(p)["tree"]["kernel"] for p in PARTICIPANTS), "Both players are ordinary users")
    h.actions_active = True
    h.snapshot_file("initial-server.json")
    h.collect_ticks("common-ticks.json")
    if mode == "baseline":
        h.command("PlayerA", "/aivillage kernel citizens", r"name=|Ada")
        return

    a = h.register("PlayerA", CHEST, "register phrase Register this chest as Ada's materials chest",
                   r"^Storage selection=.*type=chest label=\[Ada's materials chest\].*role=MATERIALS access=PRIVATE")
    b = h.register("PlayerB", BARREL, "register barrel output Bea's private barrel",
                   r"^Storage selection=.*type=barrel label=\[Bea's private barrel\].*role=OUTPUT access=PRIVATE")
    chosen = {"PlayerA": a, "PlayerB": b}
    suite.atomic(h.root / "client-identities.json", {"players": h.players, "storage": chosen, "citizen": citizen, "seed": SEED})
    a_uuid, b_uuid = (h.players[player] for player in PARTICIPANTS)
    hidden = r"^Storage unavailable$"
    h.storage("PlayerB", f"inspect {a}", hidden)
    h.storage("PlayerA", f"inspect {b}", hidden)
    h.storage("PlayerB", "inspect 00000000-0000-4000-8000-000000000001", hidden)
    h.storage("PlayerB", f"rename {a} Forged rename", hidden)
    h.storage("PlayerA", f"rename {a} Ada's renamed materials", r"^Storage RENAME=" + a)
    h.storage("PlayerB", f"rename {b} Bea's renamed outputs", r"^Storage RENAME=" + b)
    h.storage("PlayerA", f"assign-default {a} me", r"^Storage ASSIGN=" + a)
    h.storage("PlayerA", f"share {a} deposit player {b_uuid}", r"^Storage GRANT=" + a)
    h.storage("PlayerB", f"inspect {a}", hidden)
    h.storage("PlayerA", f"share {a} inspect player {b_uuid}", r"^Storage GRANT=" + a)
    h.storage("PlayerB", f"inspect {a}", r"^Storage inspected=" + a + r" label=\[Ada's renamed materials\]")
    h.storage("PlayerB", f"share {b} inspect player {a_uuid}", r"^Storage GRANT=" + b)
    h.storage("PlayerA", f"inspect {b}", r"^Storage inspected=" + b + r" label=\[Bea's renamed outputs\]")
    h.metadata_files("metadata-shared")
    h.storage("PlayerA", f"revoke {a} inspect player {b_uuid}", r"^Storage REVOKE=" + a)
    h.storage("PlayerB", f"inspect {a}", hidden)
    h.storage("PlayerB", f"revoke {b} inspect player {a_uuid}", r"^Storage REVOKE=" + b)
    h.storage("PlayerA", f"inspect {b}", hidden)
    h.snapshot_file("before-save-server.json")
    h.screenshot("PlayerA", "owner-metadata-commands", chat=True)
    h.screenshot("PlayerB", "private-inspection-refused", chat=True)
    h.save_checkpoint()
    h.metadata_files("metadata-before-restart")
    shutil.copyfile(h.root / "server/process.json", h.root / "server-before-restart.json")
    h.stop("server")
    saved_chunk(h)
    for player in PARTICIPANTS:
        h.stop(player)
    h.start("server")
    for player in PARTICIPANTS:
        h.start(player)
    h.storage("PlayerA", f"inspect {a}", r"^Storage inspected=" + a + r".*state=VERIFIED_LIVE")
    h.storage("PlayerB", f"inspect {b}", r"^Storage inspected=" + b + r".*state=VERIFIED_LIVE")
    h.storage("PlayerB", f"inspect {a}", hidden)
    h.storage("PlayerA", f"inspect {b}", hidden)
    h.snapshot_file("after-restart-server.json")
    h.metadata_files("metadata-after-restart")
    suite.require(h.model_calls() == h.model_baseline, "Storage commands invoked a model")
    h.event("model-counters-final", h.model_calls())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--mode", choices=("baseline", "candidate"), required=True)
    args = parser.parse_args()
    h = NoCoordinateRegistrationClient(args.root, "compose", None)
    h.project = f"cc-j-{os.getenv('GITHUB_RUN_ID', 'local')}-{os.getenv('GITHUB_RUN_ATTEMPT', '1')}"
    h.env["CC_J01_STORAGE_REGISTRATION"] = "true" if args.mode == "candidate" else "false"
    try:
        run(h, args.mode)
    finally:
        h.finish()


if __name__ == "__main__":
    main()
