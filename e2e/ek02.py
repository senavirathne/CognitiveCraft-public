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


def rename(h, player, name):
    citizen = h.citizens[player]
    h.command(player, f"/aivillage kernel name {citizen} {name}", "name=" + name)
    h.wait(lambda: name + " id=" + citizen in h.command(player, "/aivillage kernel citizens", "citizens="),
           "Published name for the same citizen")


def denied(h, player, text, pattern):
    before = h.snapshot()
    reply = h.command(player, text, pattern)
    h.quiet(5)
    after = h.snapshot()
    require(all(before[k] == after[k] for k in ("containerSlots", "generationCalls", "needleCalls"))
            and all(before["players"][p]["runs"].keys() == after["players"][p]["runs"].keys()
                    for p in (A, B)), "Denied request caused work")
    return reply


def addresses(h):
    """Invoke the same saved admission through ordinary clients on independent stopped copies."""
    from ek00 import no_research, provider, restart, shutdown, stop_service, traffic
    from ek01 import PLANK, STICK, TABLE, LOG, read_assignment, run_id
    from ek_evidence import inventory
    from suite import read
    require(h.topology == "compose" and h.seed is None, "Use the frozen installation")
    blind = h.root.parent/"blind"
    source = blind/"stopped/blind"
    case = read(blind/"review/result.json")
    require(case["pass"], "Missing W01 review")
    _, replay = read_assignment(case["selected"])
    identity = read(blind/"review-input.json")
    h.players, h.citizens, h.entities = (identity[k] for k in ("players", "citizens", "entities"))
    chosen = read(h.root.parent/"address-selection.json")["selected"]
    prefix, similar, renamed = (chosen[k] for k in ("wording", "neighbor", "rename"))
    require(prefix in ("please use", "use") and all(n.isascii() and n.isalpha() and 2 <= len(n) <= 12
            for n in (similar, renamed)) and len({"Ada", similar, renamed}) == 3, "Invalid name draw")
    stores = [replay.roles[PLANK], replay.roles[replay.product]]
    require(chosen["relay"] in stores, "Invalid relay draw")
    relay = chosen["relay"]
    target, = [p for p in stores if p != relay]
    parent = read(blind/"cases/W01-BLIND/learn.json")["view"]["marker"]["artifactSha256"]
    plank = read(blind/"cases/W01-BLIND/make-planks.json")["view"]["marker"]["artifactSha256"]
    private = "oak_planks-" + replay.product.split(":")[1] + "-" + parent[:12]
    shared = "oak_planks-" + plank[:12]
    folder = h.root/"cases"/h.family
    world = h.root/"server/game/world"
    stopped = h.root/"stopped"
    stopped.mkdir()
    (h.root/"ek-custody").touch()
    (h.root/"ek-trace").touch()
    atomic(h.root/"ek-observe-recipes.json", [PLANK, STICK, TABLE])
    h.env["EK_CONVERSATION"] = "true"
    provider(h)
    traffic(h, "before", family=h.family)
    stop_service(h)
    installation = inventory(source)
    args = " ".join(map(str, ["from", *replay.source, "to", *relay]))
    single = shared + " " + args
    pair = private + " " + args + " and " + " ".join(map(str, target))
    for lane in ("chat", "typed", "shared"):
        restart(h, source, lane, True)
        rename(h, B, similar)
        owner = discover(h, A, "Ada")
        assert_discovery(owner, private, True)
        assert_discovery(owner, shared, True)
        other = discover(h, B, similar)
        assert_discovery(other, private, False)
        assert_discovery(other, shared, True)
        h.screenshot(B, lane + "-visible", chat=True)
        name = "Ada"
        if lane == "typed":
            rename(h, A, renamed)
            name = renamed
            require(not h.suggestions(A, "/aivillage kernel learned Ada "), "Former name retained access")
            denied(h, A, "/aivillage kernel chat Ada what have you learned?", "Citizen unavailable")
            assert_discovery(discover(h, A, name), private, True)
        for foreign in (name, h.citizens[A]):
            require(not h.suggestions(B, f"/aivillage kernel learned {foreign} "), "Foreign suggestion")
            denied(h, B, f"/aivillage kernel learned {foreign} {pair}", "Choose one available citizen")
            denied(h, B, f"/aivillage kernel chat {foreign} {prefix} {pair}", "Citizen unavailable")
        denied(h, B, f"/aivillage kernel learned {similar} {pair}", "Choose an available method")
        denied(h, B, f"/aivillage kernel chat {similar} {prefix} {pair}", "Choose an available method")
        person = B if lane == "shared" else A
        text = {"chat":f"/aivillage kernel chat {name} {prefix} {pair}",
                "typed":f"/aivillage kernel learned {name} {pair}",
                "shared":f"/aivillage kernel learned {similar} {single}"}[lane]
        for pos, item in [(replay.source, LOG), (relay, PLANK), (target, replay.product)]:
            require(h.menu_count(person, pos, item) == int(item == LOG), "Incorrect starting slot")
        run = run_id(h, text, person)
        view = h.terminal(person, run, 180)
        atomic(folder/(lane+".json"), {"run": run, "view": view, "text": text})
        require(view["marker"]["outcome"] == "SUCCEEDED" and view["marker"]["modelCalls"] == 0
                and view["marker"]["artifactSha256"] == (plank if person == B else parent), "Wrong body")
        for pos, item in [(replay.source, LOG), (relay, PLANK), (target, replay.product)]:
            h.menu_count(person, pos, item)
        if lane == "shared":
            h.command(B, f"/aivillage kernel personal-learning {h.citizens[B]} confirm", "personal-learning=APPLIED")
            revoked = discover(h, B, similar)
            assert_discovery(revoked, shared, False)
            assert_discovery(revoked, private, False)
            h.screenshot(B, "after-revocation", chat=True)
            denied(h, B, text, "Choose an available method")
            denied(h, B, f"/aivillage kernel chat {similar} {prefix} {single}", "Choose an available method")
            assert_discovery(discover(h, A, name), shared, True)
        no_research(h)
        shutdown(h)
        traffic(h, lane, family=h.family)
        world.rename(stopped/lane)
        require(inventory(stopped/lane) == installation, "Reusing the skill changed its body")
    return {"private": parent, "shared": plank, "actors": h.entities}
