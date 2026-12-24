"""Post-admission selection and independent two-client W02 reconciliation."""
from pathlib import Path
import itertools
import secrets
import sys
import time

from oracle import (A, B, BOARD, RECIPES, Capture, action, after, canonical, catalog, eligible_stock,
                    gateway, job_proof, key, menus, need, one, phases, read, reconcile, records,
                    resolve, saved, sha, traffic)
from review import digest, pick, retain, seal, software, vault

LANES = ("chat", "typed", "shared")
CASES = "cases/W02-ADDRESS"
# Exclude the exposed wording, name pair and relay independent of the software freeze.
EXPOSED = frozenset({
    # Run 51457251094
    "b626b46dcfbabe4b77737db3479514f9edc8a347f5a92590514dfb84aefd019f",
    # Run 51411636158
    "d12f14190b9e87d415cfea741d6fd561d133a818af75f33f38ba9ce4be6a11fb",
    # Run 51348454034
    "1159ad73b39ea200b6e52021f8b65a286b7b18821afc54dd980579c8a8138013",
    # Run 51280045396
    "39123d7b1273dfb3e0e4f146a21906c1f8a89a7ee110dd7c092274a031103229",
    # Run 51254330638
    "ab0ebcd26960c4fbebd877671632aef3bb4ff15a25e5db218641cb96509c0ce0",
    # Run 51230021310
    "1fddc9c102fcc23543fa205b5e67fa4367b0678cc83e204b2e39aaaff58d739a",
    # Run 51128157012
    "0d3e4f7c837398cff366450e92fc46aebf4224f2e69b5d21c7adad7cf489e291",
    # Run 51091937487
    "228ce260cd7d4c911cde45fb8c1844d841baba121041b967669c68adfb72e85a",
    # Run 51059052990
    "b60e6cc3835942148793ce91e5c101f84f7623aef9485bd58b1afe74f1e425c2",
    # Run 51024603353
    "2f0b16d9bd3d4fe7b4c9727a7d6f4033260758cb59fd6de01390ec13a1d82dc6",
    # Run 50931186584
    "47da5949cb9d7a1d8eedcda48cf589e26a19a1027f3a119d6305180bbf7cd5bc",
    # Run 50883348419
    "31a29a6bc1266205b1a0edc6750c79c4e526195e99d9208811cb3fd6c878368a",
    # Run 50852264927
    "6ad4627b70ca2cba3e3d25ba46637b01ad0ec62f5a148ea6bced33a8613cf942",
    # Run 50825619798
    "69cad29736131b1be545e7a177b096b4b04a298adf34ba941eec1fe54f84bfc2",
    # Run 50806151786
    "332116eceb8523b683117aeeaf7747b86cc42a9c95ed36a40f3c6597e8f70233",
    # Run 50760125932
    "665e9e5c006662d91c64430ac6beeae56f5867b0a3aabb4f6eecf956d576cfb8",
    # Run 50739145458
    "43fd318e9e584b1983abeaf6221f235c314ba46097d58207f6eab024823e3cf8",
    # Run 50723620007
    "4e4844f7bd8940ca91f931164c5da961b1188817a198aba997674ac5822f9e02",
    # Run 50707040980
    "d859db50593722b81f5f69d788451459c83dab3401b2b23dc3cb7d9602fbf2f3",
    # Run 50688968100
    "3ad9cfe8462da74f7666d4a836d26231dcd9dd84b6ed4131c042a7af551ddeb3",
    # Run 50674791009
    "ddce5164637e62f21d498004794d2aa6741ee7c2a8bef2ad4cb6fad7c2817681",
    # Run 50658824252
    "eca3e356de24f249f5afca86666bce87a2232824d01821581422bf89ec3b16b3",
    # Run 50646333603 passed gameplay before the cumulative owner decision.
    "abb35c4b0fd4237c936d72da06fed44acb22432737a7a3a6a4fb0b87a193c234",
    "fb2946ea777df4878cb12c66f519dd0c2b73ec32e1c692f753636ac1fc66d7fa",  # 50000321669
})


def population(ends):
    return [dict(neighbor=other, rename=name, wording=verb, relay=pos)
            for (other, name), verb, pos in itertools.product(
                (("Adah", "Adan"), ("Ava", "Avi"), ("Aida", "Alda"), ("Adea", "Adia")),
                ("use", "please use"), ends)]


def freeze(folder, audit=False):
    blind = folder/"blind"
    w01 = read(blind/"review/result.json")
    need(w01["pass"] is True, "unverified admission")
    if not audit:
        _, sw = software(blind)
        need(sw == read(blind/"review/freeze.json")["software"], "W01 installation changed")
    request = w01["selected"]
    world = blind/"stopped/blind"
    methods = catalog(world)
    parent, = [entry["ref"] for cap,(entry, _) in methods.items() if cap.startswith("cognitivecraft:procedure/")]
    plank = methods[RECIPES[BOARD][3]][0]["ref"]
    access = records(world, "knowledge-access")
    legacy = {r["value"]["sha256"] for r in access if r["kind"] == "legacy-method"}
    grant = one(r["value"] for r in access if r["kind"] == "grant" and r["value"]["method"]["sha256"] == parent["sha256"])
    people = read(blind/"review-input.json")
    need(grant["learner"]["actor"]["entityId"] == people["entities"][A] and parent["sha256"] not in legacy
         and plank["sha256"] in legacy, "wrong sharing policy")
    initial = after(eligible_stock(), request)
    saved(world, initial, people["entities"])
    product, (source, *ends) = resolve(request["reuse"])
    need(initial[key(source)] == eligible_stock()[key(source)] and all(not initial[key(p)] for p in ends),
         "ineligible bindings")
    pool = [case for case in population(ends) if sha(canonical(case)) not in EXPOSED]
    need(len(pool) >= 2, "no fresh W02 selection and reserve")
    return {"manifest":digest(folder.parent/"freeze.json"), "w01":digest(blind/"review/result.json"),
            "parent":parent, "plank":plank, "product":product, "stock":initial, "source":source,
            "ends":ends, "pool":sha(canonical(pool)), "access":sha(canonical(access))}, pool


def draw(folder):
    frozen, pool = freeze(folder)
    retain(folder/"address-freeze.json", {"at":time.time_ns(), "inputs":frozen})
    stamp = digest(folder/"address-freeze.json")
    secret, spare = secrets.token_bytes(32), secrets.token_bytes(32)
    case = pick(pool, secret, b"W02"+bytes.fromhex(stamp))
    reserve = pick([r for r in pool if r != case], spare, b"reserve"+bytes.fromhex(stamp))
    private = vault(folder/"address")
    private.mkdir(mode=0o700)
    retain(private/"reserve.json", {"case":reserve, "opening":spare.hex()})
    retain(folder/"address-selection.json", {"freeze":stamp, "at":time.time_ns(), "selected":case,
           "opening":secret.hex(), "id":sha(canonical([frozen,case])), "reserve":seal(reserve,spare,stamp)})


def wire(events, name):
    text = f"aivillage kernel learned {name} "
    # The client can recycle a transaction ID immediately after its reply.
    # Bind each response to the outstanding request, preserving request order.
    ids = {e["data"]["transaction"] for e in events if e["kind"] == "suggestion-request"
           and e["data"]["text"].lstrip("/") == text}
    need(ids, "missing completion request")
    pending, results = {}, []
    for event in events:
        data = event["data"]
        if event["kind"] not in ("suggestion-request", "suggestion-response"):
            continue
        tx = data["transaction"]
        if tx not in ids:
            continue
        if event["kind"] == "suggestion-request":
            need(tx not in pending, "overlapping suggestion requests")
            if data["text"].lstrip("/") == text:
                pending[tx] = len(results)
                results.append(None)
            else:
                pending[tx] = None
        else:
            need(tx in pending, "unmatched suggestion response")
            index = pending.pop(tx)
            if index is not None:
                results[index] = data["values"]
    need(not pending, "missing suggestion response")
    return results


def feedback(events):
    return [e["data"]["text"] for e in events if e["kind"] == "feedback"]


def check(folder, report, audit):
    frozen, pool = freeze(folder, audit)
    selected = read(folder/"address-selection.json")
    stamp = digest(folder/"address-freeze.json")
    prior = read(folder/"address-freeze.json")
    case = pick(pool, bytes.fromhex(selected["opening"]), b"W02"+bytes.fromhex(stamp))
    need(frozen == prior["inputs"] and stamp == selected["freeze"] and prior["at"] <= selected["at"]
         and case == selected["selected"] and selected["id"] == sha(canonical([frozen,case])), "selection changed")
    root, blind = folder/"address", folder/"blind"
    if not audit:
        spare = read(vault(root)/"reserve.json")
        need(spare["case"] in pool and spare["case"] != case and
             seal(spare["case"], bytes.fromhex(spare["opening"]), stamp) == selected["reserve"], "reserve changed")
    capture = Capture(root, admission=blind)
    lock = read(folder.parent/"freeze.json")
    capture.check_runtime(lock, 3)
    need(selected["at"] < capture.spans[0][0]*1000000 and read(root/"metadata.json")["sourceCommit"] == lock["source"],
         "wrong source or late draw")
    people = capture.identity
    source, relay, product = frozen["source"], case["relay"], frozen["product"]
    target = one(p for p in frozen["ends"] if p != relay)
    parent, plank = frozen["parent"], frozen["plank"]
    methods = catalog(blind/"stopped/blind")
    private = "oak_planks-"+product.split(":")[1]+"-"+parent["sha256"][:12]
    shared = "oak_planks-"+plank["sha256"][:12]
    initial = records(blind/"stopped/blind", "knowledge-access")
    neighbor = case["neighbor"]
    writer = (root/"server/stdout.log").read_text(errors="replace")
    need(writer.count("PROCEDURE_EFFECT run=") == 12, "extra or missing effects")
    for index, lane in enumerate(LANES):
        who = B if lane == "shared" else A
        world = root/"stopped"/lane
        owner, stranger = capture.client(index, A), capture.client(index, B)
        name = case["rename"] if lane == "typed" else "Ada"
        values = wire(owner, name)
        need(all(private in v and shared in v for v in values)
             and any(private in t and shared in t for t in feedback(owner) if "Learned work" in t), "owner discovery")
        seen = wire(stranger, neighbor)
        replies = [t for t in feedback(stranger) if "Learned work" in t]
        need(shared in seen[0] and shared in replies[0] and all(private not in v for v in seen)
             and not any(parent["sha256"][:12] in t for t in feedback(stranger)), "foreign disclosure")
        if lane == "typed":
            need(wire(owner, "Ada")[0] and not wire(owner, "Ada")[-1] and
                 any("Citizen unavailable" in t for t in feedback(owner)), "old name still usable")
        if lane == "shared":
            applied = one(i for i, e in enumerate(stranger) if e["kind"] == "feedback"
                          and "personal-learning=APPLIED" in e["data"]["text"])
            revoked = stranger[applied + 1:]
            after_replies = feedback(revoked)
            need(not any(shared in v for v in wire(revoked, neighbor))
                 and any("Learned work" in t for t in after_replies)
                 and not any(shared in t for t in after_replies)
                 and sum("Choose an available method" in t for t in after_replies) >= 2,
                 "revocation failed")
        for foreign in (name, people["citizens"][A]):
            need(not any(wire(stranger, foreign)), "foreign completion")
        need(sum("Choose one available citizen" in t for t in feedback(stranger)) >= 2 and
             sum("Citizen unavailable" in t for t in feedback(stranger)) >= 2 and
             sum("Choose an available method" in t for t in feedback(stranger)) >= (4 if who == B else 2),
             "missing private or revoked denials")
        ref = parent if who == A else plank
        entry = methods[ref["capability"]][0]
        products = [BOARD, product] if who == A else [BOARD]
        stores = [source, relay, target] if who == A else [source, relay]
        record = read(root/CASES/(lane+".json"))
        proof, attempt = job_proof(world, record, who, people, entry, [ref,*entry["pinned"]],
                                   2 if who == A else 4, False)
        client = capture.client(index, who)
        command = {"chat":f"chat {name} {case['wording']} {private}", "typed":f"learned {name} {private}",
                   "shared":f"learned {neighbor} {shared}"}[lane]
        text = " ".join(map(str, ["/aivillage kernel",command,"from",*source,"to",*relay,
                                  *(["and",*target] if who == A else [])]))
        requests = [e for e in client if action(e, "command") and e["data"]["text"] == text]
        need(len(requests) == (2 if who == B else 1) and text == record["text"]
             and any("run="+record["run"] in t and "accepted=true" in t for t in feedback(client))
             and not any(record["run"] in str(e) for e in capture.client(index, A if who == B else B)), "wrong request")
        start = requests[0]["time"]
        states = phases(stores, products, 1)
        changes = reconcile(capture.native[index], people, people["entities"][who], stores, states)
        need(start <= changes[1]["time"] <= changes[-1]["time"] <= proof["allowance"]["deadline"], "wrong effect window")
        before = menus([e for e in client if e["time"] < start], states[0][0])
        final = menus([e for e in client if e["time"] > changes[-1]["time"]], states[-1][0])
        for m in [*before.values(), *final.values()]:
            frame = root/"clients"/who/"screenshots"/(m["frame"]+".png")
            need(frame.read_bytes().startswith(b"\x89PNG\r\n\x1a\n") and frame.stat().st_size > 1024, "missing frame")
            m["sha256"] = digest(frame)
        rights = records(world, "knowledge-access")
        need([v for v in rights if v["kind"] != "personal-citizen"] == initial and
             len(rights) == len(initial) + int(who == B) and catalog(world) == methods, "new grant or method")
        if who == B:
            opted = one(v["value"] for v in rights if v["kind"] == "personal-citizen")
            need(opted["actor"]["citizenId"] == people["citizens"][B]
                 and opted["actor"]["entityId"] == people["entities"][B]
                 and opted["owner"]["principal"]["id"] == people["players"][B], "wrong personal enrollment")
        need(len(records(world, "jobs")) == len(records(blind/"stopped/blind", "jobs"))+1, "unexpected jobs")
        effects = gateway(writer,proof,attempt,changes,[capture.leaves[p]["sha256"] for p in products],product) if who == A else []
        report[lane] = {**proof, "actor":people["entities"][who], "method":ref, "changes":changes,
                        "before":before, "after":final, "writer":effects, "owner":values, "other":seen,
                        "traffic":traffic(root/CASES, lane, 0),
                        "saved":saved(world, {**frozen["stock"], **states[-1][0]}, people["entities"])}
    need(len({report[k]["submission"] for k in LANES}) == 3, "repeated submission")
    need(any(r["id"]=="W02-ADDRESS" and r["status"]=="PASS" for r in read(root/"results.json")["results"]),
         "runner did not pass")


if __name__ == "__main__":
    operation, path = sys.argv[1:]
    folder = Path(path).resolve(strict=True)
    if operation == "draw":
        draw(folder)
    else:
        report = {}
        passed = False
        try:
            check(folder, report, operation == "audit")
            passed = True
        finally:
            if operation == "verify":
                retain(folder/"address-review.json", {"evidence":report, "passed":passed,
                      "dispositions":{k:"demonstrated positive" if k in report else "inconclusive" for k in LANES}})
