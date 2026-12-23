"""W07 player boundary. Keep this public source out of the later log draw."""
from ek00 import A, B, WHEAT, check_identity, key, ordinary
from suite import UUID_PATTERN, atomic, require


TARGET, NEIGHBOR, DEST = [6, 201, 5], [7, 201, 5], [9, 201, 7]
MATURE, YOUNG = [7, 201, 12], [7, 201, 10]
PUBLIC = "minecraft:spruce_log"


def gather(citizen, item, first=TARGET, last=NEIGHBOR):
    return " ".join(map(str, ["/aivillage", "kernel", "gather-log", citizen,
                              item.removeprefix("minecraft:"), 1, *first, *last, *DEST]))


def prepare(h):
    h.env["EK_ACTIVITY"] = "true"
    for marker in ("ek-custody", "ek-trace", "ek-movement"):
        (h.root / marker).touch()
    h.fresh(two=True)
    check_identity(h)
    h.enroll(A)
    h.console(["setblock 6 201 5 minecraft:spruce_log", "setblock 7 201 5 minecraft:oak_log"])
    h.command(B, "/aivillage enroll Farmer", "Enrolled Farmer")
    actor = h.wait(lambda: next((p for p in h.client_snapshot(B)["entities"]
                                 if p["name"] == "Farmer"), None), "The legacy worker is visible")
    h.command(B, "/aivillage home Farmer 9 201 7", "Work area set")
    h.console(["deop PlayerA", "deop PlayerB"], lifecycle=True)
    ordinary(h)
    h.actions_active = True
    return actor["uuid"]


def farm(h, actor):
    h.release_gate(B)
    start = h.snapshot()
    require("age=7" in start["blocks"][key(MATURE)] and "age=2" in start["blocks"][key(YOUNG)],
            "Need both ages of wheat")
    answer = h.command(B, "/aivillage food Farmer", "food: Farmer")
    h.wait(lambda: any(p["uuid"] == actor and p["inventory"].get(WHEAT) == 1
                       for p in h.snapshot()["actors"]), "One legacy wheat harvest", 120)
    status = h.command(B, "/aivillage status Farmer", "Farmer")
    end = h.snapshot()
    require("wheat=1 " in status and "age=2" in end["blocks"][key(YOUNG)],
            "Farm worker or immature crop changed")
    return dict(actor=actor, start=start["time"], end=end["time"], answer=answer, status=status)


def predecessor(h):
    farmer = prepare(h)
    trees = {p:sorted(h.client_snapshot(p)["tree"]["kernel"]) for p in (A, B)}
    require(all({"gather-oak", "gather-birch"} <= set(t) and "gather-log" not in t for t in trees.values()),
            "Unexpected predecessor log interface")
    text = gather(h.citizens[A], PUBLIC)
    start = h.snapshot()
    reply = h.command(A, text, "run=" + UUID_PATTERN + "|(?i:unknown or incomplete command|incorrect argument for command)")
    h.quiet(10)
    end = h.snapshot()
    for frame in (start, end):
        require(PUBLIC in frame["blocks"][key(TARGET)] and "minecraft:oak_log" in frame["blocks"][key(NEIGHBOR)]
                and not frame["drops"] and not frame["containers"][key(DEST)]
                and all(not p["inventory"] for p in frame["actors"]), "Unexpected harvest on the predecessor")
    require("run=" not in reply and start["players"][A]["runs"] == end["players"][A]["runs"]
            and h.model_calls() == {"needleCalls":0, "generationCalls":0}, "Old route started work")
    ticket = dict(outcome="observed failure", text=text, reply=reply, start=start["time"], end=end["time"],
                  trees=trees, worker=h.entities[A], players=h.players)
    atomic(h.root/"public-request.json", ticket)
    ticket["farm"] = farm(h, farmer)
    h.save_checkpoint()
    atomic(h.root/"public-request.json", ticket)
    return ticket
