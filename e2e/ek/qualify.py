#!/usr/bin/env python3
"""Run the EK predecessor and the standard verification output in the same Compose installation."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ek_evidence import canonical, check, sha
from ek.owners import audit
from ek import lineage
from fetch import pull
from runtime import ROOT, digest, java
from suite import atomic

BASE = "033f8bc101c6d4d3e2ca9770a1ae60b26028e552"
ARCHIVE = "441bed7314aed2623d0bf72970ab50c88bbd775a3bc54519cab30c4abed0f61a"
EK00_ARCHIVE = "120d5d3bd55d72435af99c436f0cc307192f33c34e88017e54b42a440f935730"
J06 = "86c4ad76e19b808b71dc0972946d8e166c461ee41e479df0fab72d57f364aea3"
CATALOG = "ec46810c3efa9e38a40379cd82ba443d2217447868e647bfade295d8885c101b"
MOD = ROOT / "fabric/build/libs/ai-villages-0.1.0.jar"
OUT = ROOT / "build/e2e/ek"


def command(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


CRAFT_CATALOG = "68716798be3798042f4c20f00c45452d79c8d12bc85b3b90b47621d3184e2a7c"
CRAFT_ADDITIONS = {"cognitivecraft:"+name for name in (
        "observe_recipe", "withdraw_ingredients", "move_to_worksite", "craft_batch", "transfer_output")}


HARVEST_CATALOG = "9d1ddb3876c662f25607d898a50ebf5277bd669d28756f28a69b049842c29d4c"
HARVEST_ADDITIONS = {"cognitivecraft:"+name for name in (
        "approach_log", "harvest_next_log", "observe_log_inventory", "pickup_tracked_logs", "transfer_logs")}


def identify(jar, folder, craft=False, harvest=False):
    classes = folder/"p0-classes"
    classes.mkdir(parents=True)
    cp = os.pathsep.join([str(jar), str(ROOT/"build/server-sdk/libs/*")])
    command(java("javac"), "--release", "25", "-cp", cp, "-d", classes, "e2e/ek/Inventory.java")
    rows = json.loads(command(java("java"), "-cp", str(classes)+os.pathsep+cp,
                              "dev.aivillages.core.kernel.Inventory"))
    atomic(folder/"p0-signatures.json", rows)
    prior = [r for r in rows if r["id"] not in HARVEST_ADDITIONS]
    if craft or harvest:
        check(len(prior) == 64 and sha(canonical(prior)) == CRAFT_CATALOG, "EK06 signatures changed")
    inherited = [r for r in prior if r["id"] not in CRAFT_ADDITIONS]
    check(sha(canonical(inherited)) == CATALOG and len(inherited) == 59, "Inherited signatures changed")
    expected = HARVEST_CATALOG if harvest else CRAFT_CATALOG if craft else CATALOG
    check(sha(canonical(rows)) == expected, "Installed gateway or native signatures changed")
    return {"catalog":expected, "bytes":jar.stat().st_size, "sha256":digest(jar),
            "gateway":sum(row["origin"] == "gateway" for row in rows),
            "nativeLogistics":sum(row["origin"] == "native-logistics" for row in rows)}


def inputs(archive, candidate, public=False):
    base = "ek00" if public else "j06"
    check(digest(archive) == (EK00_ARCHIVE if public else ARCHIVE), "Predecessor archive digest mismatch")
    with ZipFile(archive) as source:
        data = source.read("libs/" + MOD.name if public else str(MOD.relative_to(ROOT)))
    # The EK00 release and J06 were independently measured to be byte-identical.
    check(sha(data) == J06, "Wrong predecessor binary")
    original = OUT/base/MOD.name
    original.parent.mkdir(parents=True)
    original.write_bytes(data)
    release, = candidate.rglob(MOD.name)
    report, = candidate.rglob("release-audit.json")
    expected = json.loads(report.read_bytes())
    check(digest(release) == expected["sha256"] and release.stat().st_size == expected["bytes"],
          "Candidate and standard verification audit disagree")
    return {base:original, "candidate":release}


def address_predecessor(archive):
    check(digest(archive) == "7cb6d52f734724ad19f99713f24d52b3dd188a33467743b934dfdba5937d0813",
          "Unrecognized EK01 gameplay evidence")
    with ZipFile(archive) as source:
        data = source.read("e2e/ek/candidate/blind/server/game/mods/" + MOD.name)
    check(sha(data) == "5774666d967dedc0371aff52970bbc5e7c3133de679890c986c1f920427bc8ad",
          "Wrong installed EK01 binary")
    original = OUT/"ek01"/MOD.name
    original.parent.mkdir()
    original.write_bytes(data)
    return original


def movement_predecessor(archive):
    check(digest(archive) == "5bca3c22f73f3123fe657e503d29d213844ec6ea19b3e2e9836dd62bbfccd8b9",
          "Unrecognized EK02 gameplay evidence")
    with ZipFile(archive) as source:
        data = source.read("e2e/ek/candidate/address/server/game/mods/" + MOD.name)
    check(sha(data) == "5d3959a550a4f8dbbeb139d3b6b23b9b8cd7b44b2146aa00266d1a21b703f375",
          "Wrong installed EK02 binary")
    original = OUT/"ek02"/MOD.name
    original.parent.mkdir()
    original.write_bytes(data)
    return original


def progress_predecessor(archive):
    check(digest(archive) == "ef180d39e328c117befbd19e916d6e370535a3504efe1898a3c882b76b5f1ba4",
          "Unrecognized EK03 gameplay evidence")
    with ZipFile(archive) as source:
        data = source.read("e2e/ek/candidate/movement/server/game/mods/" + MOD.name)
    check(sha(data) == "d89241b05f15336934ab22b3d477f1379f4f40886e99f261fa40f4a810e9933b",
          "Wrong installed EK03 binary")
    original = OUT/"ek03"/MOD.name
    original.parent.mkdir()
    original.write_bytes(data)
    return original


def carry_predecessor(archive):
    check(digest(archive) == "ae10a62fc02c32b5d45e8ef64b1f8a0c9e00aa85ac0169f4c5a6799861d25500",
          "Unrecognized EK04 release evidence")
    with ZipFile(archive) as source:
        data = source.read("libs/"+MOD.name)
        evidence = json.loads(source.read("release-audit.json"))
    check(sha(data) == evidence["sha256"] == "26de56567d03512148e9cb27b5b4b7cfdc9cdb27d31945ab56aee7f066cbfeca"
          and len(data) == evidence["bytes"], "Wrong installed EK04 binary")
    original = OUT/"ek04"/MOD.name
    original.parent.mkdir()
    original.write_bytes(data)
    return original


def craft_predecessor(archive):
    check(digest(archive) == "1413ffd1a3b2ea30816010be5c3f80f104e39548bed36b05e79556c12dbc4d3a",
          "Unrecognized EK05 release evidence")
    with ZipFile(archive) as source:
        data = source.read("libs/"+MOD.name)
        evidence = json.loads(source.read("release-audit.json"))
    check(sha(data) == evidence["sha256"] == "83cdea6c6083a4f366057dae10451e58d7a3b77eceb0335fba8a5cde6d75238d"
          and len(data) == evidence["bytes"], "Wrong installed EK05 binary")
    original = OUT/"ek05"/MOD.name
    original.parent.mkdir()
    original.write_bytes(data)
    return original


def harvest_predecessor(archive):
    check(digest(archive) == "5257de4f7a3c521eb399bf19c014bd05915b41766c00c6170560afb5ca96bbad",
          "Unrecognized EK06 release evidence")
    with ZipFile(archive) as source:
        data = source.read("libs/"+MOD.name)
        evidence = json.loads(source.read("release-audit.json"))
    check(sha(data) == evidence["sha256"] == "8839abd12ec5067f5499b458357150418996b4a70ecafba85c0db197bbeddf78"
          and len(data) == evidence["bytes"], "Wrong installed EK06 binary")
    original = OUT/"ek06"/MOD.name
    original.parent.mkdir()
    original.write_bytes(data)
    return original


def profiles(public, lane, address=False, movement=False, progress=False, carry=False, craft=False, harvest=False):
    if harvest:
        check(public and address and movement and progress and carry and craft, "Missing inherited profiles")
        if lane == "ek06":
            return [("ek07-base", "base")]
        return profiles(True, lane, True, True, True, True, True) + ([("ek07-harvest", "harvest")] if lane == "candidate" else [])
    if craft:
        check(public and address and movement and progress and carry, "Missing inherited profiles")
        if lane == "ek05":
            return [("ek06-base", "base")]
        return profiles(True, lane, True, True, True, True) + ([("ek06-craft", "craft")] if lane == "candidate" else [])
    if carry:
        check(public and address and movement and progress, "Missing inherited profiles")
        if lane == "ek04":
            return [("ek05-public", "carry")]
        return profiles(True, lane, True, True, True) + ([
            ("ek05-public", "carry"), ("ek05-trials", "carry-trials")] if lane == "candidate" else [])
    if progress:
        check(public and address and movement, "Missing inherited profiles")
        if lane == "ek03":
            return [("ek04-base", "progress"), ("ek04-wheat", "wheat")]
        return profiles(True, lane, True, True) + ([
            ("ek04-progress", "progress"), ("ek04-wheat", "wheat"),
            ("ek04-boundary", "boundary")] if lane == "candidate" else [])
    if movement:
        check(public and address, "Missing inherited profiles")
        if lane == "ek02":
            return [("ek03-public", "movement")]
        return profiles(True, lane, True) + ([("ek03-public", "movement"), ("ek03-trials", "trials")]
                                             if lane == "candidate" else [])
    if address:
        if lane == "ek01":
            return [("ek02-public-base", "public")]
        return profiles(True, lane) + ([("ek02-address", "address")] if lane == "candidate" else [])
    if not public:
        return [("ek00-live", "gameplay")]
    if lane == "ek00":
        return [("ek01-public-base", "public")]
    check(lane == "candidate", "Unexpected procedure test lane")
    return [("ek00-live", "gameplay"), ("ek01-public", "public"), ("ek01-blind", "blind")]


def freeze_runtime():
    # Build once. Preserve shared model bytes across clean, separate worlds.
    project = uuid.uuid4().hex
    env = {**os.environ, "E2E_UID":str(os.getuid()), "E2E_GID":str(os.getgid()),
           "E2E_RUN_DIR":str(OUT), "EK_PROJECT_ID":project}
    compose = ["docker","compose","-p","ek-"+project,"-f","e2e/compose.yml","--profile","ai"]
    config = json.loads(subprocess.check_output([*compose,"config","--format","json"],cwd=ROOT,env=env))
    generation = config["services"]["ollama"]["image"]
    runtime = config["services"]["minecraft"]["image"]
    base = json.loads((ROOT/"e2e/joint_cd/stage-plan.json").read_bytes())["frozen_native_image"]
    for image in (base, generation):
        print("Fetching", image, flush=True)
        pull(image)
    subprocess.run([*compose,"build","--build-arg","E2E_JDK_IMAGE="+base,"minecraft"],
                   cwd=ROOT,check=True,env=env)
    images = {i:command("docker","image","inspect","--format","{{.Id}}",i)
              for i in (base,runtime,generation)}
    env["EK_RUNTIME_ID"] = images[runtime]
    return env, images


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--ek01", action="store_true", help="Run the public pair, W00 and independent W01 review.")
    parser.add_argument("--ek02", type=Path, help="Accepted EK01 archive for the cumulative W02 run.")
    parser.add_argument("--ek03", type=Path, help="Accepted EK02 archive for the cumulative W03 run.")
    parser.add_argument("--ek04", type=Path, help="Accepted EK03 installation.")
    parser.add_argument("--ek05", type=Path, help="Accepted EK04 release for existing stock.")
    parser.add_argument("--ek07", type=Path, help="Accepted EK06 release for harvesting.")
    parser.add_argument("--ek06", type=Path, help="Accepted EK05 release for ordinary craft.")
    parser.add_argument("--axe", type=Path, help="Unchanged saved offline I00 acquisition.")
    parser.add_argument("--wheat", type=Path, help="W1-001 historical three-plant controls.")
    args = parser.parse_args()
    check(not args.ek07 or args.ek06, "EK07 requires all EK06 controls")
    check(not args.ek06 or args.ek05, "EK06 requires all EK05 controls")
    check(not args.ek05 or args.ek04, "EK05 requires all EK04 controls")
    check(not args.ek04 or args.ek03 and args.axe and args.wheat, "EK04 requires both saved worlds and EK03")
    check(not args.ek03 or args.ek02, "EK03 requires the EK01 and EK02 archives")
    if args.ek02:
        args.ek01 = True
    head = command("git","rev-parse","HEAD")
    check(head == os.environ.get("GITHUB_SHA",head) and not command("git","status","--porcelain"),
          "Qualification requires a clean pinned source")
    base = (lineage.EK06 if args.ek07 else lineage.EK05 if args.ek06 else lineage.EK04 if args.ek05 else lineage.EK03 if args.ek04 else lineage.EK02 if args.ek03
            else lineage.PREVIOUS if args.ek02 else lineage.EK00 if args.ek01 else BASE)
    command("git","merge-base","--is-ancestor",base,head)
    changed = command("git","diff","--name-only",BASE,head).splitlines()
    if args.ek01:
        lineage.event()
    else:
        check(all(p.startswith("e2e/") or p == ".github/workflows/ci.yml" for p in changed),
              "EK00 allows only shared harness and verification changes")
    OUT.mkdir(parents=True)
    jars = inputs(args.archive, args.candidate, args.ek01)
    if not args.ek01:
        atomic(OUT/"source-audit.json",audit())
    lock = {"source":head,"tree":command("git","rev-parse","HEAD^{tree}"),"predecessor":base,
            "predecessorTree":command("git","rev-parse",base+"^{tree}"),"archiveSha256":digest(args.archive),
            "scope":"public comparison, W00 and blind W01" if args.ek01 else "W00",
            "harness":{p:digest(ROOT/p) for p in changed}, "runs":{}}
    if args.ek02:
        jars = {"ek01": address_predecessor(args.ek02), **jars}
        lock.update(scope="public comparisons, W00, W01 and W02", ek01Archive=digest(args.ek02))
    if args.ek03:
        jars = {"ek02": movement_predecessor(args.ek03), **jars}
        lock.update(scope="public comparisons and cumulative W00 through W03", ek02Archive=digest(args.ek03))
    if args.ek04:
        jars = {"ek03": progress_predecessor(args.ek04), **jars}
        lock.update(scope="public comparisons and cumulative W00 through W04", ek03Archive=digest(args.ek04),
                    axeArchive=digest(args.axe), wheatArchive=digest(args.wheat))
    if args.ek05:
        jars = {"ek04": carry_predecessor(args.ek05), **jars}
        lock.update(scope="public comparisons and cumulative W00 through W05", ek04Archive=digest(args.ek05))
    if args.ek06:
        jars = {"ek05":craft_predecessor(args.ek06), **jars}
        lock.update(scope="public comparisons and cumulative W00 through W06", ek05Archive=digest(args.ek06))
    if args.ek07:
        jars = {"ek06":harvest_predecessor(args.ek07), **jars}
        lock.update(scope="public comparisons and cumulative W00 through W07", ek06Archive=digest(args.ek07))
        atomic(OUT/"source-audit.json",audit())
    atomic(OUT/"freeze.json",lock)
    tests = sorted(p.stem for p in (ROOT/"e2e").glob("test_*.py"))
    subprocess.run([sys.executable,"-m","unittest",*tests],cwd=ROOT/"e2e",check=True)
    if args.ek01:
        subprocess.run([sys.executable,"-m","unittest","discover","-s","e2e/ek/review"],cwd=ROOT,check=True)
    subprocess.run([sys.executable,"e2e/runtime.py","prepare"],cwd=ROOT,check=True)
    env, lock["images"] = freeze_runtime()
    MOD.parent.mkdir(parents=True,exist_ok=True)
    for lane, jar in jars.items():
        print("Qualifying", lane, digest(jar), flush=True)
        folder = OUT/lane
        lock["runs"][lane] = identify(jar, folder, bool(args.ek06) and lane in ("candidate","ek06"),
                                         bool(args.ek07) and lane == "candidate")
        atomic(OUT/"freeze.json",lock)
        shutil.copyfile(jar,MOD)
        if "instruments" not in lock:
            compile_args = ["--movement"] if args.ek03 else []
            subprocess.run([sys.executable,"e2e/runtime.py","compile",*compile_args],cwd=ROOT,check=True)
            lock["instruments"] = {name:digest(ROOT/"build/e2e-driver"/name) for name in ("client.jar","observer.jar")}
            atomic(OUT/"freeze.json",lock)
        for profile, directory in profiles(args.ek01, lane, bool(args.ek02), bool(args.ek03),
                                           bool(args.ek04), bool(args.ek05), bool(args.ek06), bool(args.ek07)):
            reviewer = [sys.executable, "e2e/ek/review/" + ("movement.py" if profile.startswith("ek03-") else "address.py")]
            if profile.startswith("ek04-"):
                reviewer = [sys.executable, "e2e/ek/review/progress.py"]
            if profile.startswith("ek05-"):
                reviewer = [sys.executable, "e2e/ek/review/carry.py"]
            if profile.startswith("ek06-"):
                reviewer = [sys.executable, "e2e/ek/review/craft.py"]
            if profile.startswith("ek07-"):
                reviewer = [sys.executable, "e2e/ek/review/harvest.py"]
            seed = {"progress":args.axe, "wheat":args.wheat, "boundary":args.wheat}.get(directory)
            fixture = ["--seed", str(seed)] if seed else []
            if profile in ("ek02-address", "ek03-trials", "ek04-boundary", "ek05-trials"):
                subprocess.run([*reviewer, "draw", str(folder)], cwd=ROOT, check=True)
            try:
                subprocess.run([sys.executable,"e2e/suite.py","--profile",profile,"--topology","compose",
                                "--root",str(folder/directory),*fixture],cwd=ROOT,check=True,env=env)
            finally:
                # The reviewer records all dispositions, including failures after a draw.
                if profile.startswith(("ek04-", "ek05-", "ek06-", "ek07-")):
                    subprocess.run([*reviewer, directory, str(folder)], cwd=ROOT, check=True)
                if profile == "ek03-public":
                    subprocess.run([*reviewer, "public", str(folder)], cwd=ROOT, check=True)
                if profile in ("ek02-address", "ek03-trials"):
                    subprocess.run([*reviewer, "verify", str(folder)], cwd=ROOT, check=True)
                if profile == "ek01-blind":
                    subprocess.run([sys.executable,"e2e/ek/review/review.py","verify",str(folder/directory)],
                                   cwd=ROOT,check=True)
            for ref, image in lock["images"].items():
                check(command("docker","image","inspect","--format","{{.Id}}",ref) == image,
                      "Image changed during qualification")
            check(digest(MOD) == lock["runs"][lane]["sha256"],"Release changed during play")
            check(all(digest(ROOT/p) == value for p,value in lock["harness"].items()),"Source changed")
            check(all(digest(ROOT/"build/e2e-driver"/p) == value for p,value in lock["instruments"].items()),
                  "Instrument changed")
    atomic(OUT/"evidence.json", {str(p.relative_to(OUT)):digest(p)
            for p in sorted(OUT.rglob("*")) if p.is_file()})


if __name__ == "__main__":
    main()
