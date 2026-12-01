"""Independently reconcile J02 XML, original Job records, native inventory and real client events."""
import base64
from collections import Counter
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
from xml.etree import ElementTree
from zipfile import ZipFile

from docs_check import audit as docs_audit
from ownership import audit as ownership_audit
from prerequisites import CONTRACT, HERE, ROOT, digest, read, require, text, validate, validate_j01, validate_j02
from run_j02 import D_FIXTURE, NATIVE, verify_package
from verify import MODULES, gradle_identities, invocation_label, json_lines, path_hash, python_cases, xml_cases
from verify_j01 import native as registration_native, phase as client_phase

ITEM = "minecraft:iron_ingot"
TAG = "cognitivecraft_deposit_evidence"
PREFIX = "/aivillage kernel logistics "


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def jobs(path):
    lines = path.read_bytes().splitlines(keepends=True)
    header = json.loads(lines[0])
    require(header["schema"] == 5 and header["sha256"] == digest(b"".join(lines[1:]))
            and header["records"] == len(lines)-1, "Durable Jobs envelope differs")
    rows = [json.loads(line) for line in lines[1:]]
    require(all(row["kind"] == "job" for row in rows) and len({row["id"] for row in rows}) == len(rows),
            "Unrelated or duplicated durable Jobs")
    return header["world"], {row["id"]: row for row in rows}


def journal(file, world):
    previous = digest(world.encode())
    intents, effects = {}, {}
    operations = set()
    for line in file.read_bytes().splitlines(keepends=True):
        frame = json.loads(line)
        require(frame.pop("previous") == previous and line.endswith(b"\n"), "Native journal ancestry mismatch")
        previous = digest(line)
        token = frame["token"]
        if frame["kind"] == "prepare":
            require(token not in intents and frame["operation"] not in operations, "Repeated original effect")
            intents[token] = frame
            operations.add(frame["operation"])
        else:
            require(frame["kind"] == "result" and token in intents and token not in effects
                    and frame["intent"] == digest(canonical(intents[token])), "Unmatched native result")
            effects[token] = frame
    return intents, effects


def binds(intent, row, attempt):
    require(intent["root"] == row["id"] and intent["attempt"] == attempt["id"] and intent["generation"] == attempt["generation"]
            and intent["choice"] == digest(canonical(row["request"]["request"])), "Original native Job/effect provenance differs")
    require(intent["step"] and intent["operation"] and len(intent["method"]) == 64, "Native effect identity missing")


def native(root, identity, plan, image):
    info = read(root / "identity.json")
    require(all(info[k] == v for k, v in identity.items()) and info["seed"] == plan["seeds"]["host"]
            and info["runtime_image"] == image and info["installed"]["ai-villages-0.1.0.jar"] == identity["jar_sha256"]
            and info["installed"][NATIVE.name] == path_hash(ROOT / NATIVE) and read(root / "exit.json")["status"] == 0,
            "Wrong J02 Minecraft, release or test host")
    for dep, sha in info["runtime"].items():
        require(path_hash(ROOT / dep) == sha, "Native runtime byte identity differs")
    cases = list(ElementTree.parse(root / "native-results.xml").getroot().iter("testcase"))
    require(Counter(x.get("name") for x in cases) == Counter((plan["native_case"], "minecraft:always_pass"))
            and all(all(x.find(tag) is None for tag in ("error","failure","skipped")) for x in cases),
            "Missing, duplicated or failing J02 GameTest")
    frames = json_lines(root / "native.jsonl")
    require([f["event"] for f in frames] == plan["native_frames"]
            and all(f["case"] == "J02-GT01" and f["seed"] == plan["seeds"]["game_test_engine"] for f in frames)
            and all(a["tick"] < b["tick"] for a, b in zip(frames, frames[1:])), "Native case schedule or time changed")
    if len({(f["principal"],f["carrier"],f["recipient"]) for f in frames}) != 1:
        raise ValueError("Native GameTest participant changed")
    by_event = {row["event"]: row for row in frames}
    for name, expected in plan["host_vectors"].items():
        require(by_event[name]["native_vector"] == expected, "Native stock conservation failed at " + name)
    come_start, come_end, follow_start, follow_end = frames[:4]
    require(math.dist(come_start["actor_position"], come_end["actor_position"]) >= 3
            and math.dist(come_end["captured"], come_end["actor_position"]) <= 1.6
            and math.dist(come_end["player_position"], come_end["actor_position"]) > 4, "COME did not move to the captured point")
    require(math.dist(follow_start["actor_position"], follow_end["actor_position"]) >= 2
            and math.dist(follow_end["actor_position"], follow_end["player_position"]) <= 4.5
            and follow_end["usage"]["ELAPSED_TICKS"] == plan["bounds"]["follow_ticks"] + 1, "FOLLOW did not complete its finite native service")
    world, rows = jobs(root / "jobs.jsonl")
    intents, effects = journal(root / "phases.jsonl", world)
    committed = read(root / "journal-required.json")
    raw_journal = (root / "phases.jsonl").read_bytes()
    require(committed["world"] == world and committed["bytes"] == len(raw_journal)
            and committed["head"] == digest(raw_journal.splitlines(keepends=True)[-1]), "Native journal tail is uncommitted")
    roots = {frame["root"] for frame in frames[1::2]}
    require(len(roots) == 4 and set(rows) == roots, "The native scenario lost or multiplied its four original Jobs")
    for first, final in zip(frames[::2], frames[1::2]):
        row = rows[final["root"]]
        attempt, = row["attempts"]
        require(first["root"] == final["root"] and row["state"] == "SUCCEEDED"
                and row["request"]["principal"] == first["principal"] == final["owner"]
                and attempt["worker"]["entity"] == final["carrier"] and attempt["generation"] == final["generation"]
                and attempt["id"] == final["attempt"] and attempt["credited"] == final["credited"] == 0
                and attempt["effects"] == final["effects"] >= 1 and attempt["usage"] == final["usage"]
                and "settled=0" in final["status"]
                and all(0 <= usage <= final["allowance"][key] for key, usage in final["usage"].items()),
                "Wrong original owner, effect ledger, credit or allowance on native finish")
        relevant = [(intent, effects[token]) for token, intent in intents.items() if intent["root"] == row["id"]]
        expected = {"courier-end": ["WITHDRAW","DEPOSIT"], "handoff-end": ["DEPOSIT"]}.get(final["event"], [])
        require([intent["phase"] for intent, _ in relevant] == expected, "Native mutation schedule differs")
        for intent, result in relevant:
            binds(intent, row, attempt)
            require(result["status"] == "APPLIED" and len(result["after"]) == len(intent["before"]) == 2
                    and any(a["slots"] != b["slots"] for a, b in zip(result["after"], intent["before"])),
                    "Native inventory effect had no attributed change")
        if relevant:
            require(final["evidence"]["id"] == "journal-live:" + digest(canonical(relevant[-1][1])),
                    "Native completion does not cite its acknowledged effect")
    require(len(intents) == len(effects) == 3, "Native GameTest effect count differs")
    return {"roots": len(roots), "observations": len(frames), "acknowledged_inventory_effects": len(effects)}


def saved_chunk(region, x, z, output):
    raw = region.read_bytes()
    offset = 4 * ((x % 32) + (z % 32) * 32)
    sector = int.from_bytes(raw[offset:offset+3], "big")
    start = sector * 4096
    size = int.from_bytes(raw[start:start+4], "big")
    data = raw[start:start+4+size]
    require(sector >= 2 and size >= 2 and len(data) == size+4 and data[4] == 2, "Saved native region chunk missing")
    output.write_text(json.dumps({"native_chunk_base64": base64.b64encode(data).decode(),
                                  "native_chunk_sha256": digest(data)}) + "\n")
    decoder = r"""import json,sys
from native_nbt import decode
from pathlib import Path
def encode(value):
    return list(value) if isinstance(value,bytes) else str(value)
print(json.dumps(decode(Path(sys.argv[1])),default=encode))
"""
    return json.loads(subprocess.check_output(["python3", "-c", decoder, str(output)], cwd=ROOT / "e2e/parallel_d"))


def inventory(row, field):
    return sum(stack.get("count", stack.get("Count", 0)) for stack in row.get(field, []) if stack.get("id") == ITEM)


def connected(root, identity, events, plan):
    ids = read(root / "logistics-identities.json")
    players, entity_ids = ids["players"], ids["entities"]
    require(ids["item"] == ITEM and ids["seed"] == plan["seeds"]["client"]
            and set(players) == set(entity_ids) == {"PlayerA", "PlayerB"}
            and len(set(players.values()) | set(entity_ids.values()) | set(ids["citizens"].values()) | set(ids["storage"])) == 8,
            "Client and participant identities swapped or duplicated")
    commands = [e["data"] for e in events if e["kind"] == "command"]
    for player in players:
        raw = Counter(e["data"]["text"] for e in json_lines(root/"clients"/player/"events.jsonl") if e["kind"] == "feedback")
        expected = Counter(e["feedback"] for e in commands if e["player"] == player and
                           (e["text"].startswith(PREFIX) or "job-cancel" in e["text"]))
        require(expected and all(raw[key] >= count for key, count in expected.items()), "Missing live client responses")
    frames = {name: read(root/(name+".json")) for name in plan["client_vectors"]}
    for name, vector in plan["client_vectors"].items():
        frame = frames[name]
        state = frame["observed"]
        actor = {a["uuid"]: a["inventory"].get(ITEM,0) for a in state["actors"]}
        observed = [state["containers"]["2,201,8"].get(ITEM,0), actor[entity_ids["PlayerA"]],
                    state["containers"]["15,201,8"].get(ITEM,0), actor[entity_ids["PlayerB"]]]
        require(frame["counts"] == vector == observed and set(state["players"]) == set(players), "Wrong native connected stock sample")
    require(all(a["observed"]["gameTick"] < b["observed"]["gameTick"] for a, b in zip(frames.values(), list(frames.values())[1:])),
            "Native connected snapshots do not show the original sequence")
    end = frames["after"]["statuses"]
    a, contender, b = (end[key] for key in ("original","contender","other_actor"))
    require(a["owner"] == contender["owner"] == players["PlayerA"] and b["owner"] == players["PlayerB"]
            and a["state"] == "INTERRUPTED" and a["custody"] == "RECONCILIATION_REQUIRED"
            and int(a["effects"]) >= 1 and a["acknowledged"] == "1"
            and contender["state"] == "FAILED" and contender["reason"] == "ACTOR_UNAVAILABLE" and contender["effects"] == "0"
            and b["state"] == "FAILED" and b["reason"] == "RESOURCE_MISSING" and b["acknowledged"] == "0"
            and all(x["fulfilled"] == x["settled"] == "0" for x in (a,contender,b)), "Connected cancellation or competing Job provenance differs")
    require(len([c for c in commands if c["player"] == "PlayerA" and c["text"].startswith(PREFIX+"transfer-existing ")
                 and c["feedback"].startswith("Logistics admitted=true job="+a["job"])]) == 2,
            "Duplicate client proposal did not return the one root twice")
    cancel = "/aivillage kernel job-cancel " + a["job"]
    require(any(c["player"] == "PlayerA" and c["text"] == cancel and "cancellation=true" in c["feedback"] for c in commands)
            and any(c["player"] == "PlayerB" and c["text"] == cancel and "unavailable in your scope" in c["feedback"] for c in commands)
            and any(c["player"] == "PlayerB" and c["text"].startswith(PREFIX+"come ") and "unavailable in your scope" in c["feedback"] for c in commands)
            and any(c["player"] == "PlayerA" and c["text"].endswith("inspect "+ids["storage"][1]) and c["feedback"] == "Storage unavailable" for c in commands),
            "Expected foreign control and inspect refusals were missing")
    world, rows = jobs(root/"saved-owners/jobs/v1/state.jsonl")
    require(set(rows) == {a["job"],contender["job"],b["job"]}, "Wrong durable connected Job inventory")
    original = rows[a["job"]]
    attempt, = original["attempts"]
    require(original["request"]["principal"] == players["PlayerA"] and original["cancellationOutcome"] == "CANCELLED"
            and attempt["id"] == a["attempt"] and attempt["effects"] == int(a["effects"]) and attempt["uncertain"] is True,
            "Original durable cancellation/custody evidence differs")
    intents, effects = journal(root/"saved-owners/recipe-evidence/phases.jsonl",world)
    original_tokens = [token for token, intent in intents.items() if intent["root"] == a["job"]]
    token, = original_tokens
    binds(intents[token], original, attempt)
    require(intents[token]["phase"] == "WITHDRAW" and effects[token]["status"] == "APPLIED"
            and len([r for r in effects.values() if r["status"] == "APPLIED"]) == 1, "Extra live native transfer after stop")
    final_state = frames["after"]["observed"]
    carrier = next(actor for actor in final_state["actors"] if actor["uuid"] == entity_ids["PlayerA"])
    witnesses = root/"saved-participants"
    blocks = saved_chunk(witnesses/"region.mca",0,0,witnesses/"containers-chunk.json")["block_entities"]
    source = next(row for row in blocks if [row["x"],row["y"],row["z"]] == [2,201,8])
    destination = next(row for row in blocks if [row["x"],row["y"],row["z"]] == [15,201,8])
    x, _, z = carrier["pos"]
    from uuid import UUID
    expected = UUID(carrier["uuid"]).bytes
    entities = saved_chunk(witnesses/"entities.mca", math.floor(x)//16, math.floor(z)//16, witnesses/"carrier-chunk.json")["Entities"]
    saved_carrier = next(row for row in entities if bytes(row.get("UUID",[])) == expected)
    require([inventory(source,"Items"),inventory(saved_carrier,"Inventory"),inventory(destination,"Items")] == [6,7,2]
            and all(TAG in row and digest(token.encode()) in str(row[TAG]) for row in (source,saved_carrier)),
            "Saved participant cargo or original effect markers differ")
    return {"distinct_clients": 2, "original_root": a["job"], "attributed_effect": token, "saved_stock": [6,7,2],
            "same_actor_refusals": 1, "independent_competitors_refused": 1, "settled": 0}


def regressions(root, identity, plan):
    code = r"""import json,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from review_d_storage import EVENTS, physical, xml, verify_adapters, verify_acl, verify_order, performance, saved_entities
from mobility_oracle import native as mobility
from follow_oracle import native as follow
from delivery_oracle import native as delivery
from handoff_oracle import native as handoff
from common import read,require,sha
from zipfile import ZipFile
root=Path(sys.argv[2]); identity=json.loads(sys.argv[3]); fixture=Path(sys.argv[4]); plan=json.loads(sys.argv[5])
base=sys.argv[6]; native=root/'d-regression/native'; observed=read(native/'identity.json')
require(observed['identity']==identity and observed['fixture_sha256']==sha(fixture) and observed['seed']==plan['seeds']['regression'],'D identity changed')
phases=observed['phases']
require([r['phase'] for r in phases]==plan['native_regression_phases'],'D native repeat/missing case')
frames={}
for row in phases:
    p=row['phase']; selected=native/p/'selected-fixture.jar'
    require(row['release_sha256']==(base if p=='baseline' else identity['jar_sha256']) and sha(selected)==row['selected_fixture_sha256'],'D installed identity differs')
    if p=='courier-crash-write':
        require(row['exit']==-9 and row['termination']['kind']=='SIGKILL' and row['termination']['sentinel_sha256']==sha(native/p/'evidence/kill-ready.json'),'D crash control not observed')
    else:
        require(row['exit']==0,'D native runtime failed')
        xml(native/p/'native-results.xml',p)
    with ZipFile(fixture) as original, ZipFile(selected) as observed_fixture:
        require(original.namelist()==observed_fixture.namelist(),'D fixture inventory differs')
        desc=json.loads(original.read('fabric.mod.json')); desc['entrypoints']['fabric-gametest']=[row['entrypoint']]
        desc['mixins']=[] if p=='baseline' else ['parallel-d-save-fixture.mixins.json']
        require(json.loads(observed_fixture.read('fabric.mod.json'))==desc and
                all(original.read(n)==observed_fixture.read(n) for n in original.namelist() if n!='fabric.mod.json'),'D fixture bytes differ')
    if p in EVENTS:
        raw=[json.loads(l) for l in (native/p/'evidence/observations.jsonl').read_text().splitlines()]
        require([r['event'] for r in raw]==EVENTS[p] and all(r['case']==row['case'] for r in raw),'D lost native observation')
        frames[p]={r['event']:r for r in raw}
physical(frames)
for p in ('reload-write','reload-read'):
    saved={(b['x'],b['y'],b['z']):b['cognitivecraft_storage_v1'] for b in saved_entities(native/p/'saved-chunk.json') if 'cognitivecraft_storage_v1' in b}
    for frame in frames[p].values():
        row=frame['native'][0]
        require(saved[(row['x'],row['y'],row['z'])]=={'version':1,'incarnation':row['incarnation'],'generation':row['marker_generation']},'D saved marker changed')
print(json.dumps({'processes':len(phases),'storage':verify_adapters(native/'adapters'),'acl':verify_acl(root/'d03-acl'),
    'resolution':verify_order(root/'d04-resolution'),'come':mobility(native/'come'),'follow':follow(native/'follow'),
    'courier':delivery(native),'handoff':handoff(native/'handoff'),
    'performance':performance(read(root/'d01-frozen-perf-baseline.json'),read(native/'performance/evidence/performance.json'))}))
"""
    return json.loads(subprocess.check_output(["python3", "-c", code, str(HERE), str(root), json.dumps(identity),
                                              str(ROOT / D_FIXTURE), json.dumps(plan), validate_j01()["jar_sha256"]],
                                             cwd=ROOT / "e2e/parallel_d"))


def verify(root, source, tree, jar, docs_root):
    require((source, tree) == (text("rev-parse", "HEAD"), text("rev-parse", "HEAD^{tree}")), "Wrong qualification source")
    lock = validate()
    predecessor = validate_j02()
    plan, prior = read(HERE/"j02-plan.json"), read(HERE/"stage-plan.json")
    previous_receipt = verify_package(root, predecessor)
    ownership, docs = ownership_audit(jar=jar, stage="J02"), docs_audit(docs_root, stage="J02")
    run = int(os.environ["GITHUB_RUN_ID"]) if os.getenv("GITHUB_RUN_ID") else None
    identity = {"source_sha": source, "tree_sha": tree, "jar_sha256": path_hash(jar), "workflow_run": run,
                "attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]) if run else None}
    require(read(root/"identity.json") == identity, "Collection identity changed")
    suite = {module: xml_cases(root/"module-xml"/module) for module in MODULES}
    owned = [name for cls,name in suite["core"] if cls == plan["unit_class"]]
    require(Counter(owned) == Counter(plan["junit_tests"]), "J02-U01 exact test inventory differs")
    counts = gradle_identities(root/"module-xml",root,suite)
    require(counts == {module: previous_receipt["module_tests"][module] + (len(owned) if module=="core" else 0) for module in MODULES},
            "An inherited JVM regression is missing or duplicated")
    inherited = sorted((module, cls, invocation_label(name)) for module, cases in suite.items() for cls, name in cases
                       if cls not in {plan["unit_class"], read(HERE/"j01-plan.json")["unit_class"],
                                      "dev.aivillages.fabric.joint.CombinedCompilationTest"})
    require(digest(json.dumps(inherited, separators=(",", ":")).encode()) == prior["inherited_xml_inventory_sha256"], "Frozen prior module test identities differ")
    tests = python_cases(root/"python.log",prior)
    require((root/"d-storage-policy-regressions.log").read_text().count(" ... ok\n") == 8, "Affected frozen D policy tests missing")
    image = read(root/"runtime-image.json")[0]["Id"]
    require(any(prior["frozen_native_image"].split("@")[1] in digest for digest in read(root/"base-image.json")[0]["RepoDigests"]),
            "Docker base image changed")
    native_result = native(root/"gametest",identity,plan,image)
    _, _, baseline = client_phase(root/"client-baseline",predecessor,identity,plan,image)
    _, events, candidate = client_phase(root/"client-candidate",identity,identity,plan,image)
    require(candidate["p99"] <= max(150,baseline["p99"]*3), "Frozen client performance bound exceeded")
    client_result = connected(root/"client-candidate",identity,events,plan)
    prior_registration = registration_native(root/"j01-registration-regression/gametest",identity,read(HERE/"j01-plan.json"),image)
    regression = regressions(root,identity,plan)
    raw = {path.relative_to(root).as_posix(): path_hash(path) for path in sorted(root.rglob("*"))
           if path.is_file() and path.name != "qualified.json" and
           ("game" not in path.relative_to(root).parts or path.suffix in {".jar",".log",".properties"})}
    report = {"stage":"J02","owner":"J","gate_status":"OWNED_GATES_PASS",**identity,**docs,
            "predecessor":predecessor["source_sha"],"base_sha":lock["integration_base_sha"],"contract_sha256":CONTRACT,
            "ownership":ownership,"required_cases":plan["case_status"],"module_tests":counts,"python_tests":tests,
            "native":native_result,"connected":client_result,"registration_regression":prior_registration,
            "affected_d_regressions":regression,"performance_ms_per_tick":{"baseline":baseline,"candidate":candidate},
            "runtime_image":image,"production_activation":"SERVER_OPT_IN","raw_digests":raw}
    saved = root/"review-input.json"
    saved.write_text(json.dumps({"module_tests":counts,"source":source,"tree":tree,"jar":identity["jar_sha256"],
                                 "native":native_result,"connected":client_result},indent=2)+"\n")
    raw["review-input.json"] = path_hash(saved)
    return report
