"""Evidence checks of the compiled skills, the production binary and the harness's own records.

The claims compared come from the skills repository: contracts/skill-ir.md (statement and expression forms),
contracts/primitives.md (the primitive table, copied to primitives.json) and the record formats of the
client-e2e-harness skill (operations.md sections 5 to 8).
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import uuid
import zipfile
from pathlib import Path

from checks_storage import data_dirs, shape_problem, verdict, where
from evidence import HERE, Pass, Result, check, member, sha256, strict

JAR = "fabric/build/libs/ai-villages-0.1.0.jar"
STATEMENTS = {"bind": "op,name,type,value", "if": "op,test,then,else", "repeat": "op,count,body", "result": "op,value",
              "call/primitive": "op,kind,id,version,fingerprint,args,into", "call/skill": "op,kind,ref,args,into"}
EXPRESSIONS = ({"param"}, {"local"}, {"int"}, {"bool"}, {"operator", "left", "right"})
IR_ROOT = "body,capability,capabilityVersion,dependencies,schema=1"


def bodies(view: Pass):
    for folder in data_dirs(view, "skills/v1"):
        for path in sorted((folder / "bodies").glob("*.json")):
            yield path, strict(path.read_text())


def statements(block):
    for statement in block or []:
        yield statement
        for key in ("then", "else", "body"):
            if isinstance(statement.get(key), list):
                yield from statements(statement[key])


def expression_problems(node, at: str) -> list[str]:
    if not isinstance(node, dict) or set(node) not in EXPRESSIONS:
        return [f"{at}: expression {json.dumps(node)[:80]}"]
    if "operator" in node:
        return expression_problems(node["left"], at + ".left") + expression_problems(node["right"], at + ".right")
    return []


@check("ir-grammar")
def ir_grammar(view: Pass) -> Result:
    """Every stored body's IR uses only the root, statement and expression forms of skill-ir.md, each with
    exactly its members."""
    checked, problems = [], []
    for path, body in bodies(view):
        checked.append(path)
        ir, label = body.get("ir"), where(view, path)
        if problem := shape_problem(ir, IR_ROOT):
            problems.append(f"{label} ir root {problem}")
            continue
        for statement in statements(ir["body"]):
            op = statement.get("op")
            form = f"call/{statement.get('kind')}" if op == "call" else op
            if form not in STATEMENTS:
                problems.append(f"{label}: unknown statement {form}")
                continue
            if problem := shape_problem(statement, STATEMENTS[form]):
                problems.append(f"{label} {form} {problem}")
            for key in ("value", "test", "count"):
                if key in statement:
                    problems.extend(f"{label} {p}" for p in expression_problems(statement[key], f"{form}.{key}"))
            for name, value in (statement.get("args") or {}).items():
                problems.extend(f"{label} {p}" for p in expression_problems(value, f"{form}.args.{name}"))
    return verdict(view, checked, problems, "a stored skill body")


@check("primitive-fingerprints")
def primitive_fingerprints(view: Pass) -> Result:
    """Every primitive call in a stored body names a primitive of the closed table at version 1, with the
    table's fingerprint."""
    table = {row["id"]: row["fingerprint"] for row in json.loads((HERE / "primitives.json").read_text())}
    checked, problems, calls = [], [], 0
    for path, body in bodies(view):
        checked.append(path)
        for statement in statements(member(body, "ir.body")):
            if statement.get("op") == "call" and statement.get("kind") == "primitive":
                calls += 1
                ident = statement.get("id")
                if ident not in table:
                    problems.append(f"{where(view, path)}: {ident} is not in the primitive table")
                elif statement.get("fingerprint") != table[ident] or statement.get("version") != 1:
                    problems.append(f"{where(view, path)}: {ident} v{statement.get('version')} fingerprint "
                                    f"{statement.get('fingerprint')} instead of {table[ident]}")
    result = verdict(view, checked, problems, "a stored skill body")
    return Result(result.outcome, f"{calls} primitive call(s); " + result.observed, result.evidence) \
        if result.outcome == "PASS" else result


def production_jar(view: Pass):
    path = view.repo / JAR
    return (zipfile.ZipFile(path), path) if path.is_file() else (None, path)


@check("jar-mod-json")
def jar_mod_json(view: Pass, members: str) -> Result:
    archive, path = production_jar(view)
    if archive is None:
        return Result("NOT_RUN", "no production archive")
    value = json.loads(archive.read("fabric.mod.json"))
    problem = shape_problem(value, members)
    return Result("FAIL" if problem else "PASS", problem or json.dumps(value)[:400], JAR)


@check("jar-mixins")
def jar_mixins(view: Pass, members: str, names: str) -> Result:
    """The mixin configuration has exactly these members and registers exactly these simple class names."""
    archive, path = production_jar(view)
    if archive is None:
        return Result("NOT_RUN", "no production archive")
    value = json.loads(archive.read("ai-villages.mixins.json"))
    problems = [p for p in [shape_problem(value, members)] if p]
    if sorted(value.get("mixins", [])) != sorted(names.split(",")):
        problems.append(f"mixins {value.get('mixins')} instead of {names.split(',')}")
    return Result("FAIL" if problems else "PASS", "; ".join(problems) or json.dumps(value)[:400], JAR)


# ---------------------------------------------------------------- the harness's own records

EVENT_KINDS = {"driver", "play", "disconnect", "action", "screenshot", "tab-key", "feedback", "suggestion-request",
               "suggestion-response", "command-tree", "entity-add", "entity-remove", "item-state", "block-update",
               "menu-content", "menu-slot"}
SUPERVISOR_KINDS = set("""start stop sigkill container-runtime docker-images console-mailbox-retired fixture-setup
console-lifecycle command suggestions screenshot-evidence certified-fixture-source supported-legacy-fixture
fixture-model-counters fixture-world-scopes acknowledged-world-checkpoint needle-sigstop needle-resume
resource-observation-error family-start family-result reuse-fixture-before reuse-fixture-ready
assessment-physical-sample assessment-clock-control assessment-intake-publication-retry assessment-cleanup-error
assessment-generator-unavailable assessment-scenario-start assessment-scenario-result""".split())
OBSERVER = ("arenaLoaded,arenaTicking,actors,blocks,brokerStats,containers,drops,gameTick,generationCalls,java,"
            "knownPlayers,needleCalls,pid,placementColumnsClear,players,primitiveDiagnostics,retention,tick,time,"
            "kernelLoading?,assessmentVanillaRecipes?,assessmentLanguage?")
CLIENT = "play,singleplayer,gameLoaded,screen,uuid?,pos?,tree?,entities?,blocks?,standable?,menu?,slots?"
PROCESS = "pid,start,kind,command,releaseSha256,javaVersion,retiredControls,mods,renderEnvironment"
METADATA = ("schema=1,repository,sourceCommit,sourceTree,dirty,releaseSha256,fixtureInstance,topology,port,"
            "minecraft=\"26.3\",loader=\"0.19.5\",fabricApi=\"0.161.0+26.3\",runtime,started,sourceBranch,"
            "reviewedHeadCommit,ci,host,toolchain,binaries,assessment?")
SCREENSHOT = ("path,tick,screen,family,checkpoint,player,sha256,bytes,width,height,sourceCommit,releaseSha256,time,"
              "nativeClientFrame=true")


def harness_roots(view: Pass) -> list[Path]:
    """Scenario roots written by the existing harness (the skill-check runner's own roots are excluded)."""
    roots = []
    for root in view.roots():
        result = root / "results.json"
        if result.is_file() and json.loads(result.read_text()).get("profile") == "skillcheck":
            continue
        roots.append(root)
    return roots


def lines(path: Path):
    for number, text in enumerate(path.read_text(errors="replace").splitlines(), 1):
        if text.strip():
            yield number, json.loads(text)


@check("harness-events")
def harness_events(view: Pass) -> Result:
    checked, problems = [], []
    for root in harness_roots(view):
        for path in sorted(root.glob("clients/*/events.jsonl")):
            checked.append(path)
            for number, event in lines(path):
                if set(event) != {"time", "kind", "player", "data"} or event["kind"] not in EVENT_KINDS:
                    problems.append(f"{where(view, path)} line {number}: {sorted(event)} kind {event.get('kind')}")
                    break
    return verdict(view, checked, problems, "a client event trace")


@check("harness-supervisor")
def harness_supervisor(view: Pass) -> Result:
    """Every supervisor.jsonl line is {time, kind, data}; the supervisor's own kinds are those of section 8.3
    and journeys may add theirs (R-034), so only the line form and the presence of the own kinds are compared."""
    checked, problems, seen = [], [], set()
    for root in harness_roots(view):
        path = root / "supervisor.jsonl"
        if not path.is_file():
            continue
        checked.append(path)
        for number, event in lines(path):
            seen.add(event.get("kind"))
            if set(event) != {"time", "kind", "data"}:
                problems.append(f"{where(view, path)} line {number}: members {sorted(event)}")
                break
    own = {"start", "stop", "container-runtime", "docker-images", "command", "family-start", "family-result"}
    if checked and own - seen:
        problems.append(f"supervisor kinds never written: {sorted(own - seen)}")
    result = verdict(view, checked, problems, "a supervisor log")
    return Result(result.outcome, f"journey kinds beyond section 8.3: {sorted(seen - SUPERVISOR_KINDS)}; " + result.observed,
                  result.evidence) if result.outcome == "PASS" else result


@check("harness-snapshots")
def harness_snapshots(view: Pass) -> Result:
    checked, problems = [], []
    for root in harness_roots(view):
        server = root / "server/snapshot.json"
        if server.is_file():
            checked.append(server)
            if problem := shape_problem(json.loads(server.read_text()), OBSERVER):
                problems.append(f"{where(view, server)} {problem}")
        for path in sorted(root.glob("clients/*/observations.jsonl")):
            for number, line in lines(path):
                problem = shape_problem(line, "time,request,state") or shape_problem(line["state"], CLIENT)
                if problem:
                    problems.append(f"{where(view, path)} line {number} {problem}")
                    break
    return verdict(view, checked, problems, "an observer snapshot")


def offline_uuid(name: str) -> str:
    digest = bytearray(hashlib.md5(("OfflinePlayer:" + name).encode()).digest())
    digest[6] = (digest[6] & 0x0F) | 0x30
    digest[8] = (digest[8] & 0x3F) | 0x80
    return str(uuid.UUID(bytes=bytes(digest)))


@check("harness-processes")
def harness_processes(view: Pass) -> Result:
    """process.json and metadata.json have their members; a client logs in with its offline uuid."""
    checked, problems = [], []
    for root in harness_roots(view):
        for path in sorted(root.glob("**/process.json")):
            checked.append(path)
            value = json.loads(path.read_text())
            if problem := shape_problem(value, PROCESS):
                problems.append(f"{where(view, path)} {problem}")
            elif value["kind"] == "client":
                player = path.parent.name
                if offline_uuid(player).replace("-", "") not in value["command"]:
                    problems.append(f"{where(view, path)}: command lacks the offline uuid of {player}")
        metadata = root / "metadata.json"
        if metadata.is_file() and (problem := shape_problem(json.loads(metadata.read_text()), METADATA)):
            problems.append(f"{where(view, metadata)} {problem}")
    return verdict(view, checked, problems, "a process record")


@check("harness-screenshots")
def harness_screenshots(view: Pass) -> Result:
    checked, problems, count = [], [], 0
    for root in harness_roots(view):
        index = root / "screenshots.json"
        if not index.is_file():
            continue
        checked.append(index)
        captures = json.loads(index.read_text()).get("captures", [])
        if len(captures) > 160:
            problems.append(f"{where(view, index)} has {len(captures)} captures")
        for row in captures:
            count += 1
            image = root / row.get("path", "")
            data = image.read_bytes() if image.is_file() else b""
            if (problem := shape_problem(row, SCREENSHOT)) or not (
                    data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) > 1024 and sha256(data) == row["sha256"]
                    and int.from_bytes(data[16:20], "big") >= 800 and int.from_bytes(data[20:24], "big") >= 600):
                problems.append(f"{where(view, index)} {row.get('path')}: {problem or 'image does not match its row'}")
    result = verdict(view, checked, problems, "a screenshot index")
    return Result(result.outcome, f"{count} capture(s); " + result.observed, result.evidence) \
        if result.outcome == "PASS" else result


@check("harness-results")
def harness_results(view: Pass) -> Result:
    """results.json has its envelope; an executed passing journey carries duration, evidence and at least one
    screenshot; a journey not run has one of the two fixed reasons."""
    checked, problems = [], []
    skipped = {"Not reached after earlier failure", "Outside selected profile"}
    for root in harness_roots(view):
        path = root / "results.json"
        if not path.is_file():
            continue
        checked.append(path)
        value = json.loads(path.read_text())
        if problem := shape_problem(value, "schema=1,profile,envelope=\"metadata.json\",configurationManifest,trace,results"):
            problems.append(f"{where(view, path)} {problem}")
            continue
        for row in value["results"]:
            if row.get("status") == "PASS" and not (row.get("screenshots") and "evidence" in row and "duration" in row):
                problems.append(f"{where(view, path)} {row.get('id')}: PASS without duration, evidence or screenshots")
            if row.get("status") == "NOT_EXECUTED" and row.get("reason") not in skipped:
                problems.append(f"{where(view, path)} {row.get('id')}: NOT_EXECUTED reason {row.get('reason')}")
    return verdict(view, checked, problems, "a results file")


@check("certified-seed")
def certified_seed(view: Pass) -> Result:
    """The certified seed binds the production archive's semantic digest and the SHA-256 of every world file."""
    certificate = view.repo / "build/e2e-certified-seed/certificate.json"
    if not certificate.is_file():
        return Result("NOT_RUN", "no certified seed in this checkout")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # this checkout's harness, not the evaluated tree
    from runtime import semantic_jar  # the harness's own digest of the archive's named entries
    value = json.loads(certificate.read_text())
    problems = []
    if value.get("semanticJarSha256") != semantic_jar(view.repo / JAR):
        problems.append("semanticJarSha256 differs from the production archive")
    for item in value.get("files", []):
        path = certificate.parent / "game" / item["path"]
        if not path.is_file() or sha256(path.read_bytes()) != item["sha256"]:
            problems.append(f"world file {item['path']} differs from the certificate")
    rel = "e2e-certified-seed/certificate.json"
    return Result("FAIL" if problems else "PASS", "; ".join(problems[:6]) or f"{len(value.get('files', []))} files bound", rel)


def store_json(view: Pass):
    """Every decoded live document of the JSON and JSON-lines stores, with its path."""
    from checks_storage import ROWS
    for directory, row in ROWS.items():
        for folder in data_dirs(view, directory):
            path = folder / row.live
            if not path.is_file() or path.suffix not in (".json", ".jsonl"):
                continue
            text = path.read_text()
            for document in (text.split("\n")[:-1] if path.suffix == ".jsonl" else [text]):
                yield path, strict(document)


def values_of(node, key: str):
    if isinstance(node, dict):
        for name, value in node.items():
            if name == key:
                yield value
            yield from values_of(value, key)
    elif isinstance(node, list):
        for item in node:
            yield from values_of(item, key)


@check("reason-constants")
def reason_constants(view: Pass, constants: str) -> Result:
    """Every non-empty `reason` stored by any store is a Reason constant of the domain model."""
    allowed, seen, checked, problems = set(constants.split(",")), set(), [], []
    for path, document in store_json(view):
        if path not in checked:
            checked.append(path)
        for value in values_of(document, "reason"):
            if isinstance(value, str) and value:
                seen.add(value)
                if value not in allowed:
                    problems.append(f"{where(view, path)}: reason {value}")
    result = verdict(view, checked, sorted(set(problems)), "a store document")
    return Result(result.outcome, f"reasons seen {sorted(seen)}; " + result.observed, result.evidence) \
        if result.outcome == "PASS" else result


@check("job-allowance")
def job_allowance(view: Pass, *args: str) -> Result:
    """Every stored job (of `capability=<name>` when given) has the allowance maxima of one named budget profile
    (kinds not listed are 0)."""
    capability, table = None, {}
    for arg in args:
        name, _, value = arg.partition("=")
        if name == "capability":
            capability = value
        else:
            table[name] = {k: int(v) for k, v in (pair.split(":") for pair in value.split(","))}
    checked, problems, used = [], [], set()
    for path, document in store_json(view):
        maxima = member(document, "allowance.maxima")
        if document.get("kind") != "job" or not isinstance(maxima, dict):
            continue
        if capability is not None and member(document, "request.request.capability") != capability:
            continue
        if path not in checked:
            checked.append(path)
        nonzero = {k: v for k, v in maxima.items() if v}
        match = next((name for name, values in table.items() if values == nonzero), None)
        if match is None:
            problems.append(f"{where(view, path)} job {document.get('id')}: maxima {nonzero}")
        else:
            used.add(match)
    result = verdict(view, checked, sorted(set(problems)), "a stored job")
    return Result(result.outcome, f"profiles matched {sorted(used)}; " + result.observed, result.evidence) \
        if result.outcome == "PASS" else result


@check("harness-mailbox")
def harness_mailbox(view: Pass) -> Result:
    """request.json holds `id` and `action` within 32,768 bytes; response.json answers with `id` and `result`,
    or `error`."""
    checked, problems = [], []
    for root in harness_roots(view):
        for box in sorted(root.glob("clients/*")):
            request, response = box / "request.json", box / "response.json"
            if not (request.is_file() and response.is_file()):
                continue
            checked.append(request)
            sent, answer = json.loads(request.read_text()), json.loads(response.read_text())
            if request.stat().st_size > 32_768 or not {"id", "action"} <= set(sent):
                problems.append(f"{where(view, request)} {sorted(sent)}")
            if not (set(answer) in ({"id", "result"}, {"error"}) or set(answer) == {"id", "error"}):
                problems.append(f"{where(view, response)} {sorted(answer)}")
    return verdict(view, checked, problems, "a client mailbox")
