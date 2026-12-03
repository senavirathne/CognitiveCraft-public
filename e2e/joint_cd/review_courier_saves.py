"""Verify the measured J04 courier case and equal-count control from native artifacts."""
import json
import math
from pathlib import Path
import sys
from uuid import UUID
from xml.etree import ElementTree as ET

from prerequisites import ROOT, digest, read, require, text
from verify import json_lines, path_hash
from verify_j02 import binds, canonical, jobs, journal, saved_chunk

ITEM = "minecraft:oak_log"
MARKER = "cognitivecraft_deposit_evidence"
POSITIONS = [(2, 201, 8), (15, 201, 8)]


def entity_id(row):
    value = row.get("UUID")
    if isinstance(value, list) and len(value) == 4:
        return UUID(bytes=b"".join(int(x).to_bytes(4, "big", signed=True) for x in value))
    if isinstance(value, list) and len(value) == 16:
        return UUID(bytes=bytes(value))
    return None


def units(participant, inventory):
    stacks = participant[inventory]
    require(all(s.get("id") == ITEM and not s.get("components") for s in stacks), "Foreign item or components")
    return sum(s.get("count", s.get("Count")) for s in stacks)


def get_marker(native):
    state = json.loads(native[MARKER])
    return state, json.loads(state["marker"])


def native_witnesses(cut, ids, captured, positions=POSITIONS, native_stock=(6, 3, 6)):
    chunks = {}
    for x, _, z in positions:
        cx, cz = x // 16, z // 16
        if (cx, cz) not in chunks:
            chunks[cx, cz] = saved_chunk(cut/f"region/r.{cx//32}.{cz//32}.mca", cx, cz,
                                         cut/f"region-{cx}-{cz}.json")["block_entities"]
    checks = [next(be for be in chunks[x//16, z//16] if (be["x"],be["y"],be["z"]) == (x,y,z))
              for x,y,z in positions]
    dim = "minecraft:overworld"
    addresses = [f"chest:{dim}/"+",".join(map(str, pos)) for pos in positions]
    actor = next(row for row in captured["observed"]["actors"] if row["uuid"] == ids["entity"])
    x, _, z = actor["pos"]
    cx, cz = math.floor(x/16), math.floor(z/16)
    def frame(c_x,c_z):
        return saved_chunk(cut/f"entities/r.{c_x//32}.{c_z//32}.mca", c_x, c_z, cut/f"entities-{c_x}-{c_z}.json")
    saved = frame(cx,cz)
    villager = next(row for row in saved["Entities"] if entity_id(row) == UUID(ids["entity"]))
    trail = json.loads(villager["cognitivecraft_entity_trail"])
    require(trail["complete"] and trail["current"] == [cx,cz] and trail["entity"] == ids["entity"],
            "Original native carrier trail unresolved")
    for x,z in trail["chunks"]:
        saved = frame(x,z)
        present = sum(entity_id(row) == UUID(ids["entity"]) for row in saved["Entities"])
        require(present == int([x,z] == trail["current"]), "Torn native carrier membership")
    require((units(checks[0],"Items"), units(villager,"Inventory"), units(checks[1],"Items")) == native_stock,
            "Saved participant vectors differ")
    addresses.append(f"actor:{dim}/"+ids["entity"])
    return dict(zip(addresses, checks+[villager]))


def profile(root, name):
    ids = read(root/"original.json")
    require(ids["case"] == name and ids["item"] == ITEM, "Unexpected frozen courier case")
    require(len(set(ids["players"].values()) | set(ids["storage"]) | {ids["citizen"], ids["entity"], ids["root"]}) == 7,
            "A courier participant or principal was substituted")
    expected = {"before":[10,3,2], "live":[6,3,6],"restored":[6,3,6]}
    if name == "same-count-edited":
        expected["player-removed"] = [6,3,0]
    for label, vector in expected.items():
        sample = read(root/(label+".json"))
        obs = sample["observed"]
        actor = next(a for a in obs["actors"] if a["uuid"] == ids["entity"])
        observed = [obs["containers"]["2,201,8"].get(ITEM,0),actor["inventory"].get(ITEM,0),
                    obs["containers"]["15,201,8"].get(ITEM,0)]
        require(sample["counts"] == vector == observed and set(obs["players"]) == set(ids["players"]),
                "Wrong native snapshot for "+label)

    before, after = (root/cut for cut in ("first-save","settlement-save"))
    world, old = jobs(before/"state.jsonl")
    restored_world, new = jobs(after/"state.jsonl")
    require(world == restored_world and list(old) == list(new) == [ids["root"]], "Original Job identity changed")
    initial, settled = old[ids["root"]], new[ids["root"]]
    orig, = initial["attempts"]
    latest, = settled["attempts"]
    require(initial["request"]["principal"] == ids["players"]["PlayerA"]
            and initial["id"] == ids["root"] and initial["submission"] == ids["proposal"]
            and orig["worker"]["entity"] == ids["entity"]
            and orig["credited"] == 0 and not orig["uncertain"], "Incorrect ownership or premature credit")
    for key in ("id","worker","generation","request","allowance","usage","effects","receipts","executions"):
        require(orig[key] == latest[key], "Original attempt changed "+key)
    for key in ("id", "request", "state", "allowance", "usage","generation"):
        require(initial[key] == settled[key], "A settlement changed "+key)
    require(initial["state"] == settled["state"] == "SUCCEEDED" and not latest["uncertain"], "Wrong A terminal state")

    require((before/"phases.jsonl").read_bytes() == (after/"phases.jsonl").read_bytes(), "A repeated or edited native effects")
    intents, results = journal(before/"phases.jsonl",world)
    require(len(intents) == len(results) == 2 and [row["phase"] for row in intents.values()] == ["WITHDRAW","DEPOSIT"],
            "Original transfer phases did not occur exactly once")
    tail = read(before/"recipe-evidence-required.json")
    raw = (before/"phases.jsonl").read_bytes()
    require(tail["world"] == world and tail["bytes"] == len(raw) and tail["head"] == digest(raw.splitlines(keepends=True)[-1]),
            "Missing native journal acknowledgement")
    witnesses, result_digests = {}, []
    carrier = None
    for token, intent in intents.items():
        binds(intent, initial, orig)
        result = results[token]
        require(result["status"] == "APPLIED" and len(result["after"]) == 2, "Missing actual native effect")
        require(carrier is None or carrier == intent["before"][0], "Unlinked original carrier custody")
        carrier = result["after"][0]
        result_digest = digest(canonical(result))
        result_digests.append(result_digest)
        for person in result["after"]:
            witnesses[person["address"]] = (person, digest(token.encode()), result["intent"], result_digest)
    require(orig["terminal"]["completion"]["id"] == "journal-awaiting-saves:"+result_digests[-1],
            "Original durable live result missed its journal acknowledgement")
    natives = native_witnesses(before,ids,read(root/"live.json"))
    require(set(natives) == set(witnesses), "Incomplete original native participant set")
    changed = []
    for address,native in natives.items():
        person, token, intent, result_digest = witnesses[address]
        state, marker = get_marker(native)
        require(state["incarnation"] == person["incarnation"] and marker["effect"] == token
                and marker["intent"] == intent and marker["result"] == result_digest and marker["phase"] == "RESULT",
                "Saved original participant identity or effect marker differs")
        if state["revision"] != person["revision"]:
            changed.append(address)

    if name == "original-saved":
        expected_proof = digest(("|".join(("native-logistics-saves/1",world,ids["root"],orig["id"],
            str(initial["generation"]),next(iter(intents.values()))["choice"],",".join(result_digests)))).encode())
        completion = latest["terminal"]["completion"]
        require(not changed and latest["credited"] == 4 and settled["revision"] == initial["revision"]+1
                and completion == {"id":"journal-saved:"+expected_proof, "scope":ids["root"]+":"+orig["id"],
                                   "validatorVersion":"native-logistics-saves/1"},
                "Original Job lacks verified participant save settlement")
        _, repeated = jobs(root/"repeated-save/state.jsonl")
        require(repeated == new and (root/"repeated-save/phases.jsonl").read_bytes() == raw,
                "Reopened owner repeated or lost settlement")
        actual = "PASS"
    else:
        require(changed == ["chest:minecraft:overworld/15,201,8"] and latest["credited"] == 0 and settled == initial,
                "Same-count foreign mutation settled the original Job")
        actual = "REFUSED_EXPECTED"
    events = json_lines(root/"supervisor.jsonl")
    requests = [e["data"] for e in events if e["kind"] == "command"]
    conversational = ids.get("ingress", "typed") == "conversation"
    production = '/aivillage kernel chat Ada deliver four oak logs from "Original source" to "Original destination"'
    def original_input(row):
        return row["text"] == production if conversational else row["text"].startswith(
            "/aivillage kernel logistics transfer-existing ")
    require(sum(original_input(x) and x["player"] == "PlayerA" for x in requests) == 1,
            "Missing or replayed original connected submission")
    if conversational:
        require(not any(x["text"].startswith("/aivillage kernel logistics transfer-existing ") for x in requests)
                and orig["request"]["request"]["arguments"]["logistics"]["mode"] == "TRANSFER_EXISTING",
                "Production conversation used a typed substitute or changed the original action")
    foreign = [x for x in requests if x["player"] == "PlayerB" and x["text"] == "/aivillage kernel logistics status "+ids["root"]]
    require(len(foreign) == 2, "Missing independently connected foreign-principal controls")
    require(sum(e["kind"] == "process-stop-witness" and e["data"]["component"] == "server" for e in events)
            >= (3 if actual == "PASS" else 2), "No witnessed native saves and process exits")
    return {"result":actual,"original_root":ids["root"],"original_attempt":orig["id"],"credited":latest["credited"],
            "native_stock":[6,3,6],"participants":len(witnesses),"controls":len(foreign),
            "ingress":ids.get("ingress", "typed")}


def main(root):
    results = {name: profile(root/"courier"/name,name) for name in ("original-saved","same-count-edited")}
    java = {p.name: [c for xml in p.glob("TEST-*.xml") for c in ET.parse(xml).getroot().iter("testcase")]
            for p in (root/"module-xml").iterdir()}
    require(set(java) == {"core","providers","fabric"} and all(java.values())
            and all(c.find(bad) is None for suite in java.values() for c in suite for bad in ("failure","error","skipped")),
            "Missing or failing module verification")
    require(sum("savedSettlementCreditsTheOriginalJobAfterAcknowledgementOnce" in c.get("name", "")
                for c in java["core"]) == 1, "Missing saved settlement test")
    request = read(ROOT/"e2e/joint_cd/verification-request.json")
    require(all(row["ingress"] == ("conversation" if request["purpose"] != "courier-participant-save-review" else "typed")
                for row in results.values()), "Courier ingress differs from the frozen candidate request")
    report = {"purpose":request["purpose"],"source":text("rev-parse","HEAD"),"tree":text("rev-parse","HEAD^{tree}"),
              "jar_sha256":path_hash(ROOT/"fabric/build/libs/ai-villages-0.1.0.jar"),"native_cases":results,
              "module_tests":{k:len(v) for k,v in java.items()},"j04_full_stage":"NOT_QUALIFIED"}
    (root/"courier-review.json").write_text(json.dumps(report,sort_keys=True,indent=2)+"\n")
    print("J04_COURIER_REVIEW "+json.dumps(report,sort_keys=True))


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
