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


def identify(jar, folder):
    classes = folder/"p0-classes"
    classes.mkdir(parents=True)
    cp = os.pathsep.join([str(jar), str(ROOT/"build/server-sdk/libs/*")])
    command(java("javac"), "--release", "25", "-cp", cp, "-d", classes, "e2e/ek/Inventory.java")
    rows = json.loads(command(java("java"), "-cp", str(classes)+os.pathsep+cp,
                              "dev.aivillages.core.kernel.Inventory"))
    atomic(folder/"p0-signatures.json", rows)
    check(sha(canonical(rows)) == CATALOG, "Installed gateway or native signatures changed")
    return {"catalog":CATALOG, "bytes":jar.stat().st_size, "sha256":digest(jar),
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


def profiles(public, lane):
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
    args = parser.parse_args()
    head = command("git","rev-parse","HEAD")
    check(head == os.environ.get("GITHUB_SHA",head) and not command("git","status","--porcelain"),
          "Qualification requires a clean pinned source")
    base = lineage.EK00 if args.ek01 else BASE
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
        lock["runs"][lane] = identify(jar,folder)
        atomic(OUT/"freeze.json",lock)
        shutil.copyfile(jar,MOD)
        if lane != "candidate":
            subprocess.run([sys.executable,"e2e/runtime.py","compile"],cwd=ROOT,check=True)
            lock["instruments"] = {name:digest(ROOT/"build/e2e-driver"/name) for name in ("client.jar","observer.jar")}
            atomic(OUT/"freeze.json",lock)
        for profile, directory in profiles(args.ek01, lane):
            try:
                subprocess.run([sys.executable,"e2e/suite.py","--profile",profile,"--topology","compose",
                                "--root",str(folder/directory)],cwd=ROOT,check=True,env=env)
            finally:
                # The reviewer records all dispositions, including failures after a draw.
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
