"""GP-E2E-029. Real clients, ordinary chunk lifecycle/death, partial effects and restart."""
from __future__ import annotations

import json


def wait_for_reload(h, player, identifier, before, unloaded):
    """Require a native unload for every generation crossed during the return trip."""
    from suite import require
    generation = before["lifecycle"]["generation"]
    require(unloaded["lifecycle"]["generation"] == generation, "Unexpected pre-return generation")
    last_tick = unloaded["lifecycle"]["tick"]
    # Chunk tracking can cycle again while the two player tickets arrive. Read every
    # published sample, including those written while the teleport commands ran.
    with (h.root / "server/observations.jsonl").open("rb") as stream:
        def observe():
            nonlocal generation, last_tick
            while True:
                offset = stream.tell()
                line = stream.readline()
                if not line.endswith(b"\n"):
                    stream.seek(offset)
                    return None
                sample = json.loads(line)
                if sample["gameTick"] <= last_tick:
                    continue
                citizen = sample["knownPlayers"].get(player, {}).get("lifecycle", {}).get(identifier)
                if not citizen:
                    continue
                marker = citizen["lifecycle"]
                if marker["tick"] <= last_tick:
                    continue
                require(all(citizen[key] == before[key] for key in ("actor", "owner", "displayName")),
                        "Unload/reload changed identity, name or scope")
                if marker["event"] == "UNLOAD" and marker["source"] == "CHUNK_UNLOAD":
                    require(marker["generation"] == generation + 1, "Unwitnessed generation before unload")
                    generation = marker["generation"]
                    last_tick = marker["tick"]
                elif marker["event"] == "LOAD" and citizen["availability"] == "LOADED":
                    require(marker["generation"] == generation + 1, "Reload skipped an unwitnessed generation")
                    return citizen

        return h.wait(observe, "Same serialized native entity returned", 70)


def scenario(h):
    from suite import ARENA, DENIED_PATTERN, require, reconnect_players
    h.fresh(two=True, known=True)
    a, b = h.citizens["PlayerA"], h.citizens["PlayerB"]
    entity = h.entities["PlayerA"]
    h.command("PlayerA", "/aivillage kernel inference false", "admission=false")
    baseline = h.model_calls()

    def citizen(player, identifier):
        return (h.snapshot() or {}).get("knownPlayers", {}).get(player, {}).get("lifecycle", {}).get(identifier)

    before = h.wait(lambda: (c if (c := citizen("PlayerA", a)) and c["availability"] == "LOADED"
                            and c["lifecycle"]["event"] == "LOAD" else None),
                    "Verified pre-unload binding")
    # Disposable setup moves the spawn ticket away. The clients then leave normally;
    # production reconciliation only observes the resulting native unload callbacks.
    h.console(["fill 9996 200 9996 10004 200 10004 minecraft:stone", "setworldspawn 10000 201 10000"])
    for player in ("PlayerA", "PlayerB"):
        h.command(player, "/tp 10000 201 10000", "Teleported")
    unloaded = h.wait(lambda: (c if (c := citizen("PlayerA", a)) and c["availability"] == "UNLOADED"
                              and c["lifecycle"]["event"] == "UNLOAD" and c["lifecycle"]["acknowledged"] == 7 else None),
                      "Actual arena chunk unload", 100)
    require(unloaded["lifecycle"]["event"] == "UNLOAD", "Chunk absence inferred death")
    for player, pos in (("PlayerA", "2.5 201 5.5"), ("PlayerB", "15.5 201 5.5")):
        h.command(player, "/tp " + pos, "Teleported")
    reloaded = wait_for_reload(h, "PlayerA", a, before, unloaded)
    h.event("citizen-reloaded", {"before": before, "unloaded": unloaded, "after": reloaded})
    h.wait(lambda: (c if (c := citizen("PlayerB", b)) and c["availability"] == "LOADED"
                    and c["lifecycle"]["event"] == "LOAD" else None), "Independent citizen verified after reload")
    h.screenshot("PlayerA", "same-citizen-after-chunk-reload", chat=True)

    # Independent supplied field for B, prepared before either task under test.
    source_b = [14, 201, 7, 15, 201, 8]
    h.console([line for x in (14, 15) for z in (7, 8) for line in
               (f"setblock {x} 200 {z} minecraft:farmland[moisture=7]",
                f"setblock {x} 201 {z} minecraft:wheat[age=7]")])
    h.release_gate(); h.release_gate("PlayerB")
    initial = h.container(ARENA["destination"])
    h.actions_active = True
    run = h.submit(amount=6)
    h.wait(lambda: (v if (v := h.run_view("PlayerA", run)) and v["phase"] == "EXECUTING" else None),
           "Known running actor", 70)
    other_job = h.submit("PlayerB", amount=2, source=source_b, destination=ARENA["destinationB"], queued=True)
    partial = h.wait(lambda: (v if (v := h.run_view("PlayerA", run)) and v["phase"] != "TERMINAL"
                             and h.receipts(v, "DEPOSIT") > 0 else None), "Actual partial deposit before death", 80)
    # A vanilla player command supplies the actual engine death; no observer mutation.
    h.command("PlayerA", "/kill " + entity, "Killed")
    dead = h.wait(lambda: (c if (c := citizen("PlayerA", a)) and c["lifecycle"]["event"] == "DEATH"
                           and c["lifecycle"]["acknowledged"] == 7 else None), "Durable death cleanup")
    terminal = h.terminal("PlayerA", run)
    require(terminal.get("marker", {}).get("outcome") == "INTERRUPTED", "Citizen loss became success or cancellation")
    stored = h.container(ARENA["destination"]) - initial
    require(0 < stored < 6 and h.receipts(terminal, "DEPOSIT") == stored, "Partial physical delivery was lost or invented")
    job = terminal["responsibility"]
    require(job["state"] == "INTERRUPTED" and job["attempts"][-1]["uncertain"], "Uncertain responsibility became reusable")
    require(dead["actor"] == before["actor"] and dead["owner"] == before["owner"], "Death transferred identity or scope")
    h.wait(lambda: not any(l["state"] == "ACTIVE" for l in h.snapshot()["knownPlayers"]["PlayerA"].get("leases", [])),
           "Only affected holder's claims were released")
    foreign = h.wait(lambda: (j if (j := h.job_view("PlayerB", other_job)) and j["state"] == "SUCCEEDED" else None),
                     "Independent other-owner physical work", 150)
    require(foreign["fulfilled"] == 2 and h.menu_count("PlayerB", ARENA["destinationB"]) == 2,
            "Other worker/owner lost its valid progress")
    h.command("PlayerB", "/aivillage kernel status " + run, DENIED_PATTERN)
    require(a not in h.suggestions("PlayerB", "/aivillage kernel name "), "Dead identity leaked to another principal")
    receipts = terminal["receipts"]
    h.quiet(40)
    require(h.container(ARENA["destination"]) == initial + stored and h.run_view("PlayerA", run)["receipts"] == receipts,
            "Late effects or completion appeared after loss")
    h.actions_active = False
    h.screenshot("PlayerA", "interrupted-partial-delivery-after-death", chat=True)
    roster = h.snapshot()["knownPlayers"]["PlayerA"]["citizens"]
    h.console(['summon minecraft:villager 2.5 201 2.5 {PersistenceRequired:1b,CustomName:"Ada"}'])
    h.wait(lambda: any(actor["uuid"] != entity and actor.get("name") == "Ada"
                       for actor in h.snapshot()["actors"]), "Actual unrelated same-name successor")
    h.quiet(20)
    require(h.snapshot()["knownPlayers"]["PlayerA"]["citizens"] == roster
            and citizen("PlayerA", a)["lifecycle"]["event"] == "DEATH", "Same-name successor inherited a citizen")

    checkpoint = h.save_checkpoint()
    h.stop("server", hard=True)
    for player in ("PlayerA", "PlayerB"):
        h.wait(lambda: not h.action(player, "snapshot")["play"], "Crash disconnected " + player)
    h.start("server"); reconnect_players(h, ("PlayerA", "PlayerB"))
    recovered = h.wait(lambda: (c if (c := citizen("PlayerA", a)) and c["lifecycle"]["event"] == "DEATH" else None),
                       "Retained terminal identity after abrupt restart")
    require(recovered["availability"] == "UNAVAILABLE" and recovered["actor"] == before["actor"], "Crash revived a terminal binding")
    h.quiet(40)
    restored = h.run_view("PlayerA", run)
    require(restored["marker"]["effects"] == terminal["marker"]["effects"]
            and restored["responsibility"]["state"] == "INTERRUPTED"
            and restored["responsibility"]["attempts"][-1]["receipts"] == job["attempts"][-1]["receipts"],
            "Restart changed retained effects, receipts or responsibility")
    require(h.container(ARENA["destination"]) == initial + stored and h.model_calls() == baseline,
            "Restart replayed partial work or called a model")
    require(h.menu_count("PlayerA", ARENA["destination"]) == initial + stored, "Restarted client material state diverged")
    require(a in h.command("PlayerA", "/aivillage kernel citizens", "UNAVAILABLE"), "Inactive citizen missing from real client roster")
    h.command("PlayerA", "/aivillage kernel status " + run, "INTERRUPTED")
    h.screenshot("PlayerA", "terminal-citizen-and-materials-after-restart", chat=True)
    return {"citizen": a, "entity": entity, "run": run, "otherJob": other_job, "partial": partial,
            "terminal": terminal, "stored": stored, "checkpoint": checkpoint, "modelCalls": 0,
            "variants": {name: {"status": "PASS"} for name in
                         ("unload_reload", "partial_death", "scope_isolation", "restart", "unsupported_successor")}}
