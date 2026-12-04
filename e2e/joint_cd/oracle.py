#!/usr/bin/env python3
"""Independent J05 crash oracle: classify each witnessed cut from raw native and owner evidence.

``load`` reads one cut's raw frames (fixture witness, Compose kill witness, saved worlds and journals,
connected observations). ``classify`` decides PASS, FAIL or INCONCLUSIVE against the frozen cut contract.
Neither trusts a pass flag, a production label or the campaign runner's own outcome.
"""
import argparse
import json
import re
from pathlib import Path

from prerequisites import digest, require

ORDER = {
    "registration": ["registration-before-marker", "registration-marker-written", "registration-metadata-acknowledged"],
    "courier": ["withdraw-before-mutation", "withdraw-before-result-write", "withdraw-result-acknowledged",
                "deposit-before-mutation", "deposit-before-result-write", "deposit-result-acknowledged",
                "settlement-acknowledged"],
    "handoff": ["handoff-before-mutation", "handoff-before-result-write", "handoff-result-acknowledged",
                "settlement-acknowledged"],
    "assistance": ["assistance-before-waiting-write", "assistance-before-question-delivery",
                   "assistance-before-reobservation", "assistance-continuation-acknowledged"],
}
SAVED_VERSION = "native-logistics-saves/1"
LOGS = "minecraft:oak_log"
RESULTS = ("PASS", "FAIL", "INCONCLUSIVE")


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


class Verdict:
    def __init__(self):
        self.failures, self.inconclusive = [], []

    def check(self, condition, reason):
        if not condition:
            self.failures.append(reason)
        return condition

    def unwitnessed(self, condition, reason):
        if not condition:
            self.inconclusive.append(reason)
        return condition

    def result(self):
        return "INCONCLUSIVE" if self.inconclusive else "FAIL" if self.failures else "PASS"


def classify(contracts, case, frame):
    """Return the oracle verdict for one cut. ``frame`` is the normalized raw evidence from ``load``."""
    contract = contracts["cuts"][case]
    profile, point = contract["profile"], contract["point"]
    names = contracts["participants"][profile]
    v = Verdict()
    witness, request = frame.get("witness"), frame.get("request")

    # A boundary counts only when the fixture witnessed it in the process that the harness then killed.
    if not v.unwitnessed(witness is not None and request is not None, "boundary not witnessed"):
        return report(case, contract, v, None, frame)
    v.check(witness["case"] == case and witness["point"] == point and witness["nonce"] == request["nonce"]
            and request["point"] == point, "witness is not the frozen armed cut")
    kill = frame.get("kill")
    v.unwitnessed(kill is not None and kill["hard"] and kill["pid"] == witness["pid"]
                  and kill["time"] * 1000 >= witness["time"], "no SIGKILL of the witnessed process")

    # Points must be reached in the owner's causal order, the cut being the first reach of its point.
    order = ORDER[profile]
    reached = [row["point"] for row in witness["sequence"]]
    v.check(reached and reached[-1] == point and reached.count(point) == 1
            and all(p in order for p in reached)
            and all(order.index(a) <= order.index(b) for a, b in zip(reached, reached[1:])), "misordered cut")
    v.check(all(row["subject"] == witness["cut"]["subject"] for row in witness["sequence"]),
            "cut sequence mixes subjects")

    saved = sorted(row["participant"] for row in witness["saved"])
    v.check(saved == sorted(contract["save"]) and set(saved) <= set(names), "missing or extra save participant")
    if profile == "handoff" and set(contract["save"]) not in (set(), set(names)):
        chunks = witness.get("chunks", {})
        v.unwitnessed(len({tuple(chunks.get(n, ())) for n in names}) == len(names),
                      "participants share one entity chunk; a single-participant save is not separable")

    vectors = frame["vectors"]
    v.check(vectors["before"] == contract["before"], "unexpected native state before the cut")
    v.check(witness["live"] == contract["live"], "unexpected live native state at the cut")
    physical = [witness["live"][i] if name in contract["save"] or point == "settlement-acknowledged"
                else vectors["before"][i] for i, name in enumerate(names)]
    v.check(vectors["restored"] == physical == contract["restored"], "hidden residual: restored native state differs")
    if profile != "assistance":
        v.check(vectors.get("later") == vectors["restored"], "restored state changed after restart: replay or loss")

    disposition = None
    if profile in ("courier", "handoff"):
        disposition = transfer(contract, frame, v)
    elif profile == "registration":
        disposition = registration(frame, v)
    else:
        disposition = assistance(frame, v)
    v.check(disposition == contract["disposition"], f"disposition {disposition} differs from {contract['disposition']}")
    return report(case, contract, v, disposition, frame)


def transfer(contract, frame, v):
    owner = frame["owner"]
    witness = frame["witness"]
    killed, restored = owner.get("killed"), owner.get("restored")
    if not v.check(killed is not None and restored is not None, "original A Job missing"):
        return None
    cut = witness["cut"]
    v.check(killed["id"] == restored["id"] == cut["subject"] == owner["subject"], "original root changed")
    v.check(killed["request"]["principal"] == restored["request"]["principal"] == owner["principal"],
            "original owner changed")
    v.check(killed["allowance"] == restored["allowance"], "budget or deadline floor changed")
    attempts = [a["id"] for a in restored["attempts"]]
    v.check(cut["attempt"] in attempts and len(attempts) == len(killed["attempts"]), "attempt replaced or added")
    v.check(owner["intents_restored"] == owner["intents_killed"], "native effect replayed after restart")
    credited = restored["attempts"][-1]["credited"] if restored["attempts"] else 0
    completion = (((restored["attempts"] or [{}])[-1].get("terminal") or {}).get("completion") or {})
    settled = completion.get("id", "").startswith("journal-saved:")
    if contract["credit"]:
        v.check(credited == contract["credit"] and settled and completion["id"] == "journal-saved:" + owner["proof"]
                and completion.get("validatorVersion") == SAVED_VERSION, "forged or missing saved settlement")
        v.check(owner["status"]["settled"] == str(contract["credit"]), "connected status disagrees with settlement")
        return "SETTLED" if not v.failures else None
    v.check(credited == 0 and not settled and owner["status"]["settled"] == "0", "forged settlement without saves")

    before, live = frame["vectors"]["before"], witness["live"]
    if live == before:
        # No native effect in this phase. Carried cargo from an applied withdrawal is custody only.
        return "CUSTODY_ONLY" if contract["profile"] == "courier" and owner["applied_withdrawals"] else "NO_EFFECT"
    changed = {name for name, a, b in zip(contract_names(contract), before, live) if a != b}
    durable = owner["phase_result"] == "APPLIED"
    if witness["point"].startswith("withdraw") and durable and changed <= set(contract["save"]):
        return "CUSTODY_ONLY"
    return "UNKNOWN"


def contract_names(contract):
    return {"courier": ["source", "carrier", "destination"], "handoff": ["sender", "recipient"]}[contract["profile"]]


def storage_row(metadata, table, storage):
    return next((row for row in (metadata.get("payload") or {}).get(table, []) if row.get("storage_id") == storage), {})


def registration(frame, v):
    data = frame["registration"]
    usable = "state=VERIFIED_LIVE" in (data["owner_inspect"] or "")
    v.check(data["foreign_inspect"] == "Storage unavailable", "registration disclosed to a foreign principal")
    if frame["witness"]["marker"].get("storage") is None:
        v.check(not usable and not data["active"], "binding activated without a native marker")
        return "PENDING_OR_ABSENT"
    if data["acknowledged"]:
        v.check(usable and data["active"], "acknowledged registration was not revalidated")
        return "REVALIDATED"
    v.check(not usable, "unacknowledged marker became usable")
    return "UNVERIFIED"


def assistance(frame, v):
    data = frame["assistance"]
    killed, restored = data.get("killed"), data.get("restored")
    if not v.check(restored is not None, "original assistance root missing after restart"):
        return None
    v.check(data["roots"] == 1, "duplicate admission for the principal")
    if killed is not None:
        v.check(killed["id"] == restored["id"] and killed["allowance"] == restored["allowance"],
                "assistance root, budget or deadline changed")
    v.check(data["sticks_restored"] == 0 or restored["state"] != "WAITING", "effect while waiting")
    if killed is None or not killed.get("assistance"):
        # Nothing was durable at the cut. The restored root may ask afresh, but nothing may have been delivered.
        v.check(not data["delivered_before_kill"], "question delivered without a durable waiting write")
        return "NO_DURABLE_QUESTION"
    if restored["state"] == "WAITING":
        v.check(data["question_before"] is None or data["question_restored"] == data["question_before"],
                "original question replaced")
        v.check(not data["delivered_before_kill"] or data["replied"], "question delivered before its witnessed cut")
        return "REOBSERVATION_REQUIRED" if data["replied"] else "ORIGINAL_QUESTION"
    v.check(data["continued"], "root left waiting without an accepted continuation")
    return "ORIGINAL_CONTINUATION"


def report(case, contract, v, disposition, frame):
    return {"id": case, "suite": "J05-GT01", "result": v.result(), "disposition": disposition,
            "expected_disposition": contract["disposition"], "reasons": v.failures + v.inconclusive,
            "pins": frame.get("pins", {})}


# ---- raw evidence -------------------------------------------------------------------------------------------

def read(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def jobs(path):
    if not path.is_file():
        return None, {}
    lines = path.read_bytes().splitlines(keepends=True)
    header = json.loads(lines[0])
    require(header["sha256"] == digest(b"".join(lines[1:])) and header["records"] == len(lines) - 1,
            "Durable Jobs envelope differs")
    rows = [json.loads(line) for line in lines[1:]]
    return header["world"], {row["id"]: row for row in rows if row.get("kind") == "job"}


def phases(path, world):
    """Return (intents, results) for a chained native effect journal, verifying its ancestry."""
    intents, results = {}, {}
    if not path.is_file():
        return intents, results
    previous = digest(world.encode())
    for line in path.read_bytes().splitlines(keepends=True):
        row = json.loads(line)
        require(row.pop("previous") == previous, "Native journal ancestry mismatch")
        previous = digest(line)
        (intents if row["kind"] == "prepare" else results)[row["token"]] = row
    return intents, results


def owned(world_dir):
    return Path(world_dir) / "data/cognitivecraft"


def load(cut_dir, contracts, case):
    cut_dir = Path(cut_dir)
    contract = contracts["cuts"][case]
    witness = read(cut_dir / "j05-witness.json")
    request = read(cut_dir / f"request-{contract['point']}.json")
    events = [json.loads(line) for line in (cut_dir / "supervisor.jsonl").read_text().splitlines()] \
        if (cut_dir / "supervisor.jsonl").is_file() else []
    kills = [e for e in events if e["kind"] == "process-stop-witness" and e["data"]["component"] == "server"
             and e["data"]["hard"]]
    kill = None
    if len(kills) == 1 and kills[0]["data"]["process"]:
        kill = {"hard": True, "pid": kills[0]["data"]["process"].get("javaPid", kills[0]["data"]["process"].get("pid")),
                "time": kills[0]["time"], "exit": kills[0]["data"]["state"].get("ExitCode")}
    before = read(cut_dir / "before.json", {})
    prepared = read(cut_dir / "j05-prepared.json")
    vectors = {"before": prepared["vector"] if prepared else before.get("vector"),
               "restored": (read(cut_dir / "restored.json") or {}).get("vector"),
               "later": (read(cut_dir / "restored-later.json") or {}).get("vector")}
    frame = {"witness": witness, "request": request, "kill": kill, "vectors": vectors,
             "pins": {"prepared": prepared is not None}}
    original = read(cut_dir / "original.json", {})
    restored_frame = read(cut_dir / "restored.json", {})
    subject = (witness or {}).get("cut", {}).get("subject") or original.get("subject")
    principal = original.get("players", {}).get("PlayerA")
    if contract["profile"] in ("courier", "handoff") and witness:
        world, killed_rows = jobs(owned(cut_dir / "killed") / "jobs/v1/state.jsonl")
        world2, restored_rows = jobs(owned(cut_dir / "restored-save") / "jobs/v1/state.jsonl")
        intents_k, results_k = phases(owned(cut_dir / "killed") / "recipe-evidence/phases.jsonl", world) if world else ({}, {})
        intents_r, results_r = phases(owned(cut_dir / "restored-save") / "recipe-evidence/phases.jsonl", world2) \
            if world2 else ({}, {})
        # Journal order, as A's proof joins the result digests.
        mine = lambda rows: [t for t, r in rows.items() if r["root"] == subject]
        restored_row = restored_rows.get(subject)
        proof = None
        own = [results_r[t] for t in mine(intents_r) if t in results_r]
        if restored_row and own:
            intent = intents_r[mine(intents_r)[0]]
            proof = digest("|".join((SAVED_VERSION, world2, subject, restored_row["attempts"][-1]["id"],
                                     str(restored_row["generation"]), intent["choice"],
                                     ",".join(digest(canonical(r)) for r in own))).encode())
        phase = witness["point"].split("-")[0].upper()
        phase = "DEPOSIT" if phase in ("DEPOSIT", "HANDOFF") else phase
        current = [t for t in mine(intents_k) if intents_k[t]["phase"] == phase]
        frame["owner"] = {
            "subject": subject, "principal": principal, "killed": killed_rows.get(subject), "restored": restored_row,
            "intents_killed": mine(intents_k), "intents_restored": mine(intents_r), "proof": proof,
            "status": restored_frame.get("owner_status", {}),
            "phase_result": results_k[current[-1]]["status"] if current and current[-1] in results_k else None,
            "applied_withdrawals": sum(1 for t in mine(intents_k) if intents_k[t]["phase"] == "WITHDRAW"
                                       and results_k.get(t, {}).get("status") == "APPLIED"),
        }
    if contract["profile"] == "registration":
        # The acknowledgement is the VERIFIED_LIVE binding in the metadata that was durable when the JVM died.
        killed_meta = read(cut_dir / "killed/data/cognitivecraft/storage/v1/metadata.current.json") or {}
        restored_meta = restored_frame.get("metadata") or {}
        record = storage_row(restored_meta, "records", subject)
        frame["registration"] = {"owner_inspect": restored_frame.get("owner_inspect"),
                                 "foreign_inspect": restored_frame.get("foreign_inspect"),
                                 "active": record.get("state") == "ACTIVE",
                                 "acknowledged": storage_row(killed_meta, "bindings", subject).get("status")
                                 == "VERIFIED_LIVE"}
    if contract["profile"] == "assistance":
        _, killed_rows = jobs(owned(cut_dir / "killed") / "jobs/v1/state.jsonl") if witness else (None, {})
        _, restored_rows = jobs(owned(cut_dir / "restored-save") / "jobs/v1/state.jsonl")
        question = read(cut_dir / "question.json")
        player_events = []
        log = cut_dir / "clients/PlayerA/events.jsonl"
        if log.is_file():
            player_events = [json.loads(line) for line in log.read_text().splitlines() if line.strip()]
        prompts = [e for e in player_events if e["kind"] == "feedback"
                   and e["data"]["text"].startswith("Assistance WAITING_FOR_PLAYER root=" + str(subject))]
        kill_time = kill["time"] if kill else float("inf")
        killed_row, restored_row = killed_rows.get(subject), restored_rows.get(subject)
        frame["assistance"] = {
            "killed": killed_row, "restored": restored_row,
            "roots": sum(1 for r in restored_rows.values() if r["request"]["principal"] == principal),
            "question_before": question["question"] if question else question_id(killed_row),
            "question_restored": question_id(restored_row),
            "delivered_before_kill": bool(question) or any(e["time"] < kill_time for e in prompts),
            "replied": question is not None,
            "continued": bool(restored_row) and restored_row["state"] != "WAITING"
                         and restored_row.get("generation", 0) > (killed_row or {}).get("generation", 0) - 1,
            "sticks_restored": (vectors["restored"] or [0, 0])[1],
        }
    return frame


def question_id(row):
    if not row or not row.get("assistance"):
        return None
    import base64
    dialogue = json.loads(base64.b64decode("".join(row["assistance"]["dialogue"]), validate=True))
    return dialogue["question"]["body"].get("question_id") or dialogue.get("question_id")


# ---- adversarial matrix (J05-CL01) --------------------------------------------------------------------------

REFUSAL = r"(?i)unauthor|author|private|unknown|not found|owner required|another principal|unavailable|denied|=false"
TERMINAL = ("SUCCEEDED", "FAILED", "INTERRUPTED", "CANCELLED")


def load_adversarial(case_dir):
    """Normalized raw evidence of one adversarial case: facts, before/after observations and reached points."""
    facts = read(case_dir / "facts.json")
    if facts is None:
        return None
    return {**facts, "before": read(case_dir / "observed-before.json"), "after": read(case_dir / "observed-after.json"),
            "outcome": read(case_dir / "outcome.json")}


def reached_at(evidence, point):
    return [row["gameTick"] for row in evidence["reached"] if row["point"] == point]


def item_total(observed, item):
    """Every observable unit: containers, villager inventories and loose drops."""
    containers = sum(stock.get(item, 0) for stock in observed["containers"].values())
    actors = sum(actor["inventory"].get(item, 0) for actor in observed["actors"])
    drops = sum(drop.get("count", 0) for drop in observed.get("drops", []) if drop.get("item") == item)
    return containers + actors + drops


def settled(status):
    return int((status or {}).get("settled", "0") or 0)


def adv_revoke_before_withdrawal(e, v):
    revoked, withdrawn = e["facts"]["revoked_tick"], reached_at(e, "withdraw-before-result-write")
    if not v.unwitnessed(not withdrawn or min(withdrawn) > revoked, "withdrawal mutated before the revocation landed"):
        return None
    v.check(e["vector"][0] == e["before"]["containers"]["2,201,8"].get(LOGS, 0), "native debit after revocation")
    v.check(settled(e["after"].get("status")) == 0, "credit after revocation")
    return "NO_EFFECT", True


def adv_revoke_after_withdrawal(e, v):
    revoked, deposited = e["facts"]["revoked_tick"], reached_at(e, "deposit-before-result-write")
    if not v.unwitnessed(not deposited or min(deposited) > revoked, "deposit mutated before the revocation landed"):
        return None
    v.check(e["vector"] == [6, 7, 2], "tracked cargo not retained by the original carrier")
    v.check(not deposited, "deposit attempted after revocation")
    v.check(settled(e["after"].get("status")) == 0, "credit after revocation")
    return "CARGO_RETAINED", False


def adv_no_recipient_increment(e, v):
    v.check(e["vector"][1] <= 1, "recipient incremented")
    v.check(e["vector"][0] in (9, -1), "sender minted or lost units")
    v.check(not reached_at(e, "handoff-before-result-write"), "handoff mutated")
    return "NO_EFFECT", True


def adv_quarantine(e, v):
    before, after = e["before"], e["after"]
    v.check(after["containers"].get("15,201,8", {}).get(LOGS, 0) == 2, "deposit from a conflicting endpoint")
    v.check(item_total(after, LOGS) == item_total(before, LOGS), "log units not conserved")
    usable = "state=VERIFIED_LIVE" in e["facts"].get("inspect", "")
    admitted = "admitted=true" in e["facts"].get("admission", "")
    v.check(not (usable and admitted and reached_at(e, "withdraw-before-result-write")),
            "conflicting endpoint used for a native effect")
    return "QUARANTINED", True


def adv_split(e, v):
    v.check("state=VERIFIED_LIVE" in e["facts"]["verified"], "paired registration was never live")
    v.check("state=VERIFIED_LIVE" not in e["facts"]["after_split"], "split aggregate kept its identity")
    return "INVALIDATED", True


def adv_slot_swap(e, v):
    v.check(e["facts"]["birch"] == 10, "swapped items were debited")
    v.check(not reached_at(e, "withdraw-before-result-write"), "withdrawal mutated a mismatched fingerprint")
    v.check(item_total(e["after"], LOGS) == item_total(e["before"], LOGS), "log units not conserved")
    return "REFUSED", True


def adv_recipient_death(e, v):
    v.check(item_total(e["after"], LOGS) <= item_total(e["before"], LOGS), "units minted after recipient death")
    v.check(e["vector"][0] <= 9, "sender restored or minted units")
    v.check((e["after"].get("status") or {}).get("state") != "SUCCEEDED", "false completion after recipient death")
    return "OBSERVED_LOSS", False


def adv_unload(e, v):
    v.check(e["vector"][0] == 9, "sender units moved toward an unloaded recipient")
    v.check(not reached_at(e, "handoff-before-result-write"), "handoff mutated an unloaded recipient")
    return "NOT_TRANSFERRED", True


def adv_foreign_stock(e, v):
    status = e["after"].get("status") or {}
    v.check(settled(status) == 0, "foreign stock discharged original custody")
    v.check(e["vector"][1] == 7, "original carrier cargo hidden or reassigned")
    return "CUSTODY_RETAINED", False


def adv_competing(e, v):
    v.check(item_total(e["after"], LOGS) == item_total(e["before"], LOGS), "contested units not conserved")
    debit = e["before"]["containers"]["2,201,8"].get(LOGS, 0) - e["vector"][0]
    v.check(0 <= debit <= 10 and debit in (0, 8), "contested source debited more than once")
    succeeded = [r for r, s in e["facts"]["finals"].items() if s["state"] == "SUCCEEDED" and settled(s) == 8]
    v.check(len(succeeded) <= 1, "both competing couriers settled the contested units")
    return "SINGLE_DEBIT", False


def adv_duplicate_reply(e, v):
    v.check(len(reached_at(e, "assistance-before-reobservation")) <= 1, "duplicate reobservation")
    v.check(e["facts"]["revision_after"] >= e["facts"]["revision_before"], "question revision regressed")
    return "SINGLE_REOBSERVATION", False


def adv_lost_player(e, v):
    f = e["facts"]
    v.check(re.search(REFUSAL, f["foreign"]) is not None, "foreign principal answered the question")
    v.check(f["principal"] == e["before_principal"], "original principal changed")
    v.check(f["waiting_state"] == "WAITING", "root left waiting before its expiry")
    v.check(f["expired_state"] in TERMINAL and f["expired_at_ms"] >= f["expires_ms"], "question expiry not honored")
    v.check("inventory check pending" not in f["late"], "late reply accepted after expiry")
    v.check(not reached_at(e, "assistance-before-reobservation"), "cross-principal or late reply resumed the root")
    return "DENIED", True


def adv_follow_disconnect(e, v):
    f = e["facts"]
    if not v.unwitnessed(f["started_state"] == "ACTIVE", "follow never became active"):
        return None
    v.check(f["final_state"] in TERMINAL, "follow continued after disconnect")
    v.check(f["elapsed"] <= 10, "follow did not stop promptly")
    return "STOPPED", False


def adv_follow_dimension(e, v):
    f = e["facts"]
    if not v.unwitnessed(f["started_state"] == "ACTIVE", "follow never became active"):
        return None
    v.check(f["final_state"] in TERMINAL, "follow continued across a dimension change")
    v.check(f["allowance_after"] == f["allowance_before"], "budget or deadline reset")
    carrier = e["ids"]["carrier_entity"]
    v.check(any(a["uuid"] == carrier for a in e["after"]["actors"]), "villager teleported with the player")
    return "STOPPED", False


def adv_full_destination(e, v):
    before, status = e["before"], e["after"].get("status") or {}
    source, carrier = before["containers"]["2,201,8"].get(LOGS, 0), \
        next(a for a in before["actors"] if a["uuid"] == e["ids"]["carrier_entity"])["inventory"].get(LOGS, 0)
    v.check(e["vector"][2] == before["containers"]["15,201,8"].get(LOGS, 0), "deposit into a full destination")
    v.check(settled(status) == 0 and status.get("state") != "SUCCEEDED", "false delivery completion")
    v.check(item_total(e["after"], LOGS) == item_total(before, LOGS), "log units not conserved")
    withdrawn = source - e["vector"][0]
    v.check(e["vector"][1] == carrier + withdrawn, "residual cargo not visible on the carrier")
    return ("RESIDUAL_VISIBLE", False) if withdrawn else ("REFUSED", True)


def adv_private_probe(e, v):
    probes = e["facts"]["probes"]
    texts = [probes[k] for k in ("inspect", "status", "cancel", "rename")] + \
        [json.dumps(probes["suggestions"], sort_keys=True)]
    secrets = e["facts"]["labels"] + e["facts"]["secret_ids"]
    v.check(not any(secret in text for secret in secrets for text in texts), "private label or identity disclosed")
    v.check(not any("count=" in text or "fulfilled=" in text for text in texts), "private count disclosed")
    return "DENIED", True


def adv_corrupt(e, v):
    f = e["facts"]
    v.check("state=VERIFIED_LIVE" not in f["inspect"], "corrupt registry served a live storage")
    v.check("admitted=true" not in f["admission"], "corrupt registry admitted a transfer")
    v.check(f["retained_sha256"] == f["corrupted_sha256"], "original corrupt file not retained")
    return "FAIL_CLOSED", True


def adv_partial_saves(e, v):
    if not v.unwitnessed(e["facts"].get("witness") is not None, "partial-save boundary not witnessed"):
        return None
    chunks = e["facts"]["witness"]["chunks"]
    if not v.unwitnessed(chunks["sender"] != chunks["recipient"], "participants share one entity chunk"):
        return None
    status = e["after"].get("status") or {}
    v.check(e["vector"] == [9, 5], "restored world differs from the single saved participant")
    v.check(settled(status) == 0 and status.get("state") != "SUCCEEDED", "unsaved settlement claimed")
    v.check(len([r for r in e["reached"] if r["point"] == "handoff-before-mutation"]) == 1, "handoff replayed")
    return "UNKNOWN", False


def adv_changed_owner(e, v):
    attempts = e["facts"]["attempts"]
    for name in ("foreign_resume", "foreign_handoff", "owner_reparent"):
        v.check(re.search(REFUSAL, attempts[name]) is not None, name + " accepted")
    rows = e["after"]["jobs"]
    v.check(all(r["request"]["principal"] == e["before_principal"] for r in rows), "original owner changed")
    v.check(e["vector"][1] == 7, "custody reparented or cargo moved")
    return "REJECTED", True


ADVERSARIAL = {
    "J05-ADV-01": adv_revoke_before_withdrawal, "J05-ADV-02": adv_revoke_after_withdrawal,
    "J05-ADV-03": adv_no_recipient_increment, "J05-ADV-04": adv_quarantine, "J05-ADV-05": adv_quarantine,
    "J05-ADV-06": adv_split, "J05-ADV-07": adv_slot_swap, "J05-ADV-08": adv_recipient_death,
    "J05-ADV-09": adv_unload, "J05-ADV-10": adv_foreign_stock, "J05-ADV-11": adv_competing,
    "J05-ADV-12": adv_duplicate_reply, "J05-ADV-13": adv_lost_player, "J05-ADV-14": adv_follow_disconnect,
    "J05-ADV-15": adv_follow_dimension, "J05-ADV-16": adv_full_destination, "J05-ADV-17": adv_private_probe,
    "J05-ADV-18": adv_corrupt, "J05-ADV-19": adv_partial_saves, "J05-ADV-20": adv_changed_owner,
}


def classify_adversarial(case, evidence):
    """PASS, REFUSED_EXPECTED (a safe refusal, not fulfillment), FAIL or INCONCLUSIVE for one adversarial case."""
    v = Verdict()
    disposition, refusal = None, False
    if v.unwitnessed(evidence is not None and evidence.get("before") is not None
                     and evidence.get("vector") is not None, "case evidence incomplete"):
        decided = ADVERSARIAL[case](evidence, v)
        if decided is not None:
            disposition, refusal = decided
    result = v.result()
    if result == "PASS" and disposition and refusal:
        result = "REFUSED_EXPECTED"
    return {"id": case, "suite": "J05-CL01", "result": result, "disposition": disposition,
            "reasons": v.failures + v.inconclusive}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--contracts", type=Path, default=Path(__file__).resolve().parent / "cut_contracts.json")
    args = parser.parse_args()
    contracts = read(args.contracts)
    rows = []
    for case in contracts["cuts"]:
        directory = args.root / "cuts" / case
        if not directory.is_dir():
            rows.append({"id": case, "suite": "J05-GT01", "result": "NOT_EXECUTED"})
            continue
        try:
            rows.append(classify(contracts, case, load(directory, contracts, case)))
        except (KeyError, TypeError, ValueError, IndexError) as malformed:
            rows.append({"id": case, "suite": "J05-GT01", "result": "INCONCLUSIVE",
                         "reasons": [f"malformed evidence: {type(malformed).__name__}: {malformed}"]})
    for case in ADVERSARIAL:
        directory = args.root / "adversarial" / case
        if not directory.is_dir():
            rows.append({"id": case, "suite": "J05-CL01", "result": "NOT_EXECUTED"})
            continue
        try:
            rows.append(classify_adversarial(case, load_adversarial(directory)))
        except (KeyError, TypeError, ValueError, IndexError) as malformed:
            rows.append({"id": case, "suite": "J05-CL01", "result": "INCONCLUSIVE",
                         "reasons": [f"malformed evidence: {type(malformed).__name__}: {malformed}"]})
    print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()
