"""Independent EK evidence checks. No kernel imports or access to a running game."""
import hashlib
import json
import math
import re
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


def reconcile(rows, events, *, actor, principals, source, destination, full=False):
    """One wheat, including a nonempty recipient, must cross every native boundary."""
    plot, box = (",".join(map(str, p)) for p in (source, destination))
    check(rows and "age=7" in rows[0]["crops"][plot], "Missing mature source")
    start = wheat(rows[0]["containerSlots"][box])
    phases = [(0,0,0,0), (1,1,0,0), (1,0,1,0), (1,0,0,1)]
    if full:
        check(len(rows[0]["containerSlots"][box]) == 27 and not start, "Expected incompatible full chest")
        phases.pop()  # The admitted wheat must still be with this actor at the fence.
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
    check(len(changes) == len(phases), "Incomplete custody chain")
    if full:
        check(all(row["containerSlots"][box] == rows[0]["containerSlots"][box] for row in rows),
              "Full recipient changed during work")
    seen = [event for event in events if event["kind"] == "item-state"
            and event["data"]["networkId"] == drop["networkId"]]
    check(seen and all(e["data"]["uuid"] == drop["uuid"] and e["data"]["item"] == WHEAT
          and e["data"]["count"] == 1 for e in seen), "Missing client drop identity")
    check(any(e["kind"] == "entity-remove" and drop["networkId"] in e["data"]["networkIds"]
              and e["time"] >= seen[-1]["time"] for e in events), "Missing client removal")
    return {"actor":actor, "source":source, "destination":destination, "prefill":start,
            "drop":drop, "changes":changes, "credited":int(not full), "samples":len(rows)}


def saved_trial(world, result, principal, actor):
    """Correlate the public submission with the separate trial run and its durable grant."""
    data = Path(world)/"data/cognitivecraft"
    saved = inventory(world)
    ident = result["artifact"]
    body = saved["bodies"][ident]
    check(saved["count"] == 1 and len(body["origins"]) == 1, "Unexpected additional admission")
    def records(path):
        header, *rows = map(json.loads, (data/path).read_text().splitlines())
        check(header["records"] == len(rows) and header["schema"] == 1, "Incomplete saved records")
        return rows
    access = records("knowledge-access/v1/state.jsonl")
    grant, = [r["value"] for r in access if r["kind"] == "grant" and r["value"]["origin"] == "ACQUISITION"]
    check(grant["attempt"] == result["run"] and grant["learner"]["actor"]["entityId"] == actor
          and grant["learner"]["owner"]["principal"]["id"] == principal
          and grant["method"]["sha256"] == ident, "Acquisition grant not linked to the original actor")
    check(any(r["kind"] == "legacy-method" and r["value"]["sha256"] == ident for r in access),
          "No saved shared-method policy")
    job, = [j for j in records("jobs/v1/state.jsonl") if j["id"] == grant["job"]]
    attempt, = job["attempts"]
    execution, = attempt["executions"]
    check(job["state"] == "SUCCEEDED" and job["usage"]["TRIALS"] == 1 and job["usage"]["CANDIDATES"] >= 1
          and job["usage"]["OUTPUT_BYTES"] > 0 and attempt["credited"] == 1 and not attempt["uncertain"]
          and attempt["id"] == grant["attempt"] and execution["run"] == grant["run"]
          and execution["artifact"] == body["ref"]
          and sorted(r["sha256"] for r in execution["pinned"]) == body["closure"], "Missing single live trial")
    return {"job":job["id"],"trial":grant["run"],"attempt":attempt["id"],"usage":job["usage"],
            "credited":attempt["credited"],"artifact":ident,"pins":execution["pinned"]}


# The pinned image probes the host during JVM initialization. Only these
# read-only argv signatures may complete, and only before the first server tick
# observed by the native sampler. Missing hardware tools may only fail lookup.
_BOOT_COMMANDS = {
    ("uname", "-o"): "/usr/bin/uname",
    ("id", "-u"): "/usr/bin/id",
    ("/sbin/ldconfig", "-p"): "/sbin/ldconfig",
    ("/sbin/ldconfig.real", "-p"): "/sbin/ldconfig.real",
}
_MISSING_TOOLS = {("lshw", "-class", "processor"), ("lshw", "-C", "display"),
                  ("dmidecode", "-t", "4"), ("dmidecode", "--type", "17"),
                  ("cpuid", "-1r"), ("lspci", "-vnnm")}
_HELPER = "/opt/java/openjdk/lib/jspawnhelper"


def startup_probe(pid, starts, exits):
    """Account for one Java subprocess, including failed executable path searches."""
    commands = []
    for line in starts:
        result = re.fullmatch(r'execve\("([^"]+)", (\[.*\]), 0x[0-9a-f]+(?: /\* \d+ vars? \*/)?\)'
                              r'\s+= (0|-1 ENOENT \(No such file or directory\))', line)
        check(result, "Unknown or incomplete child execution")
        path, args, status = result.groups()
        commands.append((path, tuple(json.loads(args)), status == "0"))
    helper, argv, ok = commands[0]
    check(ok and helper == _HELPER and len(argv) == 3 and argv[0] == helper
          and re.fullmatch(r'[\w.+-]+', argv[1]) and re.fullmatch(r'\d+:\d+:\d+', argv[2])
          and len(commands) >= 2, "Unattributed or incomplete Java child")
    command = commands[1][1]
    found = []
    for path, args, ok in commands[1:]:
        if ok:
            check(_BOOT_COMMANDS.get(args) == path, "Unexpected child invocation")
            found.append(args)
        else:
            check(not found and args == command and (args in _MISSING_TOOLS or args in _BOOT_COMMANDS)
                  and Path(path).name == args[0] and str(Path(path).parent) in {
                      "/opt/java/openjdk/bin", "/usr/local/sbin", "/usr/local/bin",
                      "/usr/sbin", "/usr/bin", "/sbin", "/bin"}, "Unexpected child lookup")
    if found:
        check(found == [command] or found == [("/sbin/ldconfig", "-p"), ("/sbin/ldconfig.real", "-p")],
              "Unexpected child chain")
    check(exits.get(pid) == (0 if found else 255), "Missing or inconsistent child exit")
    return {"pid":pid, "argv":command, "executed":found, "failedLookups":len(starts)-1-len(found)}


def connections(data, *, fresh, first=None):
    """Check every connect and exec from JVM start to its own clean exit."""
    entries = []
    exits = {}
    for line in data.splitlines():
        if not any(token in line for token in ("execve", "connect(", "exited with", "detached")):
            continue
        match = re.fullmatch(r'\s*(\d+)\s+(\d+\.\d+)\s+(.+)', line)
        check(match and "detached" not in line, "Missing syscall identity or detached trace")
        pid, timestamp, call = match.groups()
        exit_code = re.fullmatch(r'\+\+\+ exited with (\d+) \+\+\+', call)
        if exit_code:
            exits[int(pid)] = int(exit_code[1])
        else:
            entries.append((int(pid),float(timestamp),call))
    check(entries, "Missing JVM start")
    server, start, launch = entries[0]
    check(launch.startswith('execve("/opt/java/openjdk/bin/java", ') and launch.endswith("= 0")
          and exits.get(server) == 0, "Missing JVM start or exit")
    if first is not None:
        check(first["pid"] == server and start < first["time"]/1000, "Unmatched native JVM sample")
    probes = {}
    calls = []
    for pid, timestamp, call in entries[1:]:
        if call.startswith("connect("):
            # No exemption for startup connections, refused sockets or child requests.
            if "htons(11434)" in call:
                calls.append({"pid":pid, "time":timestamp, "syscall":call})
            continue
        check(first is not None and pid != server and start <= timestamp < first["time"]/1000,
              "Child execution outside server initialization")
        probes.setdefault(pid,[]).append(call)
    children = [startup_probe(pid, commands, exits) for pid,commands in probes.items()]
    check(bool(calls) == fresh, "Unexpected inference connection count")
    return {"connectAttempts":len(calls), "connections":calls, "children":len(children),
            "startupProbes":children, "pid":server, "firstSample":first["time"] if first else None,
            "traceSha256":sha(data.encode())}
