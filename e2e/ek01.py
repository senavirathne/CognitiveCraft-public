"""W01 player requests. The two requested outputs are roles, never method IDs."""
import re

from ek00 import A, B, ordinary
from suite import UUID_PATTERN, atomic, require


def request(citizen, source, left, right):
    """An unordered pair of output roles and an input store."""
    def output(role):
        item, target = role
        return [item, *target]
    return " ".join(map(str, ["/aivillage", "kernel", "procedure", citizen,
                              *output(left), *output(right), "from", *source]))


def assert_visible(trees):
    for player in (A, B):
        nodes = set(trees[player])
        require({"make-planks", "make-sticks"} <= nodes and not {"enroll", "inference"} & nodes,
                "Need a player who can already request both individual outcomes")
        require("procedure" in nodes, "The ordinary player has no bounded procedure command")


def public_example(h):
    """Public regression only. Exclude these bindings from the independent draw."""
    trees = {p: sorted(h.client_snapshot(p)["tree"]["kernel"]) for p in (A, B)}
    text = request(h.citizens[A], [17, 201, 7], ("stick", [9, 201, 7]), ("oak_planks", [7, 201, 9]))
    before = h.snapshot()
    response = h.command(A, text, "run="+UUID_PATTERN+"|(?i:unknown or incomplete command|incorrect argument for command)")
    h.quiet(5)
    after = h.snapshot()
    record = {"request": text, "trees": trees, "response": response,
              "before": before["gameTick"], "after": after["gameTick"],
              "stock": [s["containerSlots"] for s in (before, after)],
              "calls": [s["generationCalls"] for s in (before, after)],
              "runs": [sorted(s["players"][A]["runs"]) for s in (before, after)]}
    atomic(h.root / "cases/W01-INGRESS/request.json", record)
    if "procedure" not in trees[A]:
        require(all(record[k][0] == record[k][1] for k in ("stock", "calls", "runs")),
                "Unrecognized procedure changed the world")
    assert_visible(trees)
    require("accepted=true" in response, "Two known actions could not be requested together")
    return re.search("run=("+UUID_PATTERN+")", response).group(1)


def ingress(h):
    h.fresh(two=True)
    h.enroll()
    h.enroll(B, "Mira")
    h.console(["deop PlayerA", "deop PlayerB"], lifecycle=True)
    ordinary(h)
    h.actions_active = True
    return public_example(h)
