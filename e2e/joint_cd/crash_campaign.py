#!/usr/bin/env python3
"""Collect the frozen J05 save-cut campaign with real clients, witnessed native boundaries and SIGKILL.

Each cut starts from an isolated copy of a gracefully saved profile world, arms the test-only fixture for
exactly one frozen boundary, drives the release through a connected client, waits for the fixture's durable
witness, kills the server JVM there, restarts it unarmed and records the restored world. It decides nothing:
oracle.py classifies the raw frames.
"""
import argparse
import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path

from logistics_owner_client import A, B, BARREL, CHEST, ROOT_COMMAND
from logistics_saved_client import SavedCourierClient
# The admitted method asks for the first missing plank variant; the owner carries each, as in J03.
from player_assistance_client import PLANKS as PLANK_VARIANTS
from no_coordinate_registration import HERE, suite, write_properties

ROOT = HERE.parents[1]
CONTRACTS = HERE / "cut_contracts.json"
CAMPAIGN = HERE / "campaigns/J05-save-cuts-24.json"
FIXTURE = ROOT / "build/joint-cd-crash-native/joint-cd-crash-fixtures.jar"
SEED = 20261027
LOGS, INGOTS, PLANKS, STICKS = "minecraft:oak_log", "minecraft:iron_ingot", "minecraft:oak_planks", "minecraft:stick"
ANY_PLANKS = "#minecraft:planks"

ID = suite.UUID_PATTERN
WITNESS_SECONDS = 160
# Within the 1.5-block arrival radius, so neither moves, and in separate entity chunks (x 0-15 and 16-31).
SENDER, RECIPIENT = (15.4, 201, 9.5), (16.6, 201, 9.5)
ASSISTANCE_OUTPUT = BARREL


class CutClient(SavedCourierClient):
    """One isolated world: the established Compose services plus the J05 overlay."""

    def __init__(self, root, profile, skills=None):
        super().__init__(root, "compose", None)
        self.fixture_seed = SEED
        self.profile = profile
        self.skills = skills
        self.project = f"cc-j-{os.getenv('GITHUB_RUN_ID', 'local')}-{os.getenv('GITHUB_RUN_ATTEMPT', '1')}"
        self.env.update(CC_J01_STORAGE_REGISTRATION="true", CC_J02_NATIVE_LOGISTICS="true",
                        CC_J03_PLAYER_ASSISTANCE="true", CC_J04_CONVERSATION="false")

    def start(self, component):
        game = self.root / "server/game"
        if component == "server" and self.skills is not None and not (game / "server.properties").exists():
            write_properties(self)
            properties = game / "server.properties"
            properties.write_text(re.sub(r"(?m)^level-seed=.*$", f"level-seed={SEED}", properties.read_text()))
            shutil.copytree(self.skills, game / "world/data/cognitivecraft/skills/v1")
        super().start(component)

    def compose(self, *args):
        if args[0] == "up":
            args = ("up", "--no-build", *args[1:])
        overlays = ["native/compose.registration.yml", "native/j02/compose.yml", "native/j04/compose.yml",
                    "native/j05/compose.yml"]
        if self.profile == "assistance":
            overlays.insert(2, "native/j03/compose.yml")
        command = ["docker", "compose", "-p", self.project, "-f", str(suite.ROOT / "e2e/compose.yml")]
        for path in overlays:
            command += ["-f", str(HERE / path)]
        result = suite.subprocess.run(command + list(args), cwd=suite.ROOT, env=self.env, text=True, capture_output=True)
        with (self.root / "docker.log").open("a") as log:
            log.write(result.stdout + result.stderr)
        suite.require(result.returncode == 0, "Compose " + " ".join(args) + ": " + result.stderr[-2500:])
        return result

    def boot(self):
        """Start a copied world with both ordinary players and no autosave."""
        self.start("server")
        self.actions_active = False
        self.console(["save-off"])
        self.wait(lambda: "Automatic saving is now disabled" in self.server_log(), "Autosave disabled for the cut")
        for player in (A, B):
            self.start(player)
        self.actions_active = True

    def reboot(self):
        """Restart the killed world unarmed with the same two principals."""
        for player in (A, B):
            if player in self.booted:
                self.stop(player)
        self.start("server")
        for player in (A, B):
            self.start(player)

    def world_copy(self, name):
        world = self.root / "server/game/world"
        target = self.root / name
        shutil.copytree(world, target, ignore=shutil.ignore_patterns("session.lock", "*.lock"))
        self.event("world-copy", {"name": name, "files": len([p for p in target.rglob("*") if p.is_file()])})

    def container_count(self, at, item):
        return self.snapshot()["containers"].get(",".join(map(str, at)), {}).get(item, 0)

    def actor_count(self, entity, item):
        actor = next((a for a in self.snapshot()["actors"] if a["uuid"] == entity), None)
        return -1 if actor is None else actor["inventory"].get(item, 0)

    def poll_status(self, player, job, accept, reason, timeout):
        """Poll the connected status command at most every two seconds: vanilla kicks command spam."""
        def observed():
            state = self.status(player, job)
            if accept(state):
                return state
            time.sleep(2)
        return self.wait(observed, reason, timeout)

    def job_rows(self):
        path = self.root / "server/game/world/data/cognitivecraft/jobs/v1/state.jsonl"
        return suite.completed_jsonl(path)[1:] if path.is_file() else []


def golden_courier(h):
    h.fresh(two=True)
    ada = h.enroll(A, "Ada")
    h.enroll(B, "Bea")
    h.console([
        f'setblock 2 201 8 minecraft:chest{{Items:[{{Slot:0b,id:"{LOGS}",count:10}}]}}',
        f'setblock 15 201 8 minecraft:barrel{{Items:[{{Slot:0b,id:"{LOGS}",count:2}}]}}',
        f'data modify entity {h.entities[A]} Inventory set value [{{id:"{LOGS}",count:3}}]',
        "setblock 2 201 4 minecraft:air", "setblock 15 201 4 minecraft:air",
        "tp PlayerA 2.5 201 10.5 180 29", "tp PlayerB 15.5 201 9.8 180 41",
    ])
    h.wait(lambda: h.vector() == [10, 3, 2], "Native starting inventory for the original courier")
    ordinary(h)
    source = h.register(A, CHEST, "register chest materials Cut source", r"^Storage selection=.*type=chest")
    dest = h.register(B, BARREL, "register barrel output Cut destination", r"^Storage selection=.*type=barrel")
    h.storage(A, f"share {source} withdraw player {h.players[A]}", r"^Storage GRANT=" + source)
    h.storage(B, f"share {dest} deposit player {h.players[A]}", r"^Storage GRANT=" + dest)
    return {"carrier": ada, "carrier_entity": h.entities[A], "storage": [source, dest]}


def golden_handoff(h):
    h.fresh(two=True)
    ada = h.enroll(A, "Ada")
    first, entity = h.citizens[A], h.entities[A]
    h.console(["fill -1 200 -1 21 200 15 minecraft:stone", "fill -1 201 -1 21 203 15 minecraft:air",
               "summon minecraft:villager 9.5 201 2.5 {PersistenceRequired:1b}", "tp PlayerA 9.5 201 4.5 180 0"])
    h.wait(lambda: len(h.snapshot()["actors"]) == 3, "A third native villager for the recipient")
    bob = h.enroll(A, "Bob")
    recipient = h.entities[A]
    h.citizens[A], h.entities[A] = first, entity
    h.console([
        f"tp {entity} {SENDER[0]} {SENDER[1]} {SENDER[2]}", f"tp {recipient} {RECIPIENT[0]} {RECIPIENT[1]} {RECIPIENT[2]}",
        f'data modify entity {entity} Inventory set value [{{id:"{LOGS}",count:9}}]',
        f'data modify entity {recipient} Inventory set value [{{id:"{LOGS}",count:1}}]',
        f"data merge entity {entity} {{NoAI:1b}}", f"data merge entity {recipient} {{NoAI:1b}}",
        f"tp {entity} {SENDER[0]} {SENDER[1]} {SENDER[2]}", f"tp {recipient} {RECIPIENT[0]} {RECIPIENT[1]} {RECIPIENT[2]}",
        "tp PlayerA 12.5 201 12.5 180 30", "tp PlayerB 18.5 201 12.5 180 30",
    ])
    h.wait(lambda: [h.actor_count(entity, LOGS), h.actor_count(recipient, LOGS)] == [9, 1], "Native handoff inventories")
    h.quiet(tick_count=40)
    positions = {a["uuid"]: a["pos"] for a in h.snapshot()["actors"]}
    suite.require(int(positions[entity][0]) // 16 != int(positions[recipient][0]) // 16,
                  f"Handoff participants share an entity chunk: {positions}")
    ordinary(h)
    return {"carrier": ada, "carrier_entity": entity, "recipient": bob, "recipient_entity": recipient}


def golden_registration(h):
    h.fresh(two=True)
    h.console([f'setblock 2 201 8 minecraft:chest{{Items:[{{Slot:0b,id:"{INGOTS}",count:3}}]}}',
               "tp PlayerA 2.5 201 10.5 180 0", "tp PlayerB 15.5 201 10.5 180 0"])
    h.wait(lambda: h.container_count(CHEST, INGOTS) == 3, "Unregistered native chest stock")
    ordinary(h)
    return {}


def golden_assistance(h):
    h.fresh(two=True)
    ada = h.enroll(A, "Ada")
    h.console(["fill 0 200 0 16 200 12 minecraft:stone", "fill 0 201 0 16 203 12 minecraft:glass",
               "fill 1 201 1 15 203 11 minecraft:air", "setblock 2 201 8 minecraft:chest",
               "setblock 15 201 8 minecraft:barrel", "tp PlayerA 2.5 201 10.5 180 0", "tp PlayerB 15.5 201 10.5 180 0",
               *(f"give PlayerA minecraft:{plank}_planks 2" for plank in PLANK_VARIANTS)])
    h.wait(lambda: suite.player_inventory(h, A, PLANKS) == 2, "Two carried native planks")
    ordinary(h)
    storage = h.register(A, CHEST, "register chest materials Work materials", r"^Storage selection=.*type=chest")
    for permission in ("withdraw", "deposit"):
        h.storage(A, f"share {storage} {permission} player {h.players[A]}", r"^Storage GRANT=" + storage)
    return {"carrier": ada, "carrier_entity": h.entities[A], "storage": [storage]}


GOLDEN = {"courier": golden_courier, "handoff": golden_handoff, "registration": golden_registration,
          "assistance": golden_assistance}


def ordinary(h):
    h.console(["deop PlayerA", "deop PlayerB"], lifecycle=True)
    h.wait(lambda: all("enroll" not in h.client_snapshot(p)["tree"]["kernel"] for p in (A, B)), "Ordinary principals")
    h.actions_active = True


def golden(root, profile, skills):
    target = root / "golden" / profile
    if (target / "identity.json").is_file():
        return suite.read(target / "identity.json")
    h = CutClient(target / "run", profile, skills)
    h.family = "J05-golden-" + profile
    try:
        ids = GOLDEN[profile](h)
        ids.update(profile=profile, players=dict(h.players), citizens=dict(h.citizens), entities=dict(h.entities))
        h.save_checkpoint()
        h.stop("server")
        shutil.copytree(h.root / "server/game", target / "game",
                        ignore=shutil.ignore_patterns("session.lock", "mods", "logs", "crash-reports"))
    finally:
        h.finish()
    suite.atomic(target / "identity.json", ids)
    return ids


def participants(profile, ids):
    if profile == "registration":
        return {"storage": {"container": list(CHEST), "item": INGOTS}}, ["storage"], INGOTS
    if profile == "courier":
        return ({"source": {"container": list(CHEST)}, "carrier": {"entity": ids["carrier_entity"]},
                 "destination": {"container": list(BARREL)}}, ["source", "carrier", "destination"], LOGS)
    if profile == "handoff":
        return ({"sender": {"entity": ids["carrier_entity"]}, "recipient": {"entity": ids["recipient_entity"]}},
                ["sender", "recipient"], LOGS)
    return ({"source_planks": {"container": list(CHEST), "item": ANY_PLANKS},
             "destination_sticks": {"container": list(ASSISTANCE_OUTPUT), "item": STICKS}},
            ["source_planks", "destination_sticks"], ANY_PLANKS)


def vector(h, profile, ids):
    if profile == "registration":
        return [h.container_count(CHEST, INGOTS)]
    if profile == "courier":
        return [h.container_count(CHEST, LOGS), h.actor_count(ids["carrier_entity"], LOGS), h.container_count(BARREL, LOGS)]
    if profile == "handoff":
        return [h.actor_count(ids["carrier_entity"], LOGS), h.actor_count(ids["recipient_entity"], LOGS)]
    planks = h.snapshot()["containers"].get(",".join(map(str, CHEST)), {})
    return [sum(n for item, n in planks.items() if item.endswith("_planks")), h.container_count(ASSISTANCE_OUTPUT, STICKS)]


def prepare_point(case, contract):
    """The boundary whose full save makes a contract's PRE vector durable when PRE is not the golden world."""
    if case.startswith("J05-DEP"):
        return "withdraw-result-acknowledged"
    if contract["point"] == "assistance-continuation-acknowledged":
        return "assistance-before-reobservation"
    return None


def arm(h, case, contract, ids, point, prepare=None):
    parts, order, item = participants(contract["profile"], ids)
    request = {"scope": "J05", "case": case, "nonce": str(uuid.uuid4()), "point": point,
               "save": contract["save"] if point == contract["point"] else [], "prepare_save": prepare,
               "item": item, "participants": parts, "order": order}
    suite.atomic(h.root / "j05-cut.json", request)
    shutil.copyfile(h.root / "j05-cut.json", h.root / f"request-{point}.json")
    return request


def disarm(h):
    path = h.root / "j05-cut.json"
    if path.exists():
        path.rename(h.root / ("j05-cut.used-" + str(uuid.uuid4())[:8] + ".json"))


def install(h, game):
    target = h.root / "server/game"
    shutil.copytree(game, target)
    properties = target / "server.properties"
    text = re.sub(r"(?m)^server-port=.*$", f"server-port={h.port}", properties.read_text())
    # The fixture holds the server thread at a witnessed boundary until SIGKILL; the watchdog must not end it first.
    properties.write_text(re.sub(r"(?m)^max-tick-time=.*$", "max-tick-time=-1", text))
    (target / "mods").mkdir(exist_ok=True)
    shutil.copyfile(FIXTURE, target / "mods" / FIXTURE.name)


def drive(h, case, contract, ids, proposal):
    """Start the original action through the connected owner's ordinary command or input."""
    profile = contract["profile"]
    if profile == "courier":
        source, dest = ids["storage"]
        return h.submit(A, "transfer-existing", f'{ids["carrier"]} {source} {dest} "{LOGS}" 4', proposal)
    if profile == "handoff":
        return h.submit(A, "handoff", f'{ids["carrier"]} {ids["recipient"]} "{LOGS}" 4', proposal)
    if profile == "registration":
        h.at(A, CHEST)
        offer = h.storage(A, "register chest materials Cut storage", r"^Storage selection=.*type=chest")
        token = re.search("selection=(" + ID + ")", offer)[1]
        h.storage(A, "confirm " + token, r"^Storage registration pending$")
        return None
    coords = " ".join(map(str, CHEST + ASSISTANCE_OUTPUT))
    offset = len(h.events(A))
    reply = h.command(A, f"/aivillage kernel production-activity {ids['carrier']} sticks 4 {coords}",
                      r"^activity=" + ID + r" accepted=true")
    root = re.search(r"activity=(" + ID + ")", reply)[1]
    if contract["point"] in ("assistance-before-waiting-write", "assistance-before-question-delivery"):
        return root
    prompt = h.wait(lambda: next((row["data"]["text"] for row in h.events(A)[offset:] if row["kind"] == "feedback"
                                  and row["data"]["text"].startswith("Assistance WAITING_FOR_PLAYER root=" + root)), None),
                    "Original assistance question delivered", 60)
    question = re.search(r"question=(" + ID + r") revision=(\d+)", prompt)
    item = re.search(r"missing=2 item=(minecraft:[a-z_]+_planks)", prompt)[1]
    suite.atomic(h.root / "question.json", {"root": root, "question": question[1], "revision": int(question[2]),
                                           "text": prompt})
    if contract["point"] == "assistance-continuation-acknowledged":
        h.walk(A, CHEST)
        h.action(A, "open", pos=CHEST)
        menu = h.wait(lambda: (s if (s := h.client_snapshot(A))["menu"] > 0 else None), "Ordinary chest menu")
        carrying = [x for x in menu["slots"] if x["playerInventory"] and x["item"] == item]
        suite.require(len(carrying) == 1 and carrying[0]["count"] == 2, "Two carried planks")
        h.action(A, "menu-click", slot=carrying[0]["slot"], quick=True)
        h.wait(lambda: h.container_count(CHEST, item) == 2, "Ordinary input supplied two native planks")
        h.action(A, "close-menu")
    reply = f"/aivillage kernel assistance {root} {question[1]} {question[2]} done"
    if contract["point"] == "assistance-before-reobservation":
        h.action(A, "command", text=reply)  # the witnessed cut holds the server thread before any feedback
        return root
    h.command(A, reply, r"^Assistance (?:inventory check pending|waiting before the next inventory check)$")
    return root


def frame(h, name, case, contract, ids, subject):
    """Record the connected and native observations of one phase."""
    value = {"case": case, "vector": vector(h, contract["profile"], ids), "tick": h.snapshot()["gameTick"],
             "jobs": [row for row in h.job_rows() if subject is None or row["id"] == subject]}
    if subject is not None and contract["profile"] in ("courier", "handoff"):
        value["owner_status"] = h.status(A, subject)
        value["foreign_status"] = h.command(B, ROOT_COMMAND + "status " + subject, suite.DENIED_PATTERN)
    if subject is not None and contract["profile"] == "registration":
        value["owner_inspect"] = h.storage(A, f"inspect {subject}", r"^Storage (?:inspected=|unavailable)")
        value["foreign_inspect"] = h.storage(B, f"inspect {subject}", r"^Storage unavailable$")
        metadata = h.root / "server/game/world/data/cognitivecraft/storage/v1/metadata.current.json"
        value["metadata"] = suite.read(metadata) if metadata.is_file() else None
    suite.atomic(h.root / (name + ".json"), value)
    return value


def cut(root, case, contract, ids, golden_game, skills):
    h = CutClient(root / "cuts" / case, contract["profile"], skills)
    h.family = "J05-GT01-" + case
    h.players, h.citizens, h.entities = dict(ids["players"]), dict(ids["citizens"]), dict(ids["entities"])
    outcome = {"case": case, "point": contract["point"], "witnessed": False, "killed": False, "restored": False}
    try:
        install(h, golden_game)
        settlement = contract["point"] == "settlement-acknowledged"
        prepare = prepare_point(case, contract)
        arm(h, case, contract, ids, "never" if settlement else contract["point"], prepare)
        h.boot()
        before = frame(h, "before", case, contract, ids, None)
        proposal = str(uuid.uuid5(uuid.NAMESPACE_URL, "cognitivecraft/J05/" + case))
        subject = drive(h, case, contract, ids, proposal)
        suite.atomic(h.root / "original.json", {"case": case, "proposal": proposal, "subject": subject,
                                               "players": h.players, "ids": ids, "before": before["vector"]})
        if settlement:
            # Settlement credits only participants restored from a save. The first process settles
            # nothing; the boundary is armed only for the restored owner that observes the saves.
            h.poll_status(A, subject, lambda s: s["state"] == "SUCCEEDED" and s["custody"] == "AWAITING_PARTICIPANT_SAVES",
                          "Live transfer awaiting participant saves", 120)
            frame(h, "live", case, contract, ids, subject)
            h.save_checkpoint()
            h.stop("server")
            h.world_copy("participants-saved")
            arm(h, case, contract, ids, contract["point"])
            for player in (A, B):
                h.stop(player)
            # Settlement needs the participants' chunks loaded by the owner. A second login could stall on the
            # held server thread, so PlayerB joins only after the kill.
            h.start("server")
            h.start(A)
        witness = h.wait(lambda: suite.read(h.root / "j05-witness.json"), "Witnessed frozen native boundary",
                         WITNESS_SECONDS)
        outcome["witnessed"] = True
        h.stop("server", hard=True)
        outcome["killed"] = True
        h.world_copy("killed")
        disarm(h)
        subject = subject or witness["cut"]["subject"]
        h.reboot()
        h.quiet(tick_count=120)
        if contract["credit"]:
            h.poll_status(A, subject, lambda s: s["settled"] == str(contract["credit"]), "Restored owner settlement", 90)
        frame(h, "restored", case, contract, ids, subject)
        h.quiet(tick_count=200)
        frame(h, "restored-later", case, contract, ids, subject)
        h.save_checkpoint()
        h.stop("server")
        h.world_copy("restored-save")
        outcome["restored"] = True
    except Exception as failure:
        outcome["failure"] = f"{type(failure).__name__}: {failure}"[:2000]
    finally:
        h.finish()
        suite.atomic(h.root / "outcome.json", outcome)
    print(case, json.dumps(outcome), flush=True)
    return outcome


def run(root, cases=None, skills=None):
    contracts = suite.read(CONTRACTS)
    campaign = suite.read(CAMPAIGN)
    planned = [row["id"] for row in campaign["cases"]]
    suite.require(planned == list(contracts["cuts"]) and len(planned) == 24, "Frozen cut registry differs")
    suite.require(FIXTURE.is_file(), "Build the J05 fixture with jointCdCrashNativeJar first")
    selected = [case for case in planned if not cases or case in cases]
    outcomes = []
    for case in selected:
        contract = contracts["cuts"][case]
        profile = contract["profile"]
        profile_skills = skills if profile == "assistance" else None
        if profile == "assistance" and skills is None:
            outcomes.append({"case": case, "point": contract["point"], "blocked": "admitted seed method unavailable"})
            continue
        ids = golden(root, profile, profile_skills)
        outcomes.append(cut(root, case, contract, ids, root / "golden" / profile / "game", profile_skills))
    suite.atomic(root / "campaign-collection.json", {"planned": planned, "selected": selected, "outcomes": outcomes})
    return outcomes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--case", action="append")
    parser.add_argument("--skills", type=Path)
    args = parser.parse_args()
    run(args.root.resolve(), args.case, args.skills.resolve() if args.skills else None)


if __name__ == "__main__":
    main()
