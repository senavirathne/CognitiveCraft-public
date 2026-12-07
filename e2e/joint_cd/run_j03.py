"""Collect stage-specific native cases and the affected owner schedules on one release."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from zipfile import ZipFile

from prerequisites import HERE, ROOT, digest, read, require, text, validate, validate_j02, validate_j03
import run_j02
from run_j01 import D_FIXTURE, JAR, RUNTIME, game_test as registration_game_test, write
from verify import path_hash

NATIVE = Path("build/joint-cd-assistance-native/joint-cd-assistance-fixtures.jar")
PACKAGE = ROOT / "build/e2e/joint-cd/j02-package.zip"
SEED = ROOT / "build/e2e/joint-cd/i00-method-seed.zip"
I00_SKILLS = "server/game/world/data/cognitivecraft/skills/v1/"
J02 = "build/e2e/joint-cd/J02/"


def verify_package(root, predecessor):
    require(path_hash(root / "j02-receipt.json") == predecessor["receipt_sha256"]
            and path_hash(root / "j02-baseline.jar") == predecessor["jar_sha256"], "J02 receipt or JAR bytes differ")
    r = read(root / "j02-receipt.json")
    require(all(r[k] == predecessor[k] for k in ("source_sha","tree_sha","jar_sha256","workflow_run","attempt","gate_status"))
            and r["docs_sha"] == predecessor["docs_input_sha"]
            and r["required_cases"] == read(HERE / "j02-plan.json")["case_status"], "J02 qualification differs")
    run_j02.verify_package(root / "j02-regression", validate_j02())
    return r


def package(root, pin, plan, i00):
    require(path_hash(PACKAGE) == pin["artifact_sha256"], "Wrong J02 archive")
    with ZipFile(PACKAGE) as archive:
        members = {"j02-receipt.json": J02+"qualified.json", "j02-baseline.jar": JAR.as_posix(), **{
            "j02-regression/"+name: J02+name for name in
            ("j01-receipt.json","j01-baseline.jar","j00-baseline.jar","d01-frozen-perf-baseline.json")}}
        for name, member in members.items():
            target = root / name
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(archive.read(member))
    verify_package(root,pin)
    require(path_hash(SEED) == plan["qualified_method_archive"]["sha256"], "Wrong I00 admitted method archive")
    with ZipFile(SEED) as archive:
        producer = json.loads(archive.read("metadata.json"))
        witness = json.loads(archive.read("walkthrough-seed.json"))
        require((producer["sourceCommit"],producer["sourceTree"],producer["releaseSha256"])
                == (i00["source_sha"],i00["tree_sha"],i00["jar_sha256"])
                and witness["artifacts"]["minecraft:stick"] == plan["production_method"],"I00 method origin differs")
        expected = {row["path"]:row["sha256"] for row in witness["worldHashes"]}
        retained = {}
        for member in archive.namelist():
            if not member.startswith(I00_SKILLS) or member.endswith("/"):
                continue
            relative = Path(member.removeprefix(I00_SKILLS))
            require(".." not in relative.parts and not relative.is_absolute(), "Foreign fixture file")
            data = archive.read(member)
            require(digest(data)==expected[member.removeprefix("server/game/world/")],"I00 saved method bytes differ")
            target = root / "seed-skills" / relative
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(data)
            retained[relative.as_posix()] = digest(data)
        require("manifest.json" in retained and "bodies/"+plan["production_method"]+".json" in retained, "Saved stick method missing")
        write(root/"seed-identity.json",{"archive":plan["qualified_method_archive"],"producer":producer,
              "method":plan["production_method"],"skill_files":retained})
        (root/"seed-admissions.json").write_bytes(archive.read("admissions.json"))


def native(root, identity, plan):
    out = root/"gametest"
    world = out/"world"
    mods = world/"mods"
    mods.mkdir(parents=True)
    sdk = ROOT/"build/server-sdk"
    installed = (ROOT/JAR,ROOT/NATIVE,sdk/"fabric-api.jar",sdk/"gametest.jar")
    for path in installed:
        shutil.copy2(path,mods/path.name)
    (world/"eula.txt").write_text("eula=true\n")
    properties = f"online-mode=false\nserver-ip=127.0.0.1\nserver-port=25567\nlevel-seed={plan['seeds']['host']}\nspawn-protection=0\nlevel-name=j03-native\n"
    (world/"server.properties").write_text(properties)
    image = subprocess.check_output(["docker","image","inspect","--format","{{.Id}}",RUNTIME],text=True).strip()
    require(image==os.environ["CC_J00_RUNTIME_IMAGE_ID"],"Pinned Docker image changed")
    paths = [Path(p) for p in (sdk/"runtime-classpath.txt").read_text().split(os.pathsep)]
    flags = ("PLAYER_ASSISTANCE","STORAGE_REGISTRATION","I00_PRODUCTION","ACTIVITY_RUNTIME","ACTIVITY_VIEW",
             "DEPOSIT_EVIDENCE","RESOURCE_RECEIPT_PREFIX","JOB_HISTORY","RUNTIME_HISTORY")
    write(out/"identity.json",{**identity,"runtime_image":image,"seed":plan["seeds"]["host"],"flags":list(flags),
          "installed":{p.name:path_hash(mods/p.name) for p in installed},
          "runtime":{str(p.relative_to(ROOT)):path_hash(p) for p in paths}})
    command = ["docker","run","--rm","--init","--memory","2g","--user",f"{os.getuid()}:{os.getgid()}",
               "--mount",f"type=bind,source={ROOT},target=/repo,readonly",
               "--mount",f"type=bind,source={root},target=/evidence","-w","/evidence/gametest/world"]
    for flag in flags:
        command += ["-e","COGNITIVECRAFT_"+flag+"=true"]
    command += ["--entrypoint","java",image,"-Xms256M","-Xmx1100M","-Dfabric-api.gametest",
                "-Dcognitivecraft.gametest.trace=true","-Dfabric-api.gametest.report-file=/evidence/gametest/native-results.xml",
                "-Dcognitivecraft.j03.world=assistance-20261028","-Dcognitivecraft.j03.frames=/evidence/gametest/native.jsonl",
                "-Dcognitivecraft.j03.skills=/evidence/seed-skills","-cp",
                os.pathsep.join("/repo/"+str(p.relative_to(ROOT)) for p in paths),
                "net.fabricmc.loader.impl.launch.knot.KnotServer","nogui"]
    try:
        with (out/"stdout.log").open("w") as log:
            result = subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=3000).returncode
        write(out/"exit.json",{"status":result})
        require(result==0,"J03 native GameTest failed")
    finally:
        (out/"world.properties").write_text(properties)
        for glob,name in (("jobs/v1/state.jsonl","jobs.jsonl"),("recipe-evidence/phases.jsonl","phases.jsonl"),
                          ("recipe-evidence-required.json","journal-required.json"),("leases/v1/state.jsonl","leases.jsonl")):
            for path in world.glob("**/data/cognitivecraft/"+glob):
                shutil.copy2(path,out/name)


ADMISSION_REFUSED = "RETENTION_ADMISSION_DENIED"


def collect(root, mode, client):
    """Run one client collection; client(attempt_root, log) returns True on failure.

    The frozen J02 baseline JAR predates the storage admission window, so world opening can refuse its
    storage. That one named refusal is retried once, keeping the refused attempt; every other failure,
    and any candidate failure, is final.
    """
    attempt, log = root/("client-"+mode), root/("client-"+mode+".log")
    failed = client(attempt, log)
    refused = failed and mode == "baseline" and any(
        ADMISSION_REFUSED in path.read_text(errors="replace") for path in attempt.glob("clients/*/events.jsonl"))
    if not refused:
        return failed
    attempt.rename(root/("client-"+mode+"-admission-refused"))
    log.rename(root/("client-"+mode+"-admission-refused.log"))
    return client(attempt, log)


def clients(root, pin):
    baseline = root.parent/(root.name+"-j02-worktree")
    subprocess.run(["git","worktree","add","--detach",str(baseline),pin["source_sha"]],cwd=ROOT,check=True)
    errors = []
    try:
        (baseline/JAR).parent.mkdir(parents=True)
        shutil.copy2(root/"j02-baseline.jar",baseline/JAR)
        for name in ("e2e-sdk","server-sdk","e2e-driver"):
            shutil.copytree(ROOT/"build"/name,baseline/"build"/name,copy_function=os.link)
        for mode, checkout in (("baseline",baseline),("candidate",ROOT)):
            env = {**os.environ,"CC_J01_CHECKOUT_E2E":str(checkout/"e2e"),"PYTHONDONTWRITEBYTECODE":"1"}
            env.pop("COGNITIVECRAFT_E2E_CACHE",None)
            def client(attempt, log_path, mode=mode, checkout=checkout, env=env):
                with log_path.open("w") as log:
                    return subprocess.run(["python3",str(HERE/"player_assistance_client.py"),"--root",str(attempt),
                         "--skills",str(root/"seed-skills"),"--mode",mode],cwd=checkout,env=env,stdout=log,
                         stderr=subprocess.STDOUT,timeout=900).returncode != 0
            if collect(root, mode, client):
                errors.append(mode)
    finally:
        subprocess.run(["git","worktree","remove","--force",str(baseline)],cwd=ROOT,check=True)
    require(not errors,"J03 client collection failed: "+",".join(errors))


def run(root):
    lock,pin,plan = validate(),validate_j03(),read(HERE/"j03-plan.json")
    require(plan["stage"]=="J03" and set(plan["case_status"])=={"J03-U01","J03-GT01","J03-CL01"},"J03 case schedule differs")
    require(not text("status","--porcelain"),"The built source checkout must be frozen")
    require(all((ROOT/p).is_file() for p in (JAR,NATIVE,D_FIXTURE,run_j02.NATIVE,"build/e2e-sdk/integrity.json")),"Mandatory release or fixture missing")
    package(root,pin,plan,lock["required"]["I00"])
    ident = {"source_sha":text("rev-parse","HEAD"),"tree_sha":text("rev-parse","HEAD^{tree}"),
             "jar_sha256":path_hash(ROOT/JAR),"workflow_run":int(os.environ["GITHUB_RUN_ID"]) if os.getenv("GITHUB_RUN_ID") else None,
             "attempt":int(os.environ["GITHUB_RUN_ATTEMPT"]) if os.getenv("GITHUB_RUN_ATTEMPT") else None}
    write(root/"identity.json",ident)
    with (root/"python.log").open("w") as log:
        subprocess.run(["python3","-m","unittest","discover","-s","e2e/joint_cd","-p","test_*.py","-v"],
                       cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True)
    older = root/"j02-regression"
    j01 = older/"j01-registration-regression"
    j01.mkdir()
    schedule = (lambda:native(root,ident,plan), lambda:clients(root,pin),
                lambda:run_j02.native(older,ident,read(HERE/"j02-plan.json")),
                lambda:run_j02.clients(older,validate_j02()),
                lambda:registration_game_test(j01,ident,read(HERE/"j01-plan.json")),
                lambda:run_j02.d_regression(older,ident))
    errors = []
    for collect in schedule:
        try:
            collect()
        except (ValueError,OSError,subprocess.SubprocessError) as error:
            errors.append(str(error))
            print(error,flush=True)
    require(not errors and path_hash(ROOT/JAR)==ident["jar_sha256"],"Native collection failed: "+" | ".join(errors))
