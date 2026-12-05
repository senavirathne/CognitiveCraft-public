"""Check J04 from original Jobs, wire events, native observations and participant saves."""
from collections import Counter
import json
import math
import os
import re

from docs_check import audit as docs_audit
from full_conversation_client import (A, B, ASSISTANCE_OUTPUT, BARREL, CHAT, CHEST, DONATION, DONOR, HOSTILE,
                                      LOGS, PAIR, PLANKS, STICKS, UNREGISTERED, WRONG)
from ownership import audit as ownership_audit
from prerequisites import CONTRACT, HERE, digest, read, require, text, validate_j01, validate_j04
from review_courier_saves import entity_id, get_marker, native_witnesses, profile as courier_profile
from verify import MODULES, gradle_identities, invocation_label, json_lines, path_hash, percentiles, python_cases, xml_cases
from verify_j01 import binding_members, connected as connected_registration, metadata, native as registration, phase as client_phase
from verify_j02 import binds, canonical, connected as connected_logistics, journal, native as logistics, regressions, saved_chunk
from verify_j03 import connected as connected_assistance, job as production_job, native as native_assistance, recipe


def count(frame, pos, item):
    return frame["containers"].get(",".join(map(str, pos)), {}).get(item, 0)


def actor(frame, entity):
    return next(row for row in frame["actors"] if row["uuid"] == entity)


def activity(path, root):
    lines = path.read_bytes().splitlines(keepends=True)
    header = json.loads(lines[0])
    require(header["schema"] in (5, 6) and header["records"] == len(lines)-1
            and header["sha256"] == digest(b"".join(lines[1:])), "Corrupt original job envelope")
    chosen = [row for line in lines[1:] if (row := json.loads(line))["id"] == root]
    require(len(chosen) == 1, "Missing or duplicated original job")
    return header["world"], chosen[0]


class ClientEvidence:
    def __init__(self, root, expected, image, seed):
        self.root = root
        self.events = json_lines(root / "supervisor.jsonl")
        self.participants = self.single("participants")
        self.players = self.participants["players"]
        self.entities = self.participants["entities"]
        require(set(self.players) == {A, B} and len(set(self.players.values())) == 2
                and self.participants["seed"] == seed, "Wrong authenticated principals or frozen seed")
        meta = read(root / "metadata.json")
        require((meta["sourceCommit"], meta["sourceTree"], meta["releaseSha256"])
                == (expected["source_sha"], expected["tree_sha"], expected["jar_sha256"])
                and not meta["dirty"] and meta["topology"] == "compose", "Wrong source or production client JAR")
        for client in (A, B):
            events = self.wire(client)
            require(any(e["kind"] == "play" and e["data"]["uuid"] == self.players[client] for e in events),
                    "Missing independent connected Minecraft client " + client)
        services = self.by_kind("container-runtime")
        require({r["component"] for r in services} == {"server", A, B}
                and all(row["imageId"] == image and row["hostPid"] > 0
                        and row["memoryLimit"] == 2 * 1024**3 for row in services)
                and all(path_hash(root / path / "game/mods/ai-villages-0.1.0.jar") == expected["jar_sha256"]
                        for path in ("server", "clients/" + A, "clients/" + B)),
                "Wrong native runtime or installed release")
        properties = (root / "server/game/server.properties").read_text()
        require(f"level-seed={seed}\n" in properties, "Frozen native world seed differs")
        self.resource_frames = json_lines(root / "resources.jsonl")
        require(self.resource_frames and any(r.get("containers") for r in self.resource_frames),
                "No native process resource samples")
        self.commands = self.by_kind("command")
        self.chat = [row for row in self.commands if row["text"].startswith(CHAT)]
        require(all(any(e["kind"] == "feedback" and e["data"]["text"] == row["feedback"] for e in self.wire(row["player"]))
                    for row in self.chat), "Conversation result absent from corresponding native client")
        start = next(i for i, e in enumerate(self.events) if e["kind"] == "participants")
        require(not any(e["kind"] == "fixture-setup" for e in self.events[start:]), "Administrative mutation during qualification")

    def by_kind(self, event):
        return [e["data"] for e in self.events if e["kind"] == event]

    def single(self, event):
        rows = self.by_kind(event)
        require(len(rows) == 1, "Missing or duplicated " + event)
        return rows[0]

    def wire(self, player):
        return json_lines(self.root / "clients" / player / "events.jsonl")

    def story(self, story, frame, kind="server.json"):
        return self.root / story / (frame + "-" + kind)

    def frame(self, story, label):
        row = read(self.story(story, label))
        require(row["java"].startswith("25") and row["tick"] >= 0, "Native observer frame required")
        return row


def assistance(e, plan):
    independent = e.single("assistance-identities")
    root, question = independent["root"], independent["question"]
    ordinary = [row["feedback"] for row in e.chat[:6]]
    require(ordinary == ["Hello.", "Hello.", "Hi there. How can I help?", "Conversation forgotten.", "Hello.",
                         "NO_SUPPORTED_PRODUCTION_PATH. Choose a supported production goal."],
            "Offline two-turn session, forget, or unsupported explanation differs")
    for story, label in (("S01","before"), ("S01","after"), ("S05","refusal")):
        row = e.frame(story, label)
        require(all(not data["jobs"] for data in row["players"].values()), "Text-only response admitted a Job")
    unconfirmed = e.story("S06", "unconfirmed", "storage.json")
    _, rows, bindings = metadata(e.story("S06", "confirmed", "storage.json"))
    source, dest = independent["storage"]
    require(not unconfirmed.is_file() or source not in metadata(unconfirmed)[1], "Unconfirmed storage mutation")
    require(rows[source]["acl"] == [] and rows[source]["owner"]["id"] == e.participants["citizens"][A]
            and len(binding_members(bindings[source])) == 1, "S06 did not bind a private native chest to Ada")
    world, first = production_job(e.story("S02", "waiting", "jobs.jsonl"))
    require(first["state"] == "WAITING" and first["id"] == root and first["attempts"] == []
            and first["request"]["principal"] == e.players[A] and first["assistance"]["storage"] == source,
            "Wrong original A wait, owner or source")
    for label, demand in (("false-claim",2), ("wrong-item",2), ("foreign-chest",2), ("one-plank",1)):
        w, row = production_job(e.story("S03", label, "jobs.jsonl"))
        q = row["assistance"]["dialogue"]["question"]["body"]
        require(w == world and row["state"] == "WAITING" and row["attempts"] == []
                and q["question_id"] == question and q["blocker"]["requirements"][0]["missing"] == demand
                and all(row[k] == first[k] for k in ("id", "request", "allowance"))
                and count(e.frame("S03", label), ASSISTANCE_OUTPUT, STICKS) == 0, "Claim or wrong stock altered original credit")
    clicks = e.by_kind("material-click")
    require([(x["target"], x["item"]) for x in clicks] == [(list(CHEST),"minecraft:dirt"), (list(WRONG),PLANKS),
                                                          (list(CHEST),PLANKS), (list(CHEST),PLANKS)]
            and all(x["player"] == A and x["menu"]["menu"] > 0 for x in clicks), "Real connected material inputs missing")
    _, old = production_job(e.story("S18", "before-restart", "jobs.jsonl"))
    _, ready = production_job(e.story("S18", "recovered", "jobs.jsonl"))
    q, newq = (r["assistance"]["dialogue"]["question"]["body"] for r in (old, ready))
    require(newq["question_id"] == q["question_id"] == question and newq["activity"] == q["activity"]
            and newq["dialogue_revision"] > q["dialogue_revision"]
            and ready["assistance"]["dialogue"]["response_generation"] > old["assistance"]["dialogue"]["response_generation"]
            and all(old[k] == ready[k] for k in ("id","request","allowance"))
            and all(ready["usage"].get(k,0) >= v for k,v in old["usage"].items())
            and old["attempts"] == ready["attempts"] == [], "Wait recovery changed original identity or budget")
    _, end = production_job(e.story("S04", "completed", "jobs.jsonl"))
    require(all(end[k] == first[k] for k in ("id", "submission", "request", "allowance"))
            and end["state"] == "SUCCEEDED" and end["assistance"]["dialogue"]["phase"] == "CLOSED"
            and count(e.frame("S04", "supplied"), CHEST, PLANKS) == 2
            and count(e.frame("S04", "completed"), ASSISTANCE_OUTPUT, STICKS) == 4, "A failed to resume and deliver from exact native supply")
    save = e.root / "S04/save"
    saved = saved_chunk(save / "region/r.0.0.mca", 0, 0, save / "vanilla-read.json")
    boxes = {(r["x"],r["y"],r["z"]):r for r in saved["block_entities"]}
    require(sum(s["count"] for s in boxes[ASSISTANCE_OUTPUT]["Items"] if s["id"] == STICKS) == 4, "Original sticks absent on disk")
    path = e.root / "server/game/world/data/cognitivecraft/recipe-evidence/phases.jsonl"
    effects = recipe(end, world, path, plan)
    require(len([c for c in e.by_kind("resolved-dialogue") if c["input"] == "Make four sticks using oak planks."]) == 1,
            "A second original production submission was used")
    return {k: "REFUSED_EXPECTED" if k == "S05" else "PASS"
            for k in ("S01","S02","S03","S04","S05","S06","S18")}, effects


def saved_donation(e, root):
    world, live = activity(e.story("S08", "live", "jobs.jsonl"), root)
    cut = e.root / "S08/first-save"
    saved_world, saved = activity(cut / "state.jsonl", root)
    final_world, final = activity(e.story("S08", "settled", "jobs.jsonl"), root)
    original, = live["attempts"]
    finished, = final["attempts"]
    require(world == saved_world == final_world and live == saved and original["credited"] == 0
            and finished["credited"] == 4 and all(live[k] == final[k] for k in ("id","request","allowance","usage","generation"))
            and all(original[k] == finished[k] for k in ("id","worker","usage","allowance","effects")),
            "Donation did not settle its original A Job and allowance")
    intents, results = journal(cut / "phases.jsonl", world)
    entries = [(token, intent, results[token]) for token, intent in intents.items() if intent["root"] == root]
    require([intent["phase"] for _,intent,_ in entries] == ["WITHDRAW", "DEPOSIT"], "Donation replayed or omitted a native effect")
    carrier = {"entity":e.entities[B]}
    actual = native_witnesses(cut, carrier, {"observed":e.frame("S08", "live")}, (DONOR, DONATION), (0,0,4))
    witnesses, result_digests = {}, []
    for token, intent, result in entries:
        binds(intent, live, original)
        require(result["status"] == "APPLIED" and len(result["after"]) == 2, "Donation lacks a native result")
        result_digests.append(digest(canonical(result)))
        for participant in result["after"]:
            witnesses[participant["address"]] = (participant, token, result["intent"], result_digests[-1])
    require(set(actual) == set(witnesses), "Missing native donation participant")
    for address, native in actual.items():
        participant, token, intent_digest, result_digest = witnesses[address]
        state, marker = get_marker(native)
        require(state["incarnation"] == participant["incarnation"] and state["revision"] == participant["revision"]
                and marker["effect"] == digest(token.encode()) and marker["intent"] == intent_digest
                and marker["result"] == result_digest and marker["phase"] == "RESULT", "Donation participant save does not match")
    proof = digest("|".join(("native-logistics-saves/1", world, root, original["id"], str(live["generation"]),
                             entries[0][1]["choice"], ",".join(result_digests))).encode())
    require(finished["terminal"]["completion"] == {"id":"journal-saved:"+proof,"scope":root+":"+original["id"],
                                                  "validatorVersion":"native-logistics-saves/1"}, "Wrong A donation proof")
    return final


def storage(e):
    ids = e.single("storage-identities")
    roles, rows, _ = metadata(e.story("S07", "resolved", "storage.json"))
    require({ids["original"], ids["food"]} <= {row["storage_id"] for row in roles["assignments"]}
            and rows[ids["original"]]["owner"]["id"] == e.participants["citizens"][A]
            and rows[ids["food"]]["owner"]["id"] == e.participants["citizens"]["Bob"], "Wrong durable role owner or binding")
    for root, target in zip(ids["roles"], ("original", "food")):
        _, job = activity(e.story("S07", "resolved", "jobs.jsonl"), root)
        bound = job["request"]["request"]["arguments"]["logistics"]
        require(job["state"] == "SUCCEEDED" and bound["mode"] == "COME"
                and bound["destination"]["storage"] == ids[target], "Role move was retargeted")
    before, after = (e.frame("S08", sample) for sample in ("before","settled"))
    gift = saved_donation(e, ids["gift"])
    require([count(before,DONOR,LOGS),count(before,DONATION,LOGS),count(after,DONOR,LOGS),count(after,DONATION,LOGS)]
            == [4,0,0,4] and gift["attempts"][0]["credited"] == 4
            and gift["request"]["principal"] == e.players[B], "Deposit-only native donation did not settle the original Job")
    unregistered = ",".join(map(str,UNREGISTERED))
    require(before["blocks"][unregistered].startswith("Block{minecraft:barrel}")
            and count(after,UNREGISTERED,LOGS) == 0
            and gift["request"]["request"]["arguments"]["logistics"]["destination"]["storage"] == ids["donation"],
            "An unregistered barrel was treated as a public storage endpoint")
    _, shared, _ = metadata(e.story("S08","settled","storage.json"))
    require(any(entry["subject"]["kind"] == "PUBLIC" and entry["permissions"] == ["DEPOSIT"]
                for entry in shared[ids["donation"]]["acl"]) and shared[ids["private"]]["acl"] == [],
            "Public operation widened ACL or exposed private warehouse")
    _, _, first_bind = metadata(e.story("S09","before","storage.json"))
    _, ren, new_bind = metadata(e.story("S09","renamed","storage.json"))
    require(ren[ids["original"]]["label"] == "Village Supply Chest"
            and first_bind[ids["original"]] == new_bind[ids["original"]], "Rename replaced the native binding")
    resolutions = e.by_kind("resolved-dialogue")
    require(sum(c["input"] == "Go to Village Supply Chest." and "unavailable" in c["feedback"] for c in resolutions) == 1,
            "Replacement inherited the old storage identity")
    _, chosen = activity(e.story("S13","named","jobs.jsonl"), ids["named"])
    native_position = actor(e.frame("S13","arrived"), e.entities[A])["pos"]
    require(chosen["request"]["request"]["arguments"]["logistics"]["destination"]["storage"] == ids["original"]
            and chosen["state"] == "SUCCEEDED"
            and math.dist(native_position, (CHEST[0]+.5, CHEST[1]+.5, CHEST[2]+.5)) <= 3.5,
            "Named native movement didn't reach the registered target")
    require(e.story("S10","single","storage.json").read_bytes() == e.story("S10","opened","storage.json").read_bytes(),
            "Only opening a lid changed metadata")
    labels = ("single","opened","paired","split","unloaded","reloaded")
    probes = {label:read(e.story("S10", label, "chunk.json")) for label in labels}
    witness = list(probes.values())
    frames = {label:e.frame("S10", label) for label in labels}
    split, missing, returned = (probes[label] for label in ("split","unloaded","reloaded"))
    paired = probes["paired"]
    pair_types = {part for part in ("left","right") for key in ("block","half") if "type="+part in paired[key]}
    require(pair_types == {"left","right"}
            and all("type=single" in probes[k]["block"] and probes[k]["half"] == "Block{minecraft:air}"
                    for k in ("single","opened","split","reloaded"))
            and [row["loaded"] for row in witness] == [True,True,True,True,False,True]
            and all(a["gameTick"] < b["gameTick"] for a,b in zip(witness,witness[1:]))
            and len({frame["pid"] for frame in frames.values()} | {row["pid"] for row in witness}) == 1
            and all((row["chunkX"],row["chunkZ"]) == (PAIR[0]//16,PAIR[2]//16) and row["forced"] == 0 for row in witness)
            and [row["players"] for row in (split,missing,returned)] == [2,0,2]
            and frames["unloaded"]["players"] == {} and set(frames["reloaded"]["players"]) == {A,B}
            and not missing["block"] and not missing["half"] and split["block"] == returned["block"],
            "Native pair, split, or read-only chunk lifecycle evidence missing")
    require(e.story("S20","before","storage.json").read_bytes() == e.story("S20","refused","storage.json").read_bytes()
            and sum("Unsupported Inventory" in c["text"] for c in e.chat) == 4
            and count(e.frame("S20","before"),DONOR,LOGS) == count(e.frame("S20","refused"),DONOR,LOGS) == 4
            and "J04 protected fixture inventory" in (e.root / "server/stdout.log").read_text(), "Unsupported storage caused a write")
    return {k:"REFUSED_EXPECTED" if k == "S20" else "PASS" for k in ("S07","S08","S09","S10","S13","S20")}


def measured_motion(trace, entity):
    ticks = [f["gameTick"] for f in trace]
    points = [actor(f, entity)["pos"] for f in trace]
    require(len(points) >= 5 and ticks == sorted(set(ticks)), "Missing fresh native movement observation")
    jumps = [math.dist(a,b)/(after-before) for a,b,before,after in zip(points,points[1:],ticks,ticks[1:])]
    require(max(jumps) <= .8, "Native route jumped farther than bounded movement")
    return points


def mobility(e):
    ids = e.single("movement-identities")
    entity = e.entities[A]
    _, come = activity(e.story("S11","reached","jobs.jsonl"), ids["come"])
    captured = come["request"]["request"]["arguments"]["logistics"]["captured"]
    original = [captured[axis]/1000 for axis in ("x","y","z")]
    before, arrived = e.frame("S11","before"), e.frame("S11","reached")
    native_points = measured_motion(read(e.root/"S11/approach.json"),entity)
    require(come["state"] == "SUCCEEDED" and min(math.dist(point,original) for point in native_points) <= 1.5
            and math.dist(before["players"][A]["pos"],original) <= .25
            and math.dist(arrived["players"][A]["pos"],original) > 2
            and len(set(map(tuple,native_points))) > 2,
            "Come used a changing player position or missing route")
    _, follow = activity(e.story("S12","stopped","jobs.jsonl"), ids["follow"])
    _, closed = activity(e.story("S12","expired","jobs.jsonl"), ids["disconnect"])
    _, original_expiry = activity(e.story("S12","expired-offline","jobs.jsonl"), ids["disconnect"])
    a, b = follow["attempts"][0], closed["attempts"][0]
    band = e.frame("S12","band")
    stopped = e.frame("S12", "stopped")
    moving = e.frame("S12", "moving-before-disconnect")
    expired = e.frame("S12", "expired-offline")
    legs = {leg:measured_motion(read(e.root/"S12"/(leg+".json")),entity)
            for leg in ("leg-one","leg-two","leg-three","disconnected")}
    require(e.frame("S12","before")["blocks"]["9,201,7"] == "Block{minecraft:stone}"
            and all(point[2] >= 8.3 for point in legs["leg-one"])
            and all(point[0] > 10.5 for point in legs["leg-two"])
            and all(point[2] < 6.5 for point in legs["leg-three"]), "Native route did not go around the obstacle")
    require(follow["state"] == "CANCELLED" and closed["state"] == "FAILED" and original_expiry == closed
            and all(r["usage"]["ELAPSED_TICKS"] <= 1200 and r["usage"].get("TRAVEL_BLOCKS",0) <= 128 for r in (a,b))
            and 2 <= math.dist(actor(band,entity)["pos"],band["players"][A]["pos"]) <= 4
            and not actor(stopped,entity)["controlled"] and actor(moving,entity)["controlled"]
            and math.dist(actor(stopped,entity)["pos"], actor(moving,entity)["pos"]) >= .4
            and math.dist(legs["disconnected"][0], legs["disconnected"][-1]) < .35
            and A not in e.frame("S12","disconnected")["players"] and A not in expired["players"]
            and expired["gameTick"] > e.frame("S12","disconnected")["gameTick"],
            "Follow termination, identity or travel limit differs")
    return {key:"PASS" for key in ("S11","S12")}


def handoff(e):
    root = e.single("handoff-identity")["root"]
    entity, recipient = (e.entities[key] for key in (A,"Bob"))

    def native_stock(label):
        frame = e.frame("S15", label)
        require(not any(d["item"] == LOGS for d in frame["drops"]), "Handoff left dropped items")
        return [actor(frame, name)["inventory"].get(LOGS,0) for name in (entity,recipient)]

    require([native_stock(label) for label in ("before","live","settled")] == [[9,1],[5,5],[5,5]], "Native handoff inventory mismatch")
    world, live = activity(e.story("S15","live","jobs.jsonl"), root)
    _, final = activity(e.story("S15","settled","jobs.jsonl"), root)
    old, after = live["attempts"][0], final["attempts"][0]
    bound = final["request"]["request"]["arguments"]["logistics"]
    require(bound["recipient"]["entity"] == recipient and bound["recipient"]["citizen"] == e.participants["citizens"]["Bob"]
            and old["credited"] == 0 and after["credited"] == 4
            and all(live[k] == final[k] for k in ("id","request","allowance","usage","generation"))
            and all(old[k] == after[k] for k in ("id","worker","usage","allowance","effects")), "Handoff original settlement differs")
    cut = e.root / "S15/first-save"
    intents, effects = journal(cut/"phases.jsonl", world)
    tokens = [token for token, intent in intents.items() if intent["root"] == live["id"]]
    require(len(tokens) == 1 and intents[tokens[0]]["phase"] == "DEPOSIT", "Handoff used an unrelated native write")
    token, = tokens
    effect = effects[token]
    binds(intents[token], live, old)
    require(effect["status"] == "APPLIED" and len(effect["after"]) == 2, "Two native handoff participants required")
    observation = e.frame("S15","live")
    for participant, identity, units in zip(effect["after"], (entity,recipient), (5,5)):
        point = actor(observation,identity)["pos"]
        cx, cz = int(point[0]//16), int(point[2]//16)
        entities = saved_chunk(cut/f"entities/r.{cx//32}.{cz//32}.mca", cx, cz, cut/f"{identity}.json")["Entities"]
        native = next(r for r in entities if str(entity_id(r)) == identity)
        state, marker = get_marker(native)
        require(participant["address"].endswith(identity) and state["incarnation"] == participant["incarnation"]
                and state["revision"] == participant["revision"] and marker["effect"] == digest(token.encode())
                and marker["result"] == digest(canonical(effect))
                and sum(s["count"] for s in native["Inventory"] if s["id"] == LOGS) == units, "Handoff participant save differs")
    return {"S15":"PASS"}


def interruption(e, story, label):
    ids = e.single("interrupted-identities")
    owner = ids.get("owner", A)
    require(owner in (A,B) and (story == "S16" or owner == A), "Wrong interrupted owner")
    world, active = activity(e.story(story,"withdrawn","jobs.jsonl"), ids["root"])
    w, stopped = activity(e.story(story,label,"jobs.jsonl"), ids["root"])
    before, withdrawn, final = (e.frame(story,sample) for sample in ("before","withdrawn",label))
    require([count(f,BARREL,LOGS) for f in (before,withdrawn,final)] == [2,2,2] and w == world
            and count(before,CHEST,LOGS) == 4 and count(withdrawn,CHEST,LOGS) == 0
            and actor(withdrawn,e.entities[owner])["inventory"].get(LOGS,0) == (7 if owner == A else 4)
            and active["request"]["principal"] == e.players[owner]
            and all(active[k] == stopped[k] for k in ("id","request","allowance"))
            and active["attempts"][0]["id"] == stopped["attempts"][0]["id"]
            and stopped["state"] == "INTERRUPTED" and stopped["attempts"][0]["credited"] == 0,
            "Interrupted original Job custody was changed")
    path = e.root / "server/game/world/data/cognitivecraft/recipe-evidence/phases.jsonl"
    intents, results = journal(path,world)
    native = [(token, r) for token, r in intents.items() if r["root"] == active["id"] and token in results]
    require(len(native) == 1 and native[0][1]["phase"] == "WITHDRAW" and results[native[0][0]]["status"] == "APPLIED",
            "Interrupted write was omitted or replayed")
    if story == "S16":
        _, other = activity(e.story(story,label,"jobs.jsonl"), ids["competitor"])
        competitor = B if owner == A else A
        require(other["state"] == "FAILED" and other["request"]["principal"] == e.players[competitor]
                and actor(withdrawn,e.entities[competitor])["inventory"].get(LOGS,0) == (3 if competitor == A else 0)
                and not any(r["root"] == other["id"] and token in results and results[token]["status"] == "APPLIED"
                            for token,r in intents.items()), "Contender debited the last reserved stack")
    else:
        require(any(row["component"] == "server" and row["hard"] for row in e.by_kind("process-stop-witness")),
                "Missing actual dedicated server interruption")
    return {story:"PASS"}


class PrivacyAndFallbackClient:
    @staticmethod
    def verify(help, storage, motion):
        require(sum("Assistance reply refused for this question" in x["feedback"] for x in help.commands) == 1
                and sum(x["player"] == B and x["text"].startswith("/aivillage kernel assistance ") for x in help.commands) == 1
                and not any(e["kind"] == "feedback" and "Assistance WAITING_FOR_PLAYER" in e["data"]["text"] for e in help.wire(B)),
                "Foreign or late assistance reply escaped original scope")
        probes = [c["feedback"] for c in storage.by_kind("resolved-dialogue")
                  if c["input"] in (f'Go to "{HOSTILE}".','Go to "Missing Warehouse".')]
        require(len(probes) == 2 and probes[0] == probes[1] and HOSTILE not in probes[0]
                and any("Choose one address" in c["feedback"] for c in motion.chat)
                and any(c["player"] == B and c["feedback"] == "No current activity for this citizen." for c in motion.chat)
                and any(c["player"] == A and "Choose a supported dialogue action" in c["feedback"] for c in motion.chat),
                "Private label, namesake or executable-text fallback failed")
        for evidence, pairs in ((help,(("S01","before"),("S04","completed"))),
                                (motion,(("S19","before"),("S19","fallback")))):
            calls = [(row["needleCalls"],row["generationCalls"]) for case,label in pairs if (row:=evidence.frame(case,label))]
            require(len(set(calls)) == 1, "Offline route called model")
        return {"S19":"PASS"}


def performance(root):
    data = read(root/"common-ticks.json")
    require(len(data) == 32 and len({s["pid"] for s in data}) == 1
            and all(s["players"] == [A,B] for s in data), "Paired native tick schedule missing")
    require(all(a["tick"] < b["tick"] and a["time"] < b["time"] for a,b in zip(data,data[1:])), "Non-monotone ticks")
    return percentiles([(b["time"]-a["time"])/(b["tick"]-a["tick"]) for a,b in zip(data,data[1:])])


def profile_evidence(root, ident, pin, plan, old, image):
    """The frozen J04 profiles, courier controls and per-tick bound against the J03 baseline."""
    base = ClientEvidence(root/"baseline",pin,image,plan["world_seeds"]["assistance"])
    clients = {profile:ClientEvidence(root/"clients"/profile,ident,image,plan["world_seeds"][profile]) for profile in plan["profiles"]}
    runtime = {profile:performance(e.root) for profile,e in clients.items()}
    previous = performance(base.root)
    require(all(row["p99"] <= max(150,3*previous["p99"]) for row in runtime.values()),"Common native tick bound exceeded")
    help, store, move, recipient = (clients[k] for k in ("assistance","storage","mobility","handoff"))
    stories, original = assistance(help,old)
    for group in (storage(store),mobility(move),handoff(recipient),interruption(clients["contention"],"S16","cancelled"),
                  interruption(clients["restart"],"S17","restored"),PrivacyAndFallbackClient.verify(help,store,recipient)):
        require(not stories.keys() & group.keys(),"Replayed J04 story identity")
        stories.update(group)
    courier = {k:courier_profile(root/"courier"/k,k) for k in ("original-saved","same-count-edited")}
    require(all(row["ingress"]=="conversation" for row in courier.values()),"Typed input replaced production conversation")
    stories["S14"] = courier["original-saved"]["result"]
    expected_stories = {s["id"]: "REFUSED_EXPECTED" if s["id"] in {"S05","S20"} else "PASS" for s in plan["stories"]}
    require(stories == expected_stories,"Mandatory J04 story absent or failed")
    return stories, courier, original, runtime, previous


def regression_evidence(reg, ident, old, j02, image):
    """The affected J03, J02 and J01 native and connected schedules and the D policy regressions."""
    older = reg/"j02-regression"
    require((older/"d-storage-policy-regressions.log").read_text().count(" ... ok\n")==8,"D policy regressions missing")
    _,events,_ = client_phase(reg/"client-candidate",ident,ident,{"seeds":old["seeds"],"client_regression":old["performance"]},image)
    _,old_events,_ = client_phase(older/"client-candidate",ident,ident,j02,image)
    earlier = older/"j01-registration-regression"
    plan1 = read(HERE/"j01-plan.json")
    _,_,base1 = client_phase(earlier/"client-baseline",validate_j01(),ident,plan1,image)
    meta1, events1, perf1 = client_phase(earlier/"client-candidate",ident,ident,plan1,image)
    require(perf1["p99"] <= max(150, 3*base1["p99"]), "Frozen J01 native performance bound exceeded")
    checks={
        "J03-native":native_assistance(reg/"gametest",ident,old,image),
        "J03-clients":connected_assistance(reg/"client-candidate",events,old),
        "J02-native":logistics(older/"gametest",ident,j02,image),
        "J02-clients":connected_logistics(older/"client-candidate",ident,old_events,j02),
        "J01-native":registration(earlier/"gametest",ident,plan1,image),
        "J01-clients":connected_registration(earlier/"client-candidate",meta1,events1,plan1),
        "D":regressions(older,ident,j02),
    }
    return checks


def verify(root, source, tree, jar, docs_root):
    pin, plan, old, j02, j00 = validate_j04(), *(read(HERE/name) for name in (
        "j04-plan.json","j03-plan.json","j02-plan.json","stage-plan.json"))
    ident = {"source_sha":source,"tree_sha":tree,"jar_sha256":path_hash(jar),
             "workflow_run":int(os.environ["GITHUB_RUN_ID"]),"attempt":int(os.environ["GITHUB_RUN_ATTEMPT"])}
    require(read(root/"identity.json")==ident and source==text("rev-parse","HEAD") and tree==text("rev-parse","HEAD^{tree}"),
            "Stage source or the production JAR changed")
    docs = docs_audit(docs_root,stage="J04")
    ownership = ownership_audit(jar=jar,stage="J04")
    suites = {m:xml_cases(root/"module-xml"/m) for m in MODULES}
    require(Counter(n for c,n in suites["core"] if c == plan["unit_class"]) == Counter(plan["junit_tests"]),
            "Mandatory J04-U01 identities changed")
    counts = gradle_identities(root/"module-xml",root,suites)
    current = read(root/"j03-receipt.json")["module_tests"]
    require(counts == {m:current[m]+(3 if m=="core" else 0) for m in MODULES},"Inherited module inventory differs")
    additions = {plan["unit_class"], old["unit_class"], j02["unit_class"], read(HERE/"j01-plan.json")["unit_class"],
                 "dev.aivillages.fabric.joint.CombinedCompilationTest"}
    inherited = sorted((m,c,invocation_label(n)) for m,rows in suites.items() for c,n in rows if c not in additions)
    require(digest(json.dumps(inherited,separators=(",",":")).encode()) == j00["inherited_xml_inventory_sha256"],
            "Frozen earlier Java test identities changed")
    ptests = python_cases(root/"python.log",j00)
    image = read(root/"runtime-image.json")[0]["Id"]
    require(any(j00["frozen_native_image"].split("@")[1] in v for v in read(root/"base-image.json")[0]["RepoDigests"]),
            "Frozen Minecraft Docker image differs")
    stories, courier, original, runtime, previous = profile_evidence(root, ident, pin, plan, old, image)
    checks = regression_evidence(root/"regressions", ident, old, j02, image)
    raw={p.relative_to(root).as_posix():path_hash(p) for p in sorted(root.rglob("*"))
         if p.is_file() and p.name not in {"qualified.json","post-build-audit.log"} and not p.name.endswith(".lock")
         and ("game" not in p.relative_to(root).parts or p.suffix in {".jar",".log",".properties",".jsonl",".mca",".json"})}
    return {"stage":"J04","owner":"J","gate_status":"OWNED_GATES_PASS",**ident,**docs,
            "predecessor":pin["source_sha"],"contract_sha256":CONTRACT,"ownership":ownership,"runtime_image":image,
            "required_cases":plan["case_status"],"module_tests":counts,"python_tests":ptests,
            "stories":dict(sorted(stories.items())),"courier_controls":courier,"assisted_original":original,
            "story_totals":{"planned":20,"executed":len(stories),"passed":sum(v=="PASS" for v in stories.values()),
                            "refused_expected":sum(v=="REFUSED_EXPECTED" for v in stories.values()),"failed":0,"inconclusive":0},
            "performance_ms_per_tick":{"baseline":previous,"candidate":runtime},"regressions":checks,"raw_digests":raw}
