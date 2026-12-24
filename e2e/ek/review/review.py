"""Isolated W01 selection and verification. Only draw reads fresh random bytes."""
import argparse
import hashlib
import hmac
import itertools
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time

from oracle import (CASES, SOURCES, DESTINATIONS, Capture, Violation,
                    canonical, need, read, sha)

REPO = Path(__file__).resolve().parents[3]
PREDECESSOR = "c56ee7091bed554b3f986b270acafa74758025c7"
TREE = "a17b1e439d4706a7e26a26c8a9b0ee14dd8c3f88"
# Add IDs of any exposed earlier asks here before freezing another candidate.
# Runs 49274878266 and 49315594390 exposed both asks of their drawn cases.
EXCLUDED = frozenset({
    # Run 51457251094
    "5e03f756397c01e5d931ddc047fc1bd65f9094e69b0af27612fe59475c15aa2e",
    "4ff349db993e085c694263d9fc1fc120cf7dae7c1f02109c70a70d5c4fdfc211",
    # Run 51411636158
    "3de367ae88aac91d4f9ddd660ddf810fb03f49dd31a4da49959fc97a3bde304d",
    "8366792693c8869fafb0984a0f8a9a554d0daf75ec82db0122b6d38bc45b011e",
    # Run 51348454034
    "0ea5c667b6fd5769799d413a8376d86dc276e5d514f054387be2fbaa3858ca1f",
    "b542692a96d263eec3232f3933949cc3cf63fb209e9ce8544b5fd21854dd7ce6",
    # Run 51280045396
    "0d615319a9b4176425bcfc710df842ffef6d1202e1d4ce9454ac43fb1b8aab26",
    "df7a68d131c7ee4e546ca82851feb4cb3a04e9b1c64bc884ebc3235287576cfa",
    # Run 51254330638
    "f2ae32e01ca62f9a36d176a7df5960f33288db65ff26e4c40949ea17860fef37",
    "ccfccb5257d5d7ac4876f1156e1866fbaaa8bc28537ffeb871a0cc0c24394266",
    # Run 51230021310
    "59e1e972f01124929b6ed4130690550080717d9951fd845f1e24a1257f19ed4f",
    "32cb177c80331f258b5732e9d3933889bc56411cb154bc15eec0ca8eaac87668",
    # Run 51128157012
    "8fbcf5a1d0b21de9b219c97ee7da7e445578cffceb0502ac1ee5af6a06ed7ac4",
    "c3539da1107bb03398357ba0c6bd864597c7c4c74c0529a143923ba31d1e4022",
    # Run 51091937487
    "2aa8808b224b766ccdda6e14d03b8ceda08973d286a0452432d38afa979545aa",
    "d9113566c92730d61aa155e16f742f87d42b878c10ada83f905f3c26ee7c7cd9",
    # Run 51059052990
    "1560473256aa7b8b172788636c1ee128807d01cdb252b199fe7536a453e31d43",
    "b84ca5167c135b42822b77cdff1bf3ea12cefe1883c112e9078a391958c38ed2",
    # Run 51024603353
    "e8b6785d959a27086d787d2a89f2f7ec99d025967a4d852831ba064e84faed90",
    "99eda9c77f3598343c6a4e7b300df3a1869d33d120daa7c10945ce72c84c731b",
    # Run 50931186584
    "a85efcdc14ce0d057a1a051035798fac882b9e4992f2233970837a0deb85549e",
    "fbe7ace78040e53657ee9467795f23326d7bbc6482edcba36acbcfbff65595bf",
    # Run 50883348419
    "4fa7dd70aae7ce0949d21b28d147484d68a8b5c84fa47f5ebf4415f6942b0d34",
    "99ab4bfb29e88c34f667ee4b064e8c44ef07cdbaba776f69a4d86132b019d10e",
    # Run 50852264927
    "ea58849f8a7d143b8cc3f8e878b5868c99fbea48bd4ad9234865c12b5915b66b",
    "6a66b7f5130a1e51a41d01638a219d525a08caa4091fbc69df3f0d738b67af66",
    # Run 50825619798
    "d539d90232d64e6f11a593a7c1ff96edff4f928653a2420889e19bb6ec14470b",
    "cf30765cc25efa953c3387b8923528536cb43159a4c8dad4e00fae29422af71d",
    # Run 50806151786
    "0fa1cc479da3cbf8d5100598ae1ddb6cfe07729b4d90f0586b132580f424cfc1",
    "7183434fe1b20beba682e2ae9e00fbeec932ce6d7d0f966c71548e93a2e9fcd3",
    # Run 50784989438
    "5f27cfebc2b4951c8426e5a0f1b0616c305f09ba692974b4aa97e94bc0c958bb",
    "5ed7caea2a6058c0c2cd2fbdfee0741dea7072a2bfc63580ebc076472e403183",
    # Run 50760125932
    "eccec451abcfefda3559b9263b30cb571f0e2a4aa9f259769e34810e93c3f50e",
    "b810d921c31a74c9493d73985a16cb624ac3b10854feb9c177b843f95d994435",
    # Run 50739145458
    "4c364afd451218d8d27159552fb23a429873e89f4c97bdd26ae8deb6a5be7b0a",
    "7db28db5df5fc546c73488356e80befdda4e34256e94c52e2da904d49654a678",
    # Run 50723620007
    "9838ee6479f73c8f019d063d1b6905f5a05bc8943ac4886765f91a8c8fd85f3e",
    "a3dfe4e43ad1d0d098002ba6cea2603e18b26eaf91edfafbf41f45ea11dac887",
    # Run 50707040980
    "e12b02395b6851b911ef732ad3dc7b2e621bbd55fae83eca39d97f70b9ced5b7",
    "5a65be36217e11ff6d757c1dd9381b6a8306c9412046767b8b1766166cc12da4",
    # Run 50688968100
    "580d1eb2f943251b3c4779679003bd4e79b25123a40d4b763293d7433c8d2dfe",
    "3742b6f847dcbfc17aa9c6a68f42c5870580a37c7c4ab0a25c3e850c3f19753e",
    # Run 50674791009
    "fc5ae4031633c6e6789373771e2efde6b4432e2cc5e7841eba41d1cbd1f73b37",
    "6066a42adfadace78ea660ffa4f55898fac9c32a082ddc8580ee7b60d6131dfa",
    # Run 50658824252
    "c7467b85d924d3968e076a722598b7165c9e316d11535419e1c7855379e61704",
    "5e3c3ae35ecbaa0304321224814759de41a160381c6cc48ff1eac6b78469fabe",
    # Run 50646333603 passed gameplay before the cumulative owner decision.
    "4137c3685daf090b9a6b760be422568ec298c4e5b3bb9cc9fb0436fb1b1149c9",
    "5aba5457c0c89dcab01e7df31e97153ae1d7e53046a980af6869ba3f051e2f7b",
    # EK02 run 50000321669 completed both W01 requests before W02 failed.
    "97f5e06396c03cc22d4c46334619c2c05bfae6eb0ea855594be6f13d5c9ec6a5",
    "3254233bc950be2ea78cd7521afcab735287a2df55fb5e75bb51974203cd8ce6",
    "cebd35627db973255989225e80c0fcd765df6323b284d045397c2f40280d5b1f",
    "964efbd2ebf0fab03c6168edbd5cb816c95f9964c0fb06f53e99720c3cccbe19",
    "1b3537a2164100febec812d937594ec2f25b150f204d63cfa058b2c13b04390d",
    "4392323ee6321dfa91addc1caf9293d899388580c63668dd087aaa3910575733",
    "86ef089710346a10f713f305352f069bf3163f4fde29f0ea74f0ed49dfae2b7b",
    "b2a1f7350f7b77df5d1bf0517a9d0fde6c008ce79f33499e7898811e176dfaad",
})
LABELS = ("foreign", "learn", "incompatible", "replay", "shortage")


def retain(path, value):
    with path.open("xb") as file:
        file.write(canonical(value) + b"\n")
        file.flush()
        os.fsync(file.fileno())


def digest(path):
    need(path.is_file() and not path.is_symlink(), "nonregular frozen file")
    result = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            result.update(chunk)
    return result.hexdigest()


def immutable_prefix(root, lengths=None):
    """Commit the acquisition portion of the append-only streams, not just summaries."""
    evidence = ["supervisor.jsonl", "server/custody.jsonl", "server/observations.jsonl",
                "clients/PlayerA/events.jsonl", "clients/PlayerB/events.jsonl", CASES + "/calls.jsonl"]
    result = {}
    for name in evidence:
        path = root / name
        end = path.stat().st_size if lengths is None else lengths[name]["bytes"]
        value = hashlib.sha256()
        with path.open("rb") as stream:
            while stream.tell() < end:
                block = stream.read(min(1 << 20, end - stream.tell()))
                need(block, "truncated acquisition evidence")
                value.update(block)
        result[name] = {"bytes": end, "sha256": value.hexdigest()}
    return result


def audit_files(root, frozen):
    """Check the downloaded archive independently of runner-local SDK and git paths."""
    sw = frozen["software"]
    master = root.parents[1] / "freeze.json"
    need(digest(master) == sw["lock"], "changed source manifest")
    lock = read(master)
    for name in ("review.py", "oracle.py", "PLAN.md", "test_review.py", "address.py", "movement.py",
                 "test_movement.py", "progress.py", "test_progress.py", "carry.py", "test_carry.py"):
        path = "e2e/ek/review/" + name
        need(digest(REPO / path) == lock["harness"][path], "wrong reviewer checkout for archive")
    for name, value in sw["files"].items():
        path = root / name
        need(path.resolve().is_relative_to(root) and digest(path) == value, "changed acquisition file")
    for part in ("server", "clients/PlayerA", "clients/PlayerB"):
        directory = root / part / "game"
        recorded = sw["configuration"][part]
        need(digest(directory / "config/ai-villages.json") == recorded["config"]
             and {p.name: digest(p) for p in (directory / "mods").glob("*.jar")} == recorded["mods"],
             "changed archived installation")
    return lock


def ask_id(ask):
    return sha(canonical([ask["source"], sorted([ask["left"], ask["right"]])]))


def population(sources, destinations, intermediate, outcomes, excluded):
    def pair(source, first, second, names):
        return {"source": source, "left": [names[0], first], "right": [names[1], second]}
    result = []
    for final in outcomes:
        for names in itertools.permutations([intermediate, final]):
            for start, end in itertools.permutations(sources):
                for a, b, c, d in itertools.permutations(destinations, 4):
                    ask = pair(start, a, b, names)
                    reuse = pair(end, c, d, names[::-1])
                    if not {ask_id(ask), ask_id(reuse)} & excluded:
                        result.append({**ask, "reuse": reuse})
    need(len({ask_id(r) for r in result}) >= 2, "no eligible reserve")
    return result


def pool():
    return population(SOURCES, DESTINATIONS, "oak_planks", ("stick", "crafting_table"), EXCLUDED)


def pick(candidates, secret, context):
    """Uniform rejection sampling on a domain-separated HMAC stream."""
    size = len(candidates)
    need(size and len(secret) == 32, "empty draw or invalid opening")
    stop = (1 << 256) - ((1 << 256) % size)
    for n in range(128):
        block = hmac.digest(secret, context + n.to_bytes(4, "big"), "sha256")
        value = int.from_bytes(block, "big")
        if value < stop:
            return candidates[value % size]
    raise Violation("entropy rejection limit")


def choose(candidates, frozen_digest, selected_secret, reserve_secret=None):
    ctx = bytes.fromhex(frozen_digest)
    chosen = pick(candidates, selected_secret, b"W01/selection/" + ctx)
    if reserve_secret is None:
        return chosen, None
    remaining = [r for r in candidates if {ask_id(r), ask_id(r["reuse"])}.isdisjoint(
                 (ask_id(chosen), ask_id(chosen["reuse"])))]
    reserve = pick(remaining, reserve_secret, b"W01/reserve/" + ctx)
    return chosen, reserve


def git(*args):
    return subprocess.check_output(["git", "--no-optional-locks", *args], cwd=REPO, text=True).strip()


def reviewer_commit(source):
    """Require an earlier review-only commit before preparing the game or selecting cases."""
    review = git("log", "-1", "--format=%H", source, "--", "e2e/ek/review")
    need(review and review != source and all(p.startswith("e2e/ek/review/") for p in
         git("diff", "--name-only", review+"^", review).splitlines()), "missing separate reviewer commit")
    git("merge-base", "--is-ancestor", PREDECESSOR, review)
    git("merge-base", "--is-ancestor", review, source)
    return review


def software(root):
    master = root.parents[1] / "freeze.json"
    lock = read(master)
    meta = read(root / "metadata.json")
    source = git("rev-parse", "HEAD")
    need(lock["source"] == meta["sourceCommit"] == source == os.getenv("GITHUB_SHA", source)
         and lock["tree"] == meta["sourceTree"] == git("rev-parse", "HEAD^{tree}")
         and lock["predecessor"] == PREDECESSOR and lock["predecessorTree"] == TREE
         and git("rev-parse", PREDECESSOR + "^{tree}") == TREE and not meta["dirty"]
         and not git("status", "--porcelain", "--untracked-files=no"), "unfrozen source or wrong base")
    review = reviewer_commit(source)
    need(meta["topology"] == "compose" and meta["minecraft"] == "26.3" and meta["loader"] == "0.19.5"
         and meta["releaseSha256"] == lock["runs"]["candidate"]["sha256"] and len(lock["images"]) >= 3,
         "unsupported installation")
    for filename, expected in lock["harness"].items():
        path = REPO / filename
        need(path.resolve().is_relative_to(REPO) and digest(path) == expected, "frozen file changed")
    for name, binary in meta["binaries"].items():
        path = Path(binary["path"])
        need(path.resolve().is_relative_to(REPO) and digest(path) == binary["sha256"],
             "changed game or instrumentation")
    need({"production", "clientDriver", "observer", "officialClient", "officialServer"}
         <= meta["binaries"].keys(), "missing runtime identity")
    configuration = {}
    for part in ("server", "clients/PlayerA", "clients/PlayerB"):
        directory = root / part / "game"
        config = directory / "config/ai-villages.json"
        mods = {p.name: digest(p) for p in (directory / "mods").glob("*.jar")}
        need(mods["ai-villages-0.1.0.jar"] == meta["releaseSha256"] and read(config) == {"providers": []},
             "changed runtime installation")
        process = read(root / part / "process.json")
        configuration[part] = {"config": digest(config), "mods": mods, "argv": sha(canonical(process["command"]))}
    props = sorted(line for line in (root / "server/game/server.properties").read_text().splitlines()
                   if line and not line.startswith("#"))
    need({"gamemode=survival", "level-seed=6031700"} <= set(props) and not read(root / "server/game/ops.json"),
         "privileged or unpinned game")
    configuration["properties"] = sha(canonical(props))
    files = {p: digest(root / p) for p in ("fixture.json", "metadata.json", "review-input.json",
             "ek-observe-recipes.json", CASES + "/initial.json", CASES + "/before.json")}
    before = root / "stopped/eligible"
    files.update({str(p.relative_to(root)): digest(p) for p in before.rglob("*") if p.is_file()})
    return lock, {"source": source, "tree": lock["tree"], "review": review, "release": meta["releaseSha256"],
                  "plan": digest(REPO / "e2e/ek/review/PLAN.md"), "lock": digest(master),
                  "configuration": configuration, "files": files, "asset": read(root / "review-input.json")["asset"]}


def vault(root):
    base = Path(os.getenv("RUNNER_TEMP") or tempfile.gettempdir()).resolve()
    need(not base.is_relative_to(REPO) and not base.is_relative_to(root), "unsafe private opening directory")
    return base / ("w01-review-" + sha(str(root).encode()))


def seal(assignment, secret, freeze):
    return sha(canonical([freeze, assignment, secret.hex()]))


def draw(root):
    public = root / "review"
    public.mkdir()
    secret = vault(root)
    secret.mkdir(mode=0o700)
    lock, sw = software(root)
    captured = Capture(root)
    eligibility = captured.prerequisites(lock)
    candidates = pool()
    freeze = {"software": sw, "eligibility": eligibility, "prefix": immutable_prefix(root), "at": time.time_ns(),
              "population": sha(canonical(candidates)), "size": len(candidates), "excluded": sorted(EXCLUDED)}
    retain(public / "freeze.json", freeze)
    frozen = digest(public / "freeze.json")
    # No entropy is acquired until the two locks and stopped leaf evidence exist.
    opening, reserved = secrets.token_bytes(32), secrets.token_bytes(32)
    chosen, reserve = choose(candidates, frozen, opening, reserved)
    commitment = {"freeze": frozen, "at": time.time_ns(), "selected": seal(chosen, opening, frozen),
                  "reserve": seal(reserve, reserved, frozen), "reserveDisposition": "sealed unused"}
    retain(secret / "openings.json", {"selection": opening.hex(), "reserve": reserved.hex(),
                                      "commitment": commitment})
    retain(public / "commitment.json", commitment)
    sys.stdout.buffer.write(canonical(chosen) + b"\n")


def open_selection(root, report, audit=False):
    public = root / "review"
    commitment = read(public / "commitment.json")
    frozen = read(public / "freeze.json")
    candidates = pool()
    need(digest(public / "freeze.json") == commitment["freeze"] and commitment["at"] >= frozen["at"]
         and sha(canonical(candidates)) == frozen["population"], "invalid frozen population")
    if audit:
        opening = bytes.fromhex(read(public / "result.json")["opening"])
        chosen, _ = choose(candidates, commitment["freeze"], opening)
    else:
        private = read(vault(root) / "openings.json")
        need(private["commitment"] == commitment, "commitment changed")
        opening, reserved = [bytes.fromhex(private[k]) for k in ("selection", "reserve")]
        chosen, reserve = choose(candidates, commitment["freeze"], opening, reserved)
        need(seal(reserve, reserved, commitment["freeze"]) == commitment["reserve"], "reserve changed")
    need(seal(chosen, opening, commitment["freeze"]) == commitment["selected"], "selection changed")
    report.update({"selected": chosen, "opening": opening.hex(), "at": commitment["at"],
                   "caseIds": [ask_id(chosen), ask_id(chosen["reuse"])], "reserve": commitment["reserve"],
                   "reserveDisposition": "sealed unused"})
    return frozen, chosen


def runner_passed(results):
    """The runner lists every family and marks those outside the selected profile as unexecuted."""
    ran = [x for x in results if (x["status"], x.get("reason")) != ("NOT_EXECUTED", "Outside selected profile")]
    return [(x["id"], x["status"]) for x in ran] == [("W01-BLIND", "PASS")]


def verify(root, audit=False):
    public = root / "review"
    evidence, report = {}, {}
    ok = False
    try:
        frozen, chosen = open_selection(root, report, audit)
        if audit:
            lock = audit_files(root, frozen)
        else:
            lock, sw = software(root)
            need(sw == frozen["software"], "installation or acquired world changed since selection")
        need(immutable_prefix(root, frozen["prefix"]) == frozen["prefix"], "acquisition trace changed")
        capture = Capture(root)
        need(frozen["at"] <= report["at"] < capture.spans[1][0] * 1_000_000, "late selection")
        capture.check(lock, frozen, chosen, evidence)
        need(all(k in evidence for k in LABELS), "incomplete witnesses")
        need(runner_passed(read(root / "results.json")["results"]), "runner reported a failed case")
        ok = True
    except Exception as exc:
        report["error"] = str(exc) if isinstance(exc, Violation) else type(exc).__name__
        trace = exc.__traceback__
        while trace.tb_next:
            trace = trace.tb_next
        report["location"] = [Path(trace.tb_frame.f_code.co_filename).name, trace.tb_lineno]
    labels = {}
    for name, record in zip(LABELS, ("negative", "learn", "incompatible", "replay", "shortage"), strict=True):
        if name in evidence:
            labels[name] = "demonstrated positive" if name in ("learn", "replay") else "expected refusal"
        elif "selected" not in report:
            labels[name] = "unexecuted case"
        elif (root / CASES / (record + ".json")).exists():
            labels[name] = "inconclusive attempt"
        else:
            labels[name] = "unexecuted case"
    if not ok and "selected" in report:
        active = next((name for name in LABELS if name not in evidence), None)
        if active and (root / CASES / "failure.json").exists():
            labels[active] = "observed failure"
    report.update({"pass": ok, "evidence": evidence, "dispositions": labels, "completed": time.time_ns()})
    if not audit:
        public.mkdir(exist_ok=True)
        retain(public / "result.json", report)
    print("W01 independent review", "passed" if ok else "incomplete", report.get("error", ""),
          report.get("location", ""))
    return 0 if ok else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["draw", "verify", "audit", "preflight"])
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    folder = args.root.resolve(strict=True)
    if args.operation == "preflight":
        need(folder == REPO, "review preflight requires the checkout root")
        print(reviewer_commit(git("rev-parse", "HEAD")))
    elif args.operation == "draw":
        draw(folder)
    else:
        sys.exit(verify(folder, audit=args.operation == "audit"))
