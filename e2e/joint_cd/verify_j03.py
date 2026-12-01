"""Reconcile the independent native, Job journal, saved inventory and connected-client evidence."""
import base64
from collections import Counter
import json
import os
from xml.etree import ElementTree

from docs_check import audit as docs_audit
from ownership import audit as ownership_audit
from prerequisites import CONTRACT, HERE, ROOT, digest, read, require, text, validate, validate_j02, validate_j03
from run_j03 import NATIVE, verify_package
from verify import MODULES, gradle_identities, invocation_label, json_lines, path_hash, percentiles, python_cases, xml_cases
from verify_j01 import native as registration_native, phase as client_phase
from verify_j02 import connected as logistics_connected, journal, native as logistics_native, regressions, saved_chunk

PREFIX = "/aivillage kernel assistance "
PHASES = ["WITHDRAW", "CRAFT", "DEPOSIT"]
TAG = "cognitivecraft_deposit_evidence"


def job(file):
    lines = file.read_bytes().splitlines(keepends=True)
    h = json.loads(lines[0])
    require(h["schema"]==6 and h["records"]==len(lines)-1==1
            and h["sha256"]==digest(b"".join(lines[1:])),"Invalid original Jobs envelope")
    r = json.loads(lines[1])
    require(r["kind"]=="job" and r["schema"]==5 and r["id"]==r["submission"],"Original Job row differs")

    parts = r["assistance"]["dialogue"]
    encoded = "".join(parts)
    data = base64.b64decode(encoded,validate=True)
    require(parts==[encoded[i:i+768] for i in range(0,len(encoded),768)]
            and base64.b64encode(data).decode()==encoded and len(parts)<=16,"Invalid preserved C dialogue encoding")
    r["assistance"]["dialogue"] = json.loads(data)
    return h["world"],r


def assert_same_job(first,last):
    require(all(first[key]==last[key] for key in ("id","submission","request","allowance"))
            and first["state"]=="WAITING" and last["state"]=="SUCCEEDED" and last["revision"]>first["revision"]
            and first["attempts"]==[] and first["activity"]["steps"]==[]
            and len(last["attempts"])==len(last["activity"]["steps"])==len(last["activity"]["checkpoints"])==1
            and all(last["usage"].get(k,0)>=v for k,v in first["usage"].items()),"Original Job, demand or allowances changed")
    a,b = first["assistance"],last["assistance"]
    require(all(a[k]==b[k] for k in ("storage","bindingGeneration","topology","item","components","minimumStock"))
            and a["dialogue"]["phase"]=="AWAITING_REPLY" and b["dialogue"]["phase"]=="CLOSED"
            and a["dialogue"]["question"]==b["dialogue"]["question"]
            and a["dialogue"]["audience"]==b["dialogue"]["audience"]
            and b["dialogue"]["reply_rounds"]==1,"Original question, replay state or binding changed")


def recipe(row,world,path,plan):
    step, = row["activity"]["steps"]
    attempt, = row["attempts"]
    receipts = attempt["resourceReceipts"]
    require(step["attempt"]==attempt["id"] and attempt["generation"]==row["generation"]
            and attempt["credited"]==4 and attempt["effects"]>=3 and not attempt["uncertain"]
            and attempt["allowance"]["deadline"]<=row["allowance"]["deadline"]
            and all(attempt["allowance"]["maxima"].get(k,0)>=amount for k,amount in attempt["usage"].items())
            and [r["stage"] for r in receipts]==PHASES and receipts[-1]["quantity"]==4
            and all(r["run"]==attempt["id"] for r in receipts),"Native attempt or remaining demand differs")
    intents,results = journal(path,world)
    chosen = [(token,r) for token,r in intents.items() if r["root"]==row["id"]]
    require([r["phase"] for _,r in chosen]==PHASES,"Native effects were omitted, replayed or reordered")
    for (token,intent),receipt in zip(chosen,receipts):
        actual = results[token]
        require(intent["attempt"]==attempt["id"] and intent["generation"]==attempt["generation"]
                and intent["operation"]==receipt["operation"] and intent["step"]==step["id"]
                and intent["method"]==plan["production_method"] and intent["choice"]==receipt["choice"]["digest"]
                and receipt["choice"]["journal"]==token and actual["status"]=="APPLIED"
                and len(intent["before"])==len(actual["after"])
                and any(a["slots"]!=b["slots"] for a,b in zip(intent["before"],actual["after"])),
                "Native inventory effect lacks original custody or production binding")
    required = read(path.parent.parent/"recipe-evidence-required.json") if path.name=="phases.jsonl" and path.parent.name=="recipe-evidence" else read(path.parent/"journal-required.json")
    raw = path.read_bytes()
    require(required["world"]==world and required["bytes"]==len(raw)
            and required["head"]==digest(raw.splitlines(keepends=True)[-1]),"Unacknowledged recipe journal tail")
    return {"original_root":row["id"],"attempt":attempt["id"],"credit":attempt["credited"],
            "original_deadline":row["allowance"]["deadline"],"operations":[r["operation"] for _,r in chosen],
            "journal_tokens":[token for token,_ in chosen]}


def native(root,identity,plan,image):
    info = read(root/"identity.json")
    require(all(info[k]==v for k,v in identity.items()) and info["seed"]==plan["seeds"]["host"]
            and info["runtime_image"]==image and "PLAYER_ASSISTANCE" in info["flags"]
            and info["installed"]["ai-villages-0.1.0.jar"]==identity["jar_sha256"]
            and info["installed"][NATIVE.name]==path_hash(ROOT/NATIVE) and read(root/"exit.json")["status"]==0,
            "Wrong native Java, fixture or release")
    for p,sha in info["runtime"].items():
        require(path_hash(ROOT/p)==sha,"Changed SDK bytes")
    cases = list(ElementTree.parse(root/"native-results.xml").getroot().iter("testcase"))
    require(Counter(x.attrib["name"] for x in cases)==Counter((plan["native_case"],"minecraft:always_pass"))
            and all(all(x.find(tag) is None for tag in ("error","failure","skipped")) for x in cases),"Missing or failed exact native J03 test")
    rows = json_lines(root/"native.jsonl")
    require([f["event"] for f in rows]==plan["native_frames"] and [f["stock"] for f in rows]==plan["host_vectors"]
            and all(f["case"]=="J03-GT01" and f["seed"]==plan["seeds"]["game_test_engine"] for f in rows)
            and all(a["tick"]<b["tick"] for a,b in zip(rows,rows[1:])),"Native shortage, wrong stock or exact supply schedule differs")
    keys=("root","owner","citizen","entity","question","storage","item","deadline")
    require(len({tuple(f[k] for k in keys) for f in rows})==1,"Native question or root identity changed")
    final=rows[-1]
    require(all(f["waiting"] and f["credit"]==f["effects"]==0 and f["remaining"]==4 and not f["attempts"]
                and f["generation"]==rows[0]["generation"] and f["budget"]==final["budget"] and f["usage"]==rows[0]["usage"]
                for f in rows[:-1]) and rows[1]["revision"]==rows[0]["revision"]+1
            and rows[2]["observed_ms"]>=rows[1]["recheck_due_ms"]
            and final["credit"]==4 and final["remaining"]==0 and not final["waiting"],"A player claim affected Jobs or credit")
    world,row=job(root/"jobs.jsonl")
    q=row["assistance"]["dialogue"]["question"]["body"]
    require(final["root"]==row["id"] and final["owner"]==row["request"]["principal"] and final["question"]==q["question_id"]
            and final["entity"]==row["attempts"][0]["worker"]["entity"] and final["budget"]==row["allowance"]["maxima"]
            and row["assistance"]["dialogue"]["reply_rounds"]==2,"Native observations and original Jobs disagree")
    return {**recipe(row,world,root/"phases.jsonl",plan),"observations":len(rows),"wrong_items_and_false_claim":"REFUSED_EXPECTED"}


def waiting_perf(root,plan):
    data=read(root/"waiting-ticks.json")
    expected=plan["performance"]
    require(len(data)==expected["samples_per_phase"] and len({f["pid"] for f in data})==1
            and all(f["players"]==expected["clients"] for f in data)
            and all(a["tick"]<b["tick"] and a["gameTick"]<b["gameTick"] and a["time"]<b["time"] for a,b in zip(data,data[1:])),
            "Paired waiting measurement differs")
    return percentiles([(b["time"]-a["time"])/(b["tick"]-a["tick"]) for a,b in zip(data,data[1:])])


def inventory(row,item):
    return sum(s.get("count",s.get("Count",0)) for s in row.get("Items",()) if s["id"]==item)


def connected(root,events,plan):
    ids=read(root/"participants.json")
    players=[json_lines(root/"clients"/name/"events.jsonl") for name in ("PlayerA","PlayerB")]
    require(len({ids[k] for k in ("player","other","citizen","entity","storage")})==5
            and all(any(e["kind"]=="play" and e["data"]["uuid"]==principal for e in raw)
                    for raw,principal in zip(players,(ids["player"],ids["other"]))),"Actual separate client principals required")
    worlds=[job(root/(label+"-jobs.jsonl")) for label in plan["client_frames"]]
    world,waiting=worlds[0]
    final=worlds[-1][1]
    require(all(w==world for w,_ in worlds) and waiting==worlds[1][1],"Inventory input changed A state before re-observation")
    assert_same_job(waiting,final)
    material=waiting["assistance"]["item"]
    root_id=waiting["id"]
    q=waiting["assistance"]["dialogue"]["question"]["body"]
    require(q["blocker"]["requirements"][0]["missing"]==2 and waiting["request"]["principal"]==ids["player"]
            and waiting["assistance"]["storage"]==ids["storage"] and final["attempts"][0]["worker"]["entity"]==ids["entity"],
            "Original caller, exact question or worker differs")
    cmds=[(i,e["data"]) for i,e in enumerate(events) if e["kind"]=="command"]
    start,=[(i,c) for i,c in cmds if c["text"].startswith("/aivillage kernel production-activity ")]
    pending=PREFIX+f"{root_id} {q['question_id']} {q['dialogue_revision']} done"
    replies=[c for _,c in cmds if c["text"]==pending]
    require(root_id in start[1]["feedback"] and len(replies)==2
            and any(x["player"]=="PlayerA" and x["feedback"]=="Assistance inventory check pending" for x in replies)
            and any(x["player"]=="PlayerB" and "unavailable" in x["feedback"] for x in replies)
            and not any(e["kind"]=="fixture-setup" for e in events[start[0]:]),"Repeat request, foreign control or post-admission console edit")
    texts=[[e["data"]["text"] for e in p if e["kind"]=="feedback"] for p in players]
    asked=[i for i,t in enumerate(texts[0]) if t.startswith("Assistance WAITING_FOR_PLAYER root="+root_id)]
    resumed="Assistance CONTINUING root="+root_id+" remaining=4"
    require(len(asked)==1 and texts[0].count(resumed)==1 and asked[0]<texts[0].index(resumed)
            and not any("Assistance WAITING_FOR_PLAYER" in t for t in texts[1]),"Missing, duplicated or foreign connected prompt")
    menu,=[e["data"] for e in events if e["kind"]=="assistance-inventory-input"]
    slot,=[s for s in menu["menu"]["slots"] if s["slot"]==menu["slot"]]
    require(menu["player"]=="PlayerA" and menu["result"]["clicked"]==menu["slot"]
            and menu["menu"]["menu"]>0 and slot["playerInventory"] and slot["item"]==material and slot["count"]==2,
            "Ordinary native client inventory input missing")
    show=lambda point: ",".join(map(str,ids[point]))
    samples=[]
    calls=set()
    for name in plan["client_frames"]:
        server=read(root/(name+"-server.json"))
        client=read(root/(name+"-client.json"))
        samples.append([server["containers"].get(show("source"),{}).get(material,0),
                        sum(s["count"] for s in client["slots"] if s["playerInventory"] and s["item"]==material),
                        server["containers"].get(show("destination"),{}).get("minecraft:stick",0)])
        calls.add((server["needleCalls"],server["generationCalls"]))
    require(samples==plan["client_vectors"] and len(calls)==1
            and any(e["kind"]=="acknowledged-world-checkpoint" for e in events),"Native supply, output, no-model or save witness missing")
    raw=saved_chunk(root/"region.mca",0,0,root/"saved-assistance-chunk.json")["block_entities"]
    boxes={(r["x"],r["y"],r["z"]):r for r in raw}
    source,destination=(boxes[tuple(ids[key])] for key in ("source","destination"))
    effects=recipe(final,world,root/"server/game/world/data/cognitivecraft/recipe-evidence/phases.jsonl",plan)
    require(inventory(source,material)==0 and inventory(destination,"minecraft:stick")==4
            and digest(effects["journal_tokens"][0].encode()) in str(source.get(TAG))
            and digest(effects["journal_tokens"][-1].encode()) in str(destination.get(TAG)),
            "Saved participant contents or original effect markers differ")
    return {**effects,"distinct_clients":2,"native_supply":2,"saved_sticks":4,"original_submissions":1,"private_scope_refusals":1}


def verify(root,source,tree,jar,docs_root):
    require((source,tree)==(text("rev-parse","HEAD"),text("rev-parse","HEAD^{tree}")),"Wrong qualification source")
    lock,pin=validate(),validate_j03()
    plan,j02,j00=(read(HERE/(name+".json")) for name in ("j03-plan","j02-plan","stage-plan"))
    prior=verify_package(root,pin)
    seed=read(root/"seed-identity.json")
    require(seed["archive"]==plan["qualified_method_archive"] and seed["method"]==plan["production_method"]
            and all(path_hash(root/"seed-skills"/name)==sha for name,sha in seed["skill_files"].items()),"I00 method bytes changed")
    ownership,docs=ownership_audit(jar=jar,stage="J03"),docs_audit(docs_root,stage="J03")
    run=int(os.environ["GITHUB_RUN_ID"]) if os.getenv("GITHUB_RUN_ID") else None
    identity={"source_sha":source,"tree_sha":tree,"jar_sha256":path_hash(jar),"workflow_run":run,
              "attempt":int(os.environ["GITHUB_RUN_ATTEMPT"]) if run else None}
    require(read(root/"identity.json")==identity,"Source, tree, JAR or workflow changed")
    suites={module:xml_cases(root/"module-xml"/module) for module in MODULES}
    new=[name for cls,name in suites["core"] if cls==plan["unit_class"]]
    require(Counter(new)==Counter(plan["junit_tests"]),"Exact J03-U01 test methods differ")
    counts=gradle_identities(root/"module-xml",root,suites)
    require(counts=={m:prior["module_tests"][m]+(len(new) if m=="core" else 0) for m in MODULES},"Inherited Java test count differs")
    ignored={plan["unit_class"],j02["unit_class"],read(HERE/"j01-plan.json")["unit_class"],"dev.aivillages.fabric.joint.CombinedCompilationTest"}
    inherited=sorted((m,c,invocation_label(n)) for m,rows in suites.items() for c,n in rows if c not in ignored)
    require(digest(json.dumps(inherited,separators=(",",":")).encode())==j00["inherited_xml_inventory_sha256"],
            "Frozen prior Java test identities differ")
    python_tests=python_cases(root/"python.log",j00)
    older=root/"j02-regression"
    require((older/"d-storage-policy-regressions.log").read_text().count(" ... ok\n")==8,"Missing frozen D policy tests")
    image=read(root/"runtime-image.json")[0]["Id"]
    require(any(j00["frozen_native_image"].split("@")[1] in sha for sha in read(root/"base-image.json")[0]["RepoDigests"]),
            "Pinned Docker image changed")
    observed=native(root/"gametest",identity,plan,image)
    phases={"seeds":plan["seeds"],"client_regression":plan["performance"]}
    _,_,baseline=client_phase(root/"client-baseline",pin,identity,phases,image)
    _,events,candidate=client_phase(root/"client-candidate",identity,identity,phases,image)
    wait={mode:waiting_perf(root/("client-"+mode),plan) for mode in ("baseline","candidate")}
    require(candidate["p99"]<=max(150,baseline["p99"]*3) and wait["candidate"]["p99"]<=max(150,wait["baseline"]["p99"]*3),
            "Connected native performance bound exceeded")
    client=connected(root/"client-candidate",events,plan)
    old_native=logistics_native(older/"gametest",identity,j02,image)
    _,old_events,old_perf=client_phase(older/"client-candidate",identity,identity,j02,image)
    _,_,old_base=client_phase(older/"client-baseline",validate_j02(),identity,j02,image)
    require(old_perf["p99"]<=max(150,old_base["p99"]*3),"Frozen J02 performance bound exceeded")
    checks={"J02-native":old_native,"J02-connected":logistics_connected(older/"client-candidate",identity,old_events,j02),
            "J01":registration_native(older/"j01-registration-regression/gametest",identity,read(HERE/"j01-plan.json"),image),
            "D":regressions(older,identity,j02)}
    raw={p.relative_to(root).as_posix():path_hash(p) for p in sorted(root.rglob("*"))
         if p.is_file() and p.name!="qualified.json" and not p.name.endswith(".lock")
         and ("game" not in p.relative_to(root).parts or p.suffix in {".jar",".log",".properties",".jsonl",".mca",".json"})}
    return {"stage":"J03","owner":"J","gate_status":"OWNED_GATES_PASS",**identity,**docs,
            "predecessor":pin["source_sha"],"base_sha":lock["integration_base_sha"],"contract_sha256":CONTRACT,
            "ownership":ownership,"required_cases":plan["case_status"],"module_tests":counts,"python_tests":python_tests,
            "native":observed,"connected":client,"regressions":checks,"performance_ms_per_tick":{
                "common":{"baseline":baseline,"candidate":candidate},"waiting":wait},
            "runtime_image":image,"production_activation":"SERVER_OPT_IN","raw_digests":raw}
