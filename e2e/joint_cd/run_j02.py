"""Collect the frozen J02 observations using the established Docker and SDK programs."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from zipfile import ZipFile

from prerequisites import HERE, ROOT, read, require, text, validate, validate_j01, validate_j02
from run_j01 import D_FIXTURE, JAR, RUNTIME, game_test as registration_game_test, write
from verify import path_hash

NATIVE = Path("build/joint-cd-logistics-native/joint-cd-logistics-fixtures.jar")
PACKAGE = ROOT / "build/e2e/joint-cd/j01-package.zip"


def package(root, predecessor):
    require(path_hash(PACKAGE) == predecessor["artifact_sha256"], "Exact prior J01 archive is required")
    with ZipFile(PACKAGE) as archive:
        artifact_root = "build/e2e/joint-cd/J01/"
        frozen = {"j01-receipt.json": artifact_root + "qualified.json",
                  "j01-baseline.jar": JAR.as_posix(),
                  "j00-baseline.jar": artifact_root + "j00-baseline.jar",
                  "d01-frozen-perf-baseline.json": artifact_root + "d01-frozen-perf-baseline.json"}
        for name, member in frozen.items():
            (root / name).write_bytes(archive.read(member))
    verify_package(root, predecessor)


def verify_package(root, predecessor):
    require(path_hash(root / "j01-receipt.json") == predecessor["receipt_sha256"]
            and path_hash(root / "j01-baseline.jar") == predecessor["jar_sha256"]
            and path_hash(root / "j00-baseline.jar") == validate_j01()["jar_sha256"]
            and path_hash(root / "d01-frozen-perf-baseline.json") == "1c809cb06a18879b081f96f79d1b6da0f3a1582c7ca5248b6006a2698b6bb2ff",
            "Prior qualified evidence bytes changed")
    receipt = read(root / "j01-receipt.json")
    require(all(receipt[k] == predecessor[k] for k in ("source_sha", "tree_sha", "jar_sha256", "workflow_run", "attempt", "gate_status"))
            and receipt["docs_sha"] == predecessor["docs_input_sha"], "J01 receipt bindings differ")
    return receipt


def docker(output, *arguments, directory="/repo", enabled=False):
    image = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", RUNTIME], text=True).strip()
    require(image == os.environ["CC_J00_RUNTIME_IMAGE_ID"], "Pinned runtime image changed")
    command = ["docker", "run", "--rm", "--init", "--memory", "2g", "--user", f"{os.getuid()}:{os.getgid()}",
               "--mount", f"type=bind,source={ROOT},target=/repo,readonly",
               "--mount", f"type=bind,source={output},target=/evidence", "-w", directory]
    if enabled:
        command += ["-e", "COGNITIVECRAFT_STORAGE_REGISTRATION=true", "-e", "COGNITIVECRAFT_NATIVE_LOGISTICS=true"]
    command += ["--entrypoint", arguments[0], image, *arguments[1:]]
    with (output / "stdout.log").open("w") as log:
        return subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=3000).returncode


def native(root, identity, plan):
    output = root / "gametest"
    world = output / "world"
    installed = world / "mods"
    installed.mkdir(parents=True)
    sdk = ROOT / "build/server-sdk"
    mods = [ROOT / JAR, ROOT / NATIVE, sdk / "fabric-api.jar", sdk / "gametest.jar"]
    for path in mods:
        shutil.copy2(path, installed / path.name)
    (world / "eula.txt").write_text("eula=true\n")
    props = f"online-mode=false\nserver-ip=127.0.0.1\nserver-port=25567\nlevel-seed={plan['seeds']['host']}\nspawn-protection=0\nlevel-name=j02-native\n"
    (world / "server.properties").write_text(props)
    runtime = [Path(p) for p in (sdk / "runtime-classpath.txt").read_text().split(os.pathsep)]
    write(output / "identity.json", {**identity, "seed": plan["seeds"]["host"], "runtime_image": os.environ["CC_J00_RUNTIME_IMAGE_ID"],
                "installed": {path.name: path_hash(installed / path.name) for path in mods},
                "runtime": {str(path.relative_to(ROOT)): path_hash(path) for path in runtime}})
    classpath = os.pathsep.join("/repo/" + str(path.relative_to(ROOT)) for path in runtime)
    try:
        result = docker(output, "java", "-Xms256M", "-Xmx1100M", "-Dfabric-api.gametest",
                        "-Dcognitivecraft.gametest.trace=true", "-Dfabric-api.gametest.report-file=/evidence/native-results.xml",
                        "-Dcognitivecraft.j02.world=logistics-20261028", "-Dcognitivecraft.j02.frames=/evidence/native.jsonl", "-cp",
                        classpath, "net.fabricmc.loader.impl.launch.knot.KnotServer", "nogui", directory="/evidence/world", enabled=True)
        write(output / "exit.json", {"status": result})
        require(result == 0, "J02 native GameTest failed; see gametest/stdout.log")
    finally:
        (output / "world.properties").write_text(props)
        for glob, name in (("recipe-evidence/phases.jsonl", "phases.jsonl"), ("jobs/v1/state.jsonl", "jobs.jsonl"),
                           ("leases/v1/state.jsonl", "leases.jsonl"), ("recipe-evidence-required.json", "journal-required.json")):
            for path in world.glob("**/data/cognitivecraft/" + glob):
                shutil.copy2(path, output / name)
        shutil.rmtree(world)


def d_regression(root, identity):
    output = root / "d-regression"
    output.mkdir()
    shutil.copy2(root / "j00-baseline.jar", output / "baseline.jar")
    code = """from pathlib import Path
import json,sys
sys.path.insert(0,'/repo/e2e/parallel_d')
from native_runner import run
root=Path('/evidence')
run(root/'native',Path('/repo')/sys.argv[1],Path('/repo')/sys.argv[2],json.loads(sys.argv[3]),
    root/'baseline.jar',stage='D09',baseline_pin=sys.argv[4],production_marker=True)
"""
    result = docker(output, "python3", "-c", code, str(JAR), str(D_FIXTURE), json.dumps(identity), validate_j01()["jar_sha256"])
    write(output / "exit.json", {"status": result})
    require(result == 0, "Affected D native regression failed; see d-regression stdout")


def clients(root, predecessor):
    baseline = root.parent / (root.name + "-j01-worktree")
    subprocess.run(["git", "worktree", "add", "--detach", str(baseline), predecessor["source_sha"]], cwd=ROOT, check=True)
    errors = []
    try:
        (baseline / JAR).parent.mkdir(parents=True)
        shutil.copy2(root / "j01-baseline.jar", baseline / JAR)
        for name in ("e2e-sdk", "server-sdk", "e2e-driver"):
            shutil.copytree(ROOT / "build" / name, baseline / "build" / name, copy_function=os.link)
        for mode, checkout in (("baseline", baseline), ("candidate", ROOT)):
            env = {**os.environ, "CC_J01_CHECKOUT_E2E": str(checkout / "e2e"), "PYTHONDONTWRITEBYTECODE": "1"}
            env.pop("COGNITIVECRAFT_E2E_CACHE", None)
            with (root / ("client-" + mode + ".log")).open("w") as log:
                result = subprocess.run(["python3", str(HERE / "logistics_owner_client.py"), "--root",
                              str(root / ("client-" + mode)), "--mode", mode], cwd=checkout, env=env, stdout=log, stderr=subprocess.STDOUT)
                if result.returncode:
                    errors.append(mode)
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(baseline)], cwd=ROOT, check=True)
    require(not errors, "J02 connected collection failed for " + ",".join(errors))


def run(root):
    validate()
    predecessor = validate_j02()
    plan = read(HERE / "j02-plan.json")
    require(plan["stage"] == "J02" and set(plan["case_status"]) == {"J02-U01", "J02-GT01", "J02-CL01"}, "Changed J02 case inventory")
    require(not text("status", "--porcelain"), "The exact frozen source checkout is required")
    require(all((ROOT / path).is_file() for path in (JAR, NATIVE, D_FIXTURE, "build/e2e-sdk/integrity.json")),
            "Build production and isolated fixtures and prepare the verified SDK first")
    package(root, predecessor)
    identity = {"source_sha": text("rev-parse", "HEAD"), "tree_sha": text("rev-parse", "HEAD^{tree}"),
                "jar_sha256": path_hash(ROOT / JAR), "workflow_run": int(os.environ["GITHUB_RUN_ID"]) if os.getenv("GITHUB_RUN_ID") else None,
                "attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]) if os.getenv("GITHUB_RUN_ATTEMPT") else None}
    write(root / "identity.json", identity)
    with (root / "python.log").open("w") as log:
        subprocess.run(["python3", "-m", "unittest", "discover", "-s", "e2e/joint_cd", "-p", "test_*.py", "-v"],
                       cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
    j01 = root / "j01-registration-regression"
    j01.mkdir()
    errors = []
    for collect in (lambda: native(root, identity, plan), lambda: clients(root, predecessor),
                    lambda: registration_game_test(j01, identity, read(HERE / "j01-plan.json")), lambda: d_regression(root, identity)):
        try:
            collect()
        except (ValueError, OSError, subprocess.SubprocessError) as failure:
            errors.append(str(failure))
            print(str(failure), flush=True)
    require(not errors and path_hash(ROOT / JAR) == identity["jar_sha256"], "J02 raw collection failed: " + " | ".join(errors))
    print("Collected J02 native Jobs, two connected clients, and affected J01/D regression schedules.")
