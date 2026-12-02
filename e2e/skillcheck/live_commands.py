"""SKILL-COMMANDS: the kernel command surface, driven by two real clients (commands.md of the skills)."""
from __future__ import annotations

import re
import uuid

from run import family

UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
LITERALS = {"enroll", "harvest", "gather-oak", "gather-birch", "make-planks", "make-birch-planks", "make-sticks",
            "make-tables", "compose-birch-planks", "make-axes", "compose-axes", "compose-tables", "place-table",
            "provision-axe", "queue", "job-status", "job-cancel", "status", "cancel", "inference", "catalog", "name",
            "citizens", "ask", "blueprint-store", "blueprint-materials", "blueprint-status"}
CATALOG = (r"catalog=\[(.*)\] birchCatalog=\[.*\] birchPlankCatalog=\[.*\] oakCatalog=\[.*\] plankCatalog=\[.*\] "
           r"stickCatalog=\[.*\] axeCatalog=\[.*\] tableItemCatalog=\[.*\] placementCatalog=\[.*\] revision=\d+ "
           r"recentModelCalls=\d+ inference=(?:true|false)")
K = "/aivillage kernel "


def coords(*points) -> str:
    return " ".join(str(v) for point in points for v in point)


@family("SKILL-COMMANDS")
def commands(h, checks):
    from fixtures import ARENA
    h.fresh(two=True, known=True)
    a, b = h.citizens["PlayerA"], h.citizens["PlayerB"]
    src, dst = ARENA["source"], ARENA["destination"]
    calls = h.model_calls()

    def runs(player="PlayerA"):
        return set((h.snapshot() or {}).get("knownPlayers", {}).get(player, {}).get("runs", {}))

    def say(player, text, expected, timeout=30):
        """The feedback line, or the reason it did not come; never stops the family."""
        try:
            return h.command(player, K + text, expected, timeout)
        except Exception as error:
            return f"<no matching feedback: {str(error)[:200]}>"

    def tree(player):
        return set(h.client_snapshot(player)["tree"]["kernel"])

    # Tree and permissions (R-013, R-014).
    tree_a = tree("PlayerA")
    checks.expect("kernel-commands/RG-001", tree_a == LITERALS,
                  "exact" if tree_a == LITERALS else f"missing {sorted(LITERALS - tree_a)} extra {sorted(tree_a - LITERALS)}")
    h.console(["deop PlayerB"], lifecycle=True)
    tree_b = h.wait(lambda: (t if "enroll" not in (t := tree("PlayerB")) else None), "Deop refreshes the tree")
    expected_b = LITERALS - {"enroll", "inference"}
    checks.expect("kernel-commands/RG-002", tree_b == expected_b and tree_a == tree("PlayerA"),
                  "exact" if tree_b == expected_b else f"missing {sorted(expected_b - tree_b)} extra {sorted(tree_b - expected_b)}")

    # Bounds are syntax errors before any executor (R-014, R-022).
    before = runs()
    bounds = [say("PlayerA", f"gather-oak {a} 9 {coords(src, dst)}", r"Integer must not be more than 8"),
              say("PlayerA", f"make-axes {a} 5 {coords(dst, dst, dst)}", r"Integer must not be more than 4"),
              say("PlayerA", f"make-planks {a} 65 {coords(dst, dst)}", r"Integer must not be more than 64"),
              say("PlayerA", f"harvest {a} 2147483648 {coords(src, dst)}", r"Invalid integer")]
    checks.expect("kernel-commands/RG-003", not any(line.startswith("<") for line in bounds) and runs() == before,
                  " | ".join(bounds))

    # Enroll replay (R-020).
    replay = say("PlayerA", "enroll", r"Stand within 6 blocks of an unclaimed adult villager|Kernel actor=")
    checks.expect("kernel-commands/RG-004", replay == "Stand within 6 blocks of an unclaimed adult villager", replay)

    # Delivery commands (R-021).
    stranger = str(uuid.uuid4())
    unknown = say("PlayerA", f"harvest {stranger} 4 {coords(src, dst)}", r"run=|belongs to another principal")
    foreign = say("PlayerA", f"harvest {b} 4 {coords(src, dst)}", r"run=|belongs to another principal")
    wide = say("PlayerA", f"harvest {a} 4 0 201 0 16 201 16 {coords(dst)}", r"run=")
    checks.expect("kernel-commands/RG-005",
                  re.fullmatch(f"run={UUID} accepted=false reason=REQUEST_INVALID", unknown) is not None
                  and foreign == "This kernel run belongs to another principal"
                  and re.fullmatch(f"run={UUID} accepted=false reason=REQUEST_INVALID", wide) is not None,
                  f"{unknown} | {foreign} | {wide}")

    # Recipe and placement commands refuse unknown citizens (R-022, R-024).
    planks = say("PlayerA", f"make-planks {stranger} 4 {coords(dst, dst)}", r"run=|Citizen unavailable")
    axes = say("PlayerA", f"make-axes {stranger} 1 {coords(dst, dst, dst)}", r"run=|Citizen unavailable")
    table = say("PlayerA", f"place-table {stranger} {coords(dst, dst)}", r"run=|Citizen unavailable")
    checks.expect("kernel-commands/RG-006",
                  re.fullmatch(f"run={UUID} accepted=false reason=REQUEST_INVALID", planks) is not None
                  and axes == table == "Citizen unavailable in your control scope", f"{planks} | {axes} | {table}")

    # Composition commands refuse an inverted area (R-023).
    inverted = say("PlayerA", f"compose-birch-planks {a} 4 {coords(dst, dst)} 5 201 5 1 201 1",
                   r"Inverted area|Area span|Area volume|job=")
    checks.expect("kernel-commands/RG-007", inverted == "Inverted area", inverted)

    # Run status, cancel and suggestions of terminal runs (R-040, R-071).
    submitted = say("PlayerA", f"harvest {a} 1 {coords(src, dst)}", r"run=")
    run = (re.search(f"run=({UUID}) accepted=true", submitted) or [None, None])[1]
    status_run = say("PlayerA", f"status {run}", f"run={run}") if run else "<no run>"
    cancel_run = say("PlayerA", f"cancel {run}", f"run={run}") if run else "<no run>"
    unknown_run = say("PlayerA", f"status {stranger}", r"Unknown run|run=")
    checks.expect("kernel-commands/RG-009", bool(run) and status_run.startswith(f"run={run} ")
                  and cancel_run.startswith(f"run={run} ") and unknown_run == "Unknown run",
                  f"{submitted} | {status_run} | {cancel_run} | {unknown_run}")
    if run:
        try:
            h.terminal("PlayerA", run, 140)
        except Exception as error:
            h.event("skillcheck-note", {"terminal": str(error)[:200]})
        offered_status = h.suggestions("PlayerA", K + "status ")
        offered_cancel = h.suggestions("PlayerA", K + "cancel ")
        checks.expect("kernel-commands/RG-016", run in offered_status and run not in offered_cancel,
                      f"status offers {offered_status}; cancel offers {offered_cancel}")

    # Durable queue lines (R-030, R-031).
    queued = say("PlayerA", f"queue {a} 2 {coords(src, dst)}", r"job=")
    job = (re.search(f"job=({UUID})", queued) or [None, None])[1]
    status_line = say("PlayerA", f"job-status {job}", r"job=|Job unavailable") if job else "<no job>"
    cancel_line = say("PlayerA", f"job-cancel {job}", r"cancellation=|Job unavailable") if job else "<no job>"
    checks.expect("kernel-commands/RG-008",
                  re.fullmatch(f"job={UUID} accepted=true", queued) is not None
                  and re.fullmatch(f"job={job} state=[A-Z_]+ delivered=\\d+ reason=\\S+", status_line) is not None
                  and re.fullmatch(f"job={job} cancellation=(true|false) reason=\\S+", cancel_line) is not None,
                  f"{queued} | {status_line} | {cancel_line}")

    # ask without an interpreter, inference without a backend (R-041, R-043).
    ask = say("PlayerA", f"ask Ada, harvest 1 wheat from {','.join(map(str, src[:3]))} through "
                         f"{','.join(map(str, src[3:]))} and deliver it to the container at {','.join(map(str, dst))}.",
              r"interpretation=|UNAVAILABLE|Private interpretation")
    checks.expect("kernel-commands/RG-010", "UNAVAILABLE" in ask and h.model_calls() == calls, ask)
    inference = say("PlayerA", "inference true", r"admission=|COGNITIVECRAFT_OLLAMA_MODEL")
    checks.expect("kernel-commands/RG-011",
                  inference == "Set COGNITIVECRAFT_OLLAMA_MODEL or COGNITIVECRAFT_NEEDLE_DIR for local inference", inference)

    # catalog, name and citizens lines (R-044, R-045; citizen-registry R-022).
    catalog = say("PlayerA", "catalog", r"catalog=")
    entries = (re.fullmatch(CATALOG, catalog) or [None, ""])[1]
    checks.expect("kernel-commands/RG-012", re.fullmatch(CATALOG, catalog) is not None and all(
        re.fullmatch(r"[0-9a-f]{64}/[A-Z_]+/[A-Z_]+", e) for e in filter(None, entries.split(", "))), catalog)
    assessed = [e.split("/") for e in filter(None, entries.split(", "))]
    checks.expect("artifact-compatibility/RG-001", bool(assessed) and all(e[1:] == ["ADMITTED", "COMPATIBLE"] for e in assessed),
                  catalog)
    renamed = say("PlayerA", f"name {a} Ada Lovelace", r"citizen=|Name: ")
    listed = say("PlayerA", "citizens", r"citizens=")
    same = say("PlayerB", f"name {b} Ada Lovelace", r"citizen=|Name: ")
    listed_b = say("PlayerB", "citizens", r"citizens=")
    checks.expect("kernel-commands/RG-013",
                  re.fullmatch(f"citizen={a} name=Ada Lovelace( \\(saving name\\))?", renamed) is not None
                  and re.fullmatch(f"citizens=\\[Ada Lovelace id={a} availability=[A-Z_]+\\] more=false", listed) is not None,
                  f"{renamed} | {listed}")
    checks.expect("citizen-registry/RG-005",
                  same.startswith(f"citizen={b} name=Ada Lovelace") and f"id={a}" in listed and "Ada Lovelace" in listed
                  and f"id={b}" in listed_b and f"id={a}" not in listed_b and f"[Ada id={a}" not in listed,
                  f"{renamed} | {same} | {listed} | {listed_b}")

    # Suggestions (R-071, R-072).
    names_a, names_b = h.suggestions("PlayerA", K + "name "), h.suggestions("PlayerB", K + "name ")
    garbage = h.suggestions("PlayerA", K + "status not-a-uuid")
    checks.expect("kernel-commands/RG-015", names_a == [a] and names_b == [b] and garbage == [],
                  f"A {names_a}; B {names_b}; not-a-uuid {garbage}")

    # Foreign ids answer like unknown ids; operator role widens nothing (R-080, R-081, R-082).
    pairs = []
    if run:
        pairs.append(("status", say("PlayerB", f"status {run}", r".+"), say("PlayerB", f"status {stranger}", r".+")))
        pairs.append(("cancel", say("PlayerB", f"cancel {run}", r".+"), say("PlayerB", f"cancel {stranger}", r".+")))
    if job:
        pairs.append(("job-status", say("PlayerB", f"job-status {job}", r".+"), say("PlayerB", f"job-status {stranger}", r".+")))
    pairs.append(("name", say("PlayerB", f"name {a} Mira", r".+"), say("PlayerB", f"name {stranger} Mira", r".+")))
    checks.expect("kernel-commands/RG-017", bool(pairs) and all(f == u for _, f, u in pairs),
                  "; ".join(f"{k}: foreign '{f}' unknown '{u}'" for k, f, u in pairs))
    queued_b = say("PlayerB", f"queue {b} 1 {coords(src, ARENA['destinationB'])}", r"job=")
    job_b = (re.search(f"job=({UUID})", queued_b) or [None, None])[1]
    harvest_b = say("PlayerA", f"harvest {b} 1 {coords(src, dst)}", r"run=|belongs to another principal")
    peek_b = say("PlayerA", f"job-status {job_b}", r"job=|Job unavailable") if job_b else "<no job>"
    checks.expect("kernel-commands/RG-018", harvest_b == "This kernel run belongs to another principal"
                  and peek_b == "Job unavailable in your scope", f"{harvest_b} | {peek_b}")
    if job_b:
        say("PlayerB", f"job-cancel {job_b}", r"cancellation=")
    checks.expect("kernel-commands/RG-020", h.model_calls() == calls, f"model calls {calls} -> {h.model_calls()}")
    h.screenshot("PlayerA", "commands-checked", chat=True)
