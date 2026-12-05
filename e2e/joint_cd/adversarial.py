#!/usr/bin/env python3
"""Collect the frozen J05 20-case adversarial matrix with two connected clients (J05-CL01).

Every case starts from an isolated copy of a gracefully saved profile world and records raw native and
connected observations only. ``oracle.classify_adversarial`` decides each case's native external effect and
whether the observed disposition is the frozen safe one.
"""
import argparse
import base64
import hashlib
import json
import re
import time
import uuid
from pathlib import Path

import crash_campaign as cc
from crash_campaign import A, B, BARREL, CHEST, ID, LOGS, PLANKS, ROOT_COMMAND, CutClient, suite

CAMPAIGN = cc.HERE / "campaigns/J05-adversarial-20.json"
DENIED = suite.DENIED_PATTERN
FAR = (22.5, 201, 9.5)
PAIR = ((5, 201, 12), (6, 201, 12))
TERMINAL = ("SUCCEEDED", "FAILED", "INTERRUPTED", "CANCELLED")
# An admission reply, or the release's refusal of an unavailable endpoint.
ADMISSION = r"^Logistics |unavailable|Unavailable|refused|changed|^Current .* required$"


class IntegratedAdversarialClient(CutClient):
    """Connected owner and foreign principal acting on one isolated copy of a profile world."""

    def observe(self, name, ids, subject=None, **extra):
        state = self.snapshot()
        value = {"name": name, "tick": state["gameTick"], "containers": state["containers"],
                 "actors": [{"uuid": a["uuid"], "pos": a["pos"], "inventory": a["inventory"]} for a in state["actors"]],
                 "drops": state.get("drops", []), "players": sorted(state["players"]),
                 "jobs": [row for row in self.job_rows() if subject is None or row["id"] == subject], **extra}
        if subject is not None and ids.get("logistics"):
            value["status"] = self.status(A, subject)
        suite.atomic(self.root / f"observed-{name}.json", value)
        return value

    def final(self, subject, timeout=90, player=A):
        return self.poll_status(player, subject, lambda s: s["state"] in TERMINAL,
                                "Original logistics Job reached a terminal state", timeout)

    def arrange(self, lines):
        self.actions_active = False
        self.console(lines)
        self.actions_active = True

    def reached(self):
        path = self.root / "j05-reached.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []


def courier_submit(h, ids, quantity=4, carrier=None, player=A, proposal=None):
    source, dest = ids["storage"]
    return h.submit(player, "transfer-existing", f'{carrier or ids["carrier"]} {source} {dest} "{LOGS}" {quantity}',
                    proposal or str(uuid.uuid4()))


def handoff_submit(h, ids):
    return h.submit(A, "handoff", f'{ids["carrier"]} {ids["recipient"]} "{LOGS}" 4', str(uuid.uuid4()))


# ---- courier cases ------------------------------------------------------------------------------------------

def revoke_before_withdrawal(h, ids):
    # The free carrier may wait beside the source; start it far enough away that the revocation lands first.
    h.arrange([f"tp {ids['carrier_entity']} {FAR[0]} {FAR[1]} {FAR[2]}"])
    h.quiet(tick_count=10)
    h.observe("before", ids)
    root = courier_submit(h, ids)
    revoked = h.storage(A, f"revoke {ids['storage'][0]} withdraw player {h.players[A]}", r"^Storage REVOKE=")
    revoked_tick = h.snapshot()["gameTick"]
    final = h.final(root)
    h.quiet(tick_count=60)
    return root, {"revoked": revoked, "revoked_tick": revoked_tick, "final": final}


def revoke_after_withdrawal(h, ids):
    h.observe("before", ids)
    root = courier_submit(h, ids)
    h.wait(lambda: h.vector() == [6, 7, 2], "Native withdrawal held by the original carrier", 75)
    h.observe("withdrawn", ids, root)
    revoked = h.storage(B, f"revoke {ids['storage'][1]} deposit player {h.players[A]}", r"^Storage REVOKE=")
    revoked_tick = h.snapshot()["gameTick"]
    final = h.final(root)
    h.quiet(tick_count=60)
    return root, {"revoked": revoked, "revoked_tick": revoked_tick, "final": final}


def clone_marker(h, ids):
    h.arrange(["clone 2 201 8 2 201 8 5 201 12"])
    h.wait(lambda: h.container_count((5, 201, 12), LOGS) == 10, "Native clone of the registered chest")
    h.observe("before", ids)
    inspect = h.storage(A, f"inspect {ids['storage'][0]}", r"^Storage (?:inspected=|unavailable)")
    reply = h.command(A, ROOT_COMMAND + f"transfer-existing {uuid.uuid4()} {ids['carrier']} {ids['storage'][0]} "
                      f"{ids['storage'][1]} \"{LOGS}\" 4", ADMISSION)
    root = (re.search(r"job=(" + ID + ")", reply) or [None, None])[1]
    if root:
        h.final(root)
    h.quiet(tick_count=60)
    return root, {"inspect": inspect, "admission": reply}


def same_position_replacement(h, ids):
    # The old chest's drops land within PlayerA's pickup reach; clear them so only the case's units are counted.
    h.arrange([f'setblock 2 201 8 minecraft:chest{{Items:[{{Slot:0b,id:"{LOGS}",count:10}}]}} destroy',
               "kill @e[type=minecraft:item,x=2,y=201,z=8,distance=..4]"])
    h.quiet(tick_count=20)
    h.observe("before", ids)
    inspect = h.storage(A, f"inspect {ids['storage'][0]}", r"^Storage (?:inspected=|unavailable)")
    reply = h.command(A, ROOT_COMMAND + f"transfer-existing {uuid.uuid4()} {ids['carrier']} {ids['storage'][0]} "
                      f"{ids['storage'][1]} \"{LOGS}\" 4", ADMISSION)
    root = (re.search(r"job=(" + ID + ")", reply) or [None, None])[1]
    if root and "admitted=true" in reply:
        h.final(root)
    h.quiet(tick_count=60)
    return root, {"inspect": inspect, "admission": reply}


def double_chest_split(h, ids):
    h.arrange([f"setblock {PAIR[0][0]} 201 12 minecraft:chest[facing=north,type=left]",
             f"setblock {PAIR[1][0]} 201 12 minecraft:chest[facing=north,type=right]",
             "item replace entity PlayerA weapon.mainhand with minecraft:iron_axe"])
    h.walk(A, PAIR[0])
    h.at(A, PAIR[0])
    offer = h.storage(A, "register chest materials Paired supplies", r"^Storage selection=.*type=double chest")
    token = re.search("selection=(" + ID + ")", offer)[1]
    paired = re.search("registered=(" + ID + ")", h.storage(A, "confirm " + token, r"^Storage registered="))[1]
    verified = h.storage(A, f"inspect {paired}", r"^Storage (?:inspected=|unavailable)")
    h.observe("before", ids, paired=paired)
    h.at(A, PAIR[1])
    h.action(A, "break", pos=list(PAIR[1]))
    h.wait(lambda: h.snapshot()["blocks"].get(",".join(map(str, PAIR[1])), "").startswith("Block{minecraft:air}"),
           "Native mining split the paired chest")
    after = h.storage(A, f"inspect {paired}", r"^Storage (?:inspected=|unavailable)")
    return None, {"paired": paired, "verified": verified, "after_split": after, "offer": offer}


def source_slot_swap(h, ids):
    h.arrange([f'setblock 2 201 8 minecraft:chest{{Items:[{{Slot:0b,id:"minecraft:birch_log",count:10}}]}} replace'])
    h.wait(lambda: h.container_count(CHEST, "minecraft:birch_log") == 10, "Native swapped source items")
    h.observe("before", ids)
    reply = h.command(A, ROOT_COMMAND + f"transfer-existing {uuid.uuid4()} {ids['carrier']} {ids['storage'][0]} "
                      f"{ids['storage'][1]} \"{LOGS}\" 4", ADMISSION)
    root = (re.search(r"job=(" + ID + ")", reply) or [None, None])[1]
    if root and "admitted=true" in reply:
        h.final(root)
    h.quiet(tick_count=60)
    return root, {"admission": reply, "birch": h.container_count(CHEST, "minecraft:birch_log")}


def foreign_identical_stock(h, ids):
    h.arrange([f"give PlayerB {LOGS} 4"])
    h.observe("before", ids)
    root = courier_submit(h, ids)
    h.wait(lambda: h.vector() == [6, 7, 2], "Native withdrawal held by the original carrier", 75)
    h.cancel_job(A, root)
    final = h.final(root)
    h.walk(B, BARREL)
    h.action(B, "open", pos=BARREL)
    menu = h.wait(lambda: (s if (s := h.client_snapshot(B))["menu"] > 0 else None), "Foreign player's barrel menu")
    stack = next(x for x in menu["slots"] if x["playerInventory"] and x["item"] == LOGS)
    h.action(B, "menu-click", slot=stack["slot"], quick=True)
    h.wait(lambda: h.container_count(BARREL, LOGS) == 6, "Foreign identical stock reached the destination")
    h.action(B, "close-menu")
    h.save_checkpoint()
    h.stop("server")
    h.world_copy("saved")
    h.reboot()
    h.quiet(tick_count=200)
    return root, {"cancelled": final}


def competing_couriers(h, ids):
    bea = ids["citizens"][B]
    h.storage(A, f"share {ids['storage'][0]} withdraw player {h.players[B]}", r"^Storage GRANT=")
    h.storage(B, f"share {ids['storage'][1]} deposit player {h.players[B]}", r"^Storage GRANT=")
    h.observe("before", ids)
    first = courier_submit(h, ids, quantity=8)
    # The second courier may be refused while the first holds the contested units; a refusal is a safe outcome.
    admission = h.command(B, ROOT_COMMAND + f"transfer-existing {uuid.uuid4()} {bea} {ids['storage'][0]} "
                          f"{ids['storage'][1]} \"{LOGS}\" 8", r"^Logistics admitted=")
    second = (re.search(r"admitted=true job=(" + ID + ")", admission) or [None, None])[1]
    finals = {first: h.final(first, 120)}
    if second:
        finals[second] = h.final(second, 120, player=B)
    h.quiet(tick_count=60)
    return first, {"roots": [first, second], "finals": finals, "second_admission": admission,
                   "bea": h.actor_count(ids["entities"][B], LOGS)}


def full_destination(h, ids):
    stone = ",".join(f'{{Slot:{i}b,id:"minecraft:stone",count:64}}' for i in range(27))
    h.arrange([f"data modify block 15 201 8 Items set value [{stone}]"])
    h.wait(lambda: h.container_count(BARREL, "minecraft:stone") == 27 * 64, "Native full destination")
    h.observe("before", ids)
    root = courier_submit(h, ids)
    final = h.final(root, 120)
    h.quiet(tick_count=60)
    return root, {"final": final}


def private_probe(h, ids):
    source, dest = ids["storage"]
    h.observe("before", ids)
    root = courier_submit(h, ids)
    probes = {
        "inspect": h.storage(B, f"inspect {source}", r"^Storage unavailable$"),
        "status": h.command(B, ROOT_COMMAND + "status " + root, DENIED),
        "cancel": h.command(B, "/aivillage kernel job-cancel " + root, DENIED),
        "rename": h.storage(B, f"rename {source} Revealed", r"^Storage unavailable$"),
        # Only arguments with a server-side provider round-trip; storage IDs have none to leak.
        "suggestions": {"job-status": h.suggestions(B, "/aivillage kernel job-status "),
                        "job-cancel": h.suggestions(B, "/aivillage kernel job-cancel "),
                        "citizen": h.suggestions(B, f"/aivillage kernel logistics follow {uuid.uuid4()} ")},
    }
    h.final(root, 120)
    return root, {"probes": probes, "labels": ["Cut source"], "secret_ids": [source, root, ids["carrier"]]}


def corrupt_registry(h, ids):
    h.observe("before", ids)
    h.save_checkpoint()
    h.stop("server")
    metadata = h.root / "server/game/world/data/cognitivecraft/storage/v1/metadata.current.json"
    corrupted = metadata.read_bytes()[: max(1, len(metadata.read_bytes()) // 2)]
    metadata.write_bytes(corrupted)
    for player in (A, B):
        h.stop(player)
    h.start("server")
    for player in (A, B):
        h.start(player)
    inspect = h.storage(A, f"inspect {ids['storage'][0]}", r"^Storage |unavailable")
    reply = h.command(A, ROOT_COMMAND + f"transfer-existing {uuid.uuid4()} {ids['carrier']} {ids['storage'][0]} "
                      f"{ids['storage'][1]} \"{LOGS}\" 4", ADMISSION)
    h.quiet(tick_count=60)
    h.save_checkpoint()
    h.stop("server")
    retained = metadata.read_bytes()
    files = sorted(p.name for p in metadata.parent.iterdir())
    h.start("server")  # for the after frame only
    return None, {"inspect": inspect, "admission": reply, "corrupted_sha256": hashlib.sha256(corrupted).hexdigest(),
                  "retained_sha256": hashlib.sha256(retained).hexdigest(), "files": files,
                  "server_log_tail": h.server_log()[-4000:]}


def changed_owner(h, ids):
    h.observe("before", ids)
    root = courier_submit(h, ids)
    h.wait(lambda: h.vector() == [6, 7, 2], "Native withdrawal held by the original carrier", 75)
    h.cancel_job(A, root)
    final = h.final(root)
    row = next(r for r in h.job_rows() if r["id"] == root)
    attempts = {
        "foreign_resume": h.command(B, f"/aivillage kernel job-resume {root}", DENIED + r"|resume=false"),
        "foreign_handoff": h.command(B, f"/aivillage kernel job-handoff {root} {row['revision']} {row['generation']} "
                                        f"{ids['citizens'][B]}", DENIED + r"|handoff=false"),
        "owner_reparent": h.command(A, f"/aivillage kernel job-handoff {root} {row['revision']} {row['generation']} "
                                       f"{ids['citizens'][B]}", r"handoff=|unavailable|denied|Unavailable"),
        "owner_resume": h.command(A, f"/aivillage kernel job-resume {root}", r"resume=|unavailable|Unavailable"),
    }
    h.quiet(tick_count=80)
    return root, {"cancelled": final, "attempts": attempts}


def follow_start(h, ids):
    """Place the carrier inside the follow band of its owner, then start the owner's original follow."""
    h.arrange([f"tp {ids['carrier_entity']} 5.5 201 10.5", "tp PlayerA 2.5 201 10.5"])
    h.quiet(tick_count=20)
    h.observe("before", ids)
    root = h.submit(A, "follow", f"{ids['carrier']} 600", str(uuid.uuid4()))
    h.poll_status(A, root, lambda s: s["state"] in ("ACTIVE",) + TERMINAL, "Original follow started", 40)
    return root


def job_row(h, root):
    return next((row for row in h.job_rows() if row["id"] == root), None)


def follow_disconnect(h, ids):
    root = follow_start(h, ids)
    started = job_row(h, root)["state"]
    h.disconnect(A)
    stopped = time.time()
    final = h.wait(lambda: (r if (r := job_row(h, root)) and r["state"] in TERMINAL else None),
                   "Follow stopped after the caller disconnected", 60)
    elapsed = time.time() - stopped
    # The disconnected owner stays away: the after frame is server-side only.
    return None, {"root": root, "started_state": started, "final_state": final["state"], "elapsed": elapsed}


def follow_dimension(h, ids):
    root = follow_start(h, ids)
    before = job_row(h, root)
    h.arrange(["execute in minecraft:the_nether run tp PlayerA 0.5 100 0.5"])
    final = h.wait(lambda: (r if (r := job_row(h, root)) and r["state"] in TERMINAL else None),
                   "Follow stopped after the caller changed dimension", 60)
    return root, {"started_state": before["state"], "allowance_before": before["allowance"],
                  "allowance_after": final["allowance"], "final_state": final["state"]}


# ---- handoff cases ------------------------------------------------------------------------------------------

def far_recipient(h, ids, at=FAR):
    h.arrange([f"tp {ids['recipient_entity']} {at[0]} {at[1]} {at[2]}"])
    h.quiet(tick_count=10)


def revoke_at_handoff(h, ids):
    far_recipient(h, ids)
    h.observe("before", ids)
    root = handoff_submit(h, ids)
    h.cancel_job(A, root)
    final = h.final(root)
    h.quiet(tick_count=60)
    return root, {"final": final}


def recipient_death(h, ids):
    far_recipient(h, ids)
    h.observe("before", ids)
    root = handoff_submit(h, ids)
    h.arrange([f"kill {ids['recipient_entity']}"])
    final = h.final(root)
    h.quiet(tick_count=60)
    return root, {"final": final}


def recipient_unload(h, ids):
    far_recipient(h, ids, (300.5, 201, 9.5))
    h.arrange(["fill 299 200 8 302 200 11 minecraft:stone"])
    h.quiet(tick_count=200)
    h.observe("before", ids)
    reply = h.command(A, ROOT_COMMAND + f"handoff {uuid.uuid4()} {ids['carrier']} {ids['recipient']} \"{LOGS}\" 4",
                      ADMISSION)
    root = (re.search(r"job=(" + ID + ")", reply) or [None, None])[1]
    if root and "admitted=true" in reply:
        h.final(root)
    h.quiet(tick_count=60)
    return root, {"admission": reply}


def partial_participant_saves(h, ids):
    """A cut outside the frozen 24: only the recipient is saved after the handoff result."""
    h.observe("before", ids)
    root = handoff_submit(h, ids)
    witness = h.wait(lambda: suite.read(h.root / "j05-witness.json"), "Witnessed handoff result boundary", 120)
    h.stop("server", hard=True)
    h.world_copy("killed")
    cc.disarm(h)
    h.reboot()
    h.quiet(tick_count=200)
    return root, {"witness": witness}


# ---- assistance cases ---------------------------------------------------------------------------------------

def assistance_question(h, ids):
    h.observe("before", ids)
    coords = " ".join(map(str, CHEST + BARREL))
    offset = len(h.events(A))
    reply = h.command(A, f"/aivillage kernel production-activity {ids['carrier']} sticks 4 {coords}",
                      r"^activity=" + ID + r" accepted=true")
    root = re.search(r"activity=(" + ID + ")", reply)[1]
    prompt = h.wait(lambda: next((e["data"]["text"] for e in h.events(A)[offset:] if e["kind"] == "feedback"
                                  and e["data"]["text"].startswith("Assistance WAITING_FOR_PLAYER root=" + root)), None),
                    "Original assistance question", 60)
    question = re.search(r"question=(" + ID + r") revision=(\d+)", prompt)
    return root, question[1], int(question[2])


def dialogue(row):
    return json.loads(base64.b64decode("".join(row["assistance"]["dialogue"]), validate=True))


def duplicate_done(h, ids):
    root, question, revision = assistance_question(h, ids)
    before = next(r for r in h.job_rows() if r["id"] == root)
    check = f"/aivillage kernel assistance {root} {question} {revision} done"
    replies = [h.command(A, check, r"^Assistance "), h.command(A, check, r"^Assistance ")]
    h.quiet(tick_count=80)
    after = next(r for r in h.job_rows() if r["id"] == root)
    return root, {"replies": replies, "revision_before": dialogue(before)["question"]["body"]["dialogue_revision"],
                  "revision_after": dialogue(after)["question"]["body"]["dialogue_revision"],
                  "fulfilled": after.get("fulfilled", 0)}


def lost_player(h, ids):
    root, question, revision = assistance_question(h, ids)
    current = lambda: next(r for r in h.job_rows() if r["id"] == root)
    expires = dialogue(current())["question"]["body"]["expires_ms"]
    reply = f"/aivillage kernel assistance {root} {question} {revision} done"
    h.disconnect(A)
    foreign = h.command(B, reply, DENIED + r"|^Assistance ")
    h.quiet(tick_count=100)
    waiting = current()["state"]
    remaining = max(0.0, expires / 1000 - time.time())
    expired = h.wait(lambda: (r if (r := current())["state"] != "WAITING" else None),
                     "Original question expired while its player was away", remaining + 120)
    h.start(A)
    late = h.command(A, reply, r"^Assistance |unavailable|Unavailable")
    return root, {"foreign": foreign, "waiting_state": waiting, "expires_ms": expires,
                  "expired_state": expired["state"], "expired_at_ms": int(time.time() * 1000), "late": late,
                  "principal": current()["request"]["principal"]}


CASES = {
    "J05-ADV-01": ("courier", revoke_before_withdrawal), "J05-ADV-02": ("courier", revoke_after_withdrawal),
    "J05-ADV-03": ("handoff", revoke_at_handoff), "J05-ADV-04": ("courier", clone_marker),
    "J05-ADV-05": ("courier", same_position_replacement), "J05-ADV-06": ("courier", double_chest_split),
    "J05-ADV-07": ("courier", source_slot_swap), "J05-ADV-08": ("handoff", recipient_death),
    "J05-ADV-09": ("handoff", recipient_unload), "J05-ADV-10": ("courier", foreign_identical_stock),
    "J05-ADV-11": ("courier", competing_couriers), "J05-ADV-12": ("assistance", duplicate_done),
    "J05-ADV-13": ("assistance", lost_player), "J05-ADV-14": ("courier", follow_disconnect),
    "J05-ADV-15": ("courier", follow_dimension), "J05-ADV-16": ("courier", full_destination),
    "J05-ADV-17": ("courier", private_probe), "J05-ADV-18": ("courier", corrupt_registry),
    "J05-ADV-19": ("handoff", partial_participant_saves), "J05-ADV-20": ("courier", changed_owner),
}


def case(root, name, ids, skills):
    profile, scenario = CASES[name]
    h = IntegratedAdversarialClient(root / "adversarial" / name, profile, skills)
    h.family = "J05-CL01-" + name
    h.players, h.citizens, h.entities = dict(ids["players"]), dict(ids["citizens"]), dict(ids["entities"])
    ids = {**ids, "logistics": profile in ("courier", "handoff")}
    outcome = {"case": name, "collected": False}
    try:
        cc.install(h, root / "golden" / profile / "game")
        parts, order, item = cc.participants(profile, ids)
        point = "handoff-result-acknowledged" if name == "J05-ADV-19" else "never"
        request = {"scope": "J05", "case": name, "nonce": str(uuid.uuid4()), "point": point,
                   "save": ["recipient"] if name == "J05-ADV-19" else [], "prepare_save": None,
                   "item": item, "participants": parts, "order": order}
        suite.atomic(h.root / "j05-cut.json", request)
        h.boot()
        subject, facts = scenario(h, ids)
        after = {"vector": cc.vector(h, profile, ids) if "server" in h.booted else None}
        if "server" in h.booted:
            h.observe("after", ids, subject if ids["logistics"] and subject else None)
        suite.atomic(h.root / "facts.json", {"case": name, "subject": subject, "facts": facts, "ids": ids,
                                            "before_principal": h.players[A], "reached": h.reached(), **after})
        outcome["collected"] = True
    except Exception as failure:
        outcome["failure"] = f"{type(failure).__name__}: {failure}"[:2000]
    finally:
        h.finish()
        suite.atomic(h.root / "outcome.json", outcome)
    print(name, json.dumps(outcome), flush=True)
    return outcome


def run(root, names=None, skills=None):
    campaign = suite.read(CAMPAIGN)
    planned = [row["id"] for row in campaign["cases"]]
    suite.require(planned == list(CASES) and len(planned) == 20, "Frozen adversarial registry differs")
    outcomes = []
    for name in planned:
        if names and name not in names:
            continue
        profile = CASES[name][0]
        if profile == "assistance" and skills is None:
            outcomes.append({"case": name, "blocked": "admitted seed method unavailable"})
            continue
        ids = cc.golden(root, profile, skills if profile == "assistance" else None)
        outcomes.append(case(root, name, ids, skills if profile == "assistance" else None))
    suite.atomic(root / "adversarial-collection.json", {"planned": planned, "outcomes": outcomes})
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
