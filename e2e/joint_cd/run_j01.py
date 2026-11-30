"""Collect the frozen J01 schedule against one built release and the qualified predecessor."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from zipfile import ZipFile

from prerequisites import HERE, ROOT, read, require, text, validate, validate_j01
from verify import path_hash

JAR = Path("fabric/build/libs/ai-villages-0.1.0.jar")
NATIVE = Path("build/joint-cd-native/joint-cd-fixtures.jar")
D_FIXTURE = Path("build/parallel-d-native/parallel-d-fixtures.jar")
RUNTIME = "cognitivecraft-e2e:java25"
J00_ZIP = ROOT / "build/e2e/joint-cd/j00-package.zip"
D11_ZIP = ROOT / "build/e2e/joint-cd/d11-package.zip"


def write(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def docker(output, *arguments, directory="/repo", enable_storage=False):
    image = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", RUNTIME], text=True).strip()
    require(image == os.environ["CC_J00_RUNTIME_IMAGE_ID"], "The pinned shared Docker image changed.")
    command = ["docker", "run", "--rm", "--init", "--memory", "2g", "--user", f"{os.getuid()}:{os.getgid()}",
               "--mount", f"type=bind,source={ROOT},target=/repo,readonly",
               "--mount", f"type=bind,source={output},target=/evidence", "-w", directory]
    if enable_storage:
        command += ["-e", "COGNITIVECRAFT_STORAGE_REGISTRATION=true"]
    command += ["--entrypoint", arguments[0], image, *arguments[1:]]
    with (output / "stdout.log").open("w") as log:
        return subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=3000).returncode


def game_test(root, identity, plan):
    output = root / "gametest"
    output.mkdir()
    world = output / "world"
    installed = world / "mods"
    installed.mkdir(parents=True)
    sdk = ROOT / "build/server-sdk"
    dependencies = [sdk / "fabric-api.jar", sdk / "gametest.jar"]
    install = [ROOT / JAR, ROOT / NATIVE, *dependencies]
    for file in install:
        shutil.copy2(file, installed / file.name)
    (world / "eula.txt").write_text("eula=true\n")
    (world / "server.properties").write_text("online-mode=false\nserver-ip=127.0.0.1\nserver-port=25567\n"
        f"level-seed={plan['seeds']['host']}\nspawn-protection=0\nlevel-name=j01-native\n")
    runtime = [Path(p) for p in (sdk / "runtime-classpath.txt").read_text().split(os.pathsep)]
    observed = {**identity, "seed": plan["seeds"]["host"], "runtime_image": os.environ["CC_J00_RUNTIME_IMAGE_ID"],
                "installed": {file.name: path_hash(installed / file.name) for file in install},
                "runtime": {str(file.relative_to(ROOT)): path_hash(file) for file in runtime}}
    write(output / "identity.json", observed)
    classpath = os.pathsep.join("/repo/" + str(file.relative_to(ROOT)) for file in runtime)
    result = docker(output, "java", "-Xms256M", "-Xmx1100M", "-Dfabric-api.gametest",
                    "-Dfabric-api.gametest.report-file=/evidence/native-results.xml",
                    "-Dcognitivecraft.j01.world=registration-20261028", "-Dcognitivecraft.j01.frames=/evidence/native.jsonl",
                    "-cp", classpath, "net.fabricmc.loader.impl.launch.knot.KnotServer", "nogui",
                    directory="/evidence/world", enable_storage=True)
    write(output / "exit.json", {"status": result})
    try:
        require(result == 0, f"J01 native GameTest failed, exit {result}. See {output}/stdout.log.")
    finally:
        (output / "world.properties").write_bytes((world / "server.properties").read_bytes())
        for file in world.glob("**/data/cognitivecraft/storage/v1/metadata.*"):
            shutil.copy2(file, output / file.name)
        shutil.rmtree(world)


def d_regression(root, identity, j00):
    output = root / "d-regression"
    output.mkdir()
    shutil.copy2(root / "j00-baseline.jar", output / "baseline.jar")
    command = """from pathlib import Path
import json,sys
sys.path.insert(0,'/repo/e2e/parallel_d')
from native_runner import run
root=Path('/evidence')
run(root/'native',Path('/repo')/sys.argv[1],Path('/repo')/sys.argv[2],json.loads(sys.argv[3]),root/'baseline.jar',
    stage='D05',baseline_pin=sys.argv[4],production_marker=True)
"""
    result = docker(output, "python3", "-c", command, str(JAR), str(D_FIXTURE), json.dumps(identity), j00["jar_sha256"])
    write(output / "exit.json", {"status": result})
    require(result == 0, f"J01 D storage regression failed, exit {result}. See {output}/stdout.log.")


def packages(root, pins, j00, j00_package, d11_package):
    require(path_hash(j00_package) == j00["artifact_sha256"], "Changed J00 qualification bundle.")
    with ZipFile(j00_package) as archive:
        receipt = archive.read("build/e2e/joint-cd/J00/qualified.json")
        jar = archive.read(JAR.as_posix())
    (root / "j00-receipt.json").write_bytes(receipt)
    (root / "j00-baseline.jar").write_bytes(jar)
    require(path_hash(root / "j00-receipt.json") == j00["receipt_sha256"]
            and path_hash(root / "j00-baseline.jar") == j00["jar_sha256"], "J00 receipt or production byte mismatch.")
    d11 = pins["required"]["D11"]
    require(path_hash(d11_package) == d11["qualified_artifact_sha256"], "Changed D11 qualification bundle.")
    with ZipFile(d11_package) as archive:
        (root / "d01-frozen-perf-baseline.json").write_bytes(archive.read(
            "build/e2e/parallel-d/D11/native/baseline/evidence/performance.json"))


def client(root, j00):
    baseline = root.parent / (root.name + "-j00-worktree")
    subprocess.run(["git", "worktree", "add", "--detach", str(baseline), j00["source_sha"]], cwd=ROOT, check=True)
    try:
        target = baseline / JAR
        target.parent.mkdir(parents=True)
        shutil.copy2(root / "j00-baseline.jar", target)
        for name in ("e2e-sdk", "server-sdk", "e2e-driver"):
            shutil.copytree(ROOT / "build" / name, baseline / "build" / name, copy_function=os.link)
        for mode, checkout in (("baseline", baseline), ("candidate", ROOT)):
            env = {**os.environ, "CC_J01_CHECKOUT_E2E": str(checkout / "e2e"), "PYTHONDONTWRITEBYTECODE": "1"}
            env.pop("COGNITIVECRAFT_E2E_CACHE", None)
            with (root / ("client-" + mode + ".log")).open("w") as log:
                subprocess.run(["python3", str(HERE / "no_coordinate_registration.py"), "--root", str(root / ("client-" + mode)),
                                "--mode", mode], cwd=checkout, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(baseline)], cwd=ROOT, check=True)


def run(root, j00_package=J00_ZIP, d11_package=D11_ZIP):
    pins, j00 = validate(), validate_j01()
    plan = read(HERE / "j01-plan.json")
    require(plan["stage"] == "J01" and set(plan["case_status"]) == {"J01-U01", "J01-GT01", "J01-CL01"},
            "Different J01 case inventory.")
    require(not text("status", "--porcelain"), "Run only the exact frozen source checkout.")
    require(all((ROOT / file).is_file() for file in (JAR, NATIVE, D_FIXTURE, "build/e2e-sdk/integrity.json")),
            "Build the release and prepare the verified SDK and isolated fixtures first.")
    root.mkdir(parents=True, exist_ok=True)
    packages(root, pins, j00, j00_package, d11_package)
    release = path_hash(ROOT / JAR)
    identity = {"source_sha": text("rev-parse", "HEAD"), "tree_sha": text("rev-parse", "HEAD^{tree}"),
                "jar_sha256": release, "workflow_run": int(os.environ["GITHUB_RUN_ID"]) if os.getenv("GITHUB_RUN_ID") else None,
                "attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]) if os.getenv("GITHUB_RUN_ATTEMPT") else None}
    with (root / "python.log").open("w") as log:
        subprocess.run(["python3", "-m", "unittest", "discover", "-s", "e2e/joint_cd", "-p", "test_*.py", "-v"],
                       cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
    # All targets can emit useful evidence even when an earlier native phase fails.
    failures = []
    for collect in (lambda: game_test(root, identity, plan), lambda: d_regression(root, identity, j00),
                    lambda: client(root, j00)):
        try:
            collect()
        except (ValueError, OSError, subprocess.SubprocessError) as failure:
            failures.append(str(failure))
            print(failure, flush=True)
    require(not failures and release == path_hash(ROOT / JAR), "J01 raw collection failed: " + " | ".join(failures))
    print("Collected native GameTests, D storage regressions, and paired connected-client observations.")
