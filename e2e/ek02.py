"""W02 public discovery regression against the W01 two-output request."""
from ek00 import A, B
from suite import atomic, require


def assert_discovery(record, identifier, admitted):
    require("procedure" in record["commands"] and "chat" in record["commands"], "Missing W01 or named chat")
    require("learned" in record["commands"], "No contextual learned-work command")
    require((identifier in record["suggestions"]) == admitted, "Unexpected contextual method")
    require((identifier in record["reply"]) == admitted, "Clarification and completion disagree")


def discover(h, player, name):
    commands = sorted(h.client_snapshot(player)["tree"]["kernel"])
    prefix = f"/aivillage kernel learned {name} "
    before = h.snapshot()
    if "learned" in commands:
        values = h.suggestions(player, prefix)
    else:
        # Brigadier completes unknown literals locally. No server transaction exists.
        values = h.action(player, "suggest", text=prefix)["suggestions"]
    reply = h.command(player, f"/aivillage kernel chat {name} what have you learned?",
                      r"Learned work|Hello\.|Hi there|Clarify|UNSUPPORTED_EFFECT")
    h.quiet(5)
    after = h.snapshot()
    require(all(before[k] == after[k] for k in ("containerSlots", "generationCalls", "needleCalls"))
            and all(before["players"][p]["runs"].keys() == after["players"][p]["runs"].keys()
                    for p in (A, B)), "Discovery caused work")
    return {"commands": commands, "prefix": prefix, "suggestions": values, "reply": reply,
            "start": before["gameTick"], "end": after["gameTick"], "slots": after["containerSlots"]}


def public_probe(h, parent=None):
    record = discover(h, A, "Ada")
    label = "after" if parent else "before"
    folder = h.root/"cases/W02-PUBLIC"
    atomic(folder/(label+".json"), record)
    h.screenshot(A, "learned-work-" + label, chat=True)
    if parent:
        import json
        prior = json.loads((folder/"before.json").read_bytes())
        identifier = "oak_planks-stick-" + parent[:12]
        if h.profile == "ek02-public-base":
            require(all("learned" not in row["commands"] and not row["suggestions"]
                        and identifier not in row["reply"] for row in (prior, record)),
                    "Revisit predecessor discovery behavior")
            return
        assert_discovery(prior, identifier, False)
        assert_discovery(record, identifier, True)
