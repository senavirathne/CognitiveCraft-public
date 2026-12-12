"""Independent EK evidence checks. No kernel imports or access to a running game."""
import hashlib
import json
import math
from pathlib import Path

WHEAT = "minecraft:wheat"


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def inventory(world):
    """Verify both file bytes and executable identities, including exact pin closure."""
    root = Path(world) / "data/cognitivecraft/skills/v1"
    check((root / "bodies").is_dir(), "Missing world skill directory")
    path = root / "manifest.json"
    files = {p.name for p in (root / "bodies").iterdir()}
    entries = {}
    if path.exists():
        manifest = json.loads(path.read_bytes())
        checksum = manifest.pop("checksum")
        check(manifest["schema"] == 1 and sha(canonical(manifest)) == checksum, "Bad manifest checksum")
        for entry in manifest["entries"]:
            ref = entry["ref"]
            ident = ref["sha256"]
            check(len(ident) == 64 and all(c in "0123456789abcdef" for c in ident)
                  and ident not in entries, "Invalid or duplicated reference")
            file = root / "bodies" / (ident + ".json")
            check(file.is_file() and not file.is_symlink(), "Missing immutable skill")
            data = file.read_bytes()
            check(len(data) == entry["bodyBytes"] and sha(data) == entry["bodySha256"], "Body changed")
            body = json.loads(data)
            identity = {"contract":1, "outcome":body["spec"], "ir":body["ir"]}
            check(body["schema"] == 1 and body["descriptor"]["ref"] == ref
                  and sha(canonical(identity)) == ident, "Executable identity changed")
            check(entry["admission"] == "ADMITTED" and entry["origins"] and not entry["quarantines"],
                  "Expected verified admission")
            check(entry["pinned"] == body["descriptor"]["dependencies"], "Pin list changed")
            entries[ident] = {"ref":ref, "pinned":entry["pinned"], "sha256":sha(data),
                              "bytes":len(data), "origins":entry["origins"],
                              "primitives":body["descriptor"]["primitives"]}
    check(files == {i+".json" for i in entries}, "Untracked or missing executable")
    def closure(ref, visiting):
        name = ref["sha256"]
        check(name in entries and entries[name]["ref"] == ref and name not in visiting,
              "Missing, cyclic or incompatible dependency")
        result = {name}
        for child in entries[name]["pinned"]:
            result |= closure(child, visiting | {name})
        return result
    for item in entries.values():
        item["closure"] = sorted(closure(item["ref"], set()))
    return {"bodies":entries, "count":len(entries), "bytes":sum(v["bytes"] for v in entries.values())}


def wheat(slots):
    present = [s for s in slots if s["item"] == WHEAT]
    check(len({s["slot"] for s in present}) == len(present)
          and all(s["patch"] == "{}" and 0 < s["count"] <= 64 for s in present), "Unexpected wheat stack")
    return sum(s["count"] for s in present)


def reconcile(rows, events, *, actor, principals, source, destination):
    """One wheat, including a nonempty recipient, must cross every native boundary."""
    plot, box = (",".join(map(str, p)) for p in (source, destination))
    check(rows and "age=7" in rows[0]["crops"][plot], "Missing mature source")
    start = wheat(rows[0]["containerSlots"][box])
    phases = [(0,0,0,0), (1,1,0,0), (1,0,1,0), (1,0,0,1)]
    changes = []
    drop = None
    for index, row in enumerate(rows):
        check(row["gameTick"] == rows[0]["gameTick"] + index, "Gap in native custody evidence")
        check(set(row["players"]) == set(principals) and all(
              p["survival"] and not wheat(p["slots"]) for p in row["players"].values()),
              "Foreign or missing player inventory")
        workers = {a["uuid"]:a for a in row["actors"]}
        check(len(workers) == 2 and actor in workers and all(a["alive"] and not wheat(a["slots"])
              for uid,a in workers.items() if uid != actor), "Unobserved worker or foreign wheat")
        check(set(row["containerSlots"]) == set(rows[0]["containerSlots"]) and all(
              slots == rows[0]["containerSlots"][k] for k,slots in row["containerSlots"].items()
              if k != box), "Other recipient changed")
        state = row["crops"][plot]
        check(state == rows[0]["crops"][plot] or "minecraft:air" in state, "Unexpected crop change")
        loose = [d for d in row["drops"] if d["item"] == WHEAT]
        if loose:
            item = loose[0]
            check(len(loose) == 1 and item["count"] == 1 and item["patch"] == "{}"
                  and item.get("owner") == actor, "Unattributed wheat")
            if drop is None:
                check(math.dist(item["pos"], [v+.5 for v in source]) < 1, "Wrong harvest position")
                drop = item
            check((item["uuid"],item["networkId"]) == (drop["uuid"],drop["networkId"]), "Drop substitution")
        phase = (int("minecraft:air" in state), len(loose), wheat(workers[actor]["slots"]),
                 wheat(row["containerSlots"][box])-start)
        if not changes or phase != changes[-1]["phase"]:
            check(len(changes) < len(phases) and phase == phases[len(changes)], "Unproven wheat transition")
            changes.append({"gameTick":row["gameTick"], "phase":phase, "pos":workers[actor]["pos"],
                            "carrier":workers[actor]["slots"], "recipient":row["containerSlots"][box]})
    check(len(changes) == len(phases), "No complete delivery chain")
    seen = [event for event in events if event["kind"] == "item-state"
            and event["data"]["networkId"] == drop["networkId"]]
    check(seen and all(e["data"]["uuid"] == drop["uuid"] and e["data"]["item"] == WHEAT
          and e["data"]["count"] == 1 for e in seen), "Missing client drop identity")
    check(any(e["kind"] == "entity-remove" and drop["networkId"] in e["data"]["networkIds"]
              and e["time"] >= seen[-1]["time"] for e in events), "Missing client removal")
    return {"actor":actor, "source":source, "destination":destination, "prefill":start,
            "drop":drop, "changes":changes, "credited":1, "samples":len(rows)}
