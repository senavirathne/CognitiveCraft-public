#!/usr/bin/env bash
set -euo pipefail
mkdir -p "$J03_ROOT"

cc_j03_purpose=$(python3 -c 'import json; print(json.load(open("e2e/joint_cd/verification-request.json"))["purpose"])')
if [ "$cc_j03_purpose" = "inspect-retained-j03-game-test" ]; then
  gh api repos/senavirathne/CognitiveCraft-public/actions/artifacts/15520065633/zip > build/e2e/joint-cd/retained-j03-15520065633.zip
  python3 - "$J03_ROOT" <<'PY' | tee "$J03_ROOT/retained-review.log"
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile
p = Path("build/e2e/joint-cd/retained-j03-15520065633.zip")
with p.open("rb") as stream:
    assert hashlib.file_digest(stream, "sha256").hexdigest() == "b24139d810e3156a4520d92712025b5167ac6da1c3254d37d933bdd7df8d4a50"
prefix = "build/e2e/joint-cd/J03/"
with ZipFile(p) as bundle:
    normalized = set(bundle.namelist())
    def stored(name):
        return bundle.read(prefix + name).decode()
    print("RETAINED_IDENTITY", stored("identity.json"))
    for test in ["gametest", "client-candidate"]:
        owner = "gametest/jobs.jsonl" if test == "gametest" else "client-candidate/completed-jobs.jsonl"
        rows = [json.loads(line) for line in stored(owner).splitlines()]
        header, job = rows
        attempts = [{k:v for k,v in a.items() if k not in ("request","executions")} for a in job["attempts"]]
        fields = {k:job.get(k) for k in ("id","revision","generation","state","reason","usage","allowance","events")}
        fields["attempts"] = [{**a,"resourceReceipts":[{k:v for k,v in receipt.items() if k!="choice"} for receipt in a.get("resourceReceipts",[])]} for a in attempts]
        fields["currentStep"] = job["activity"].get("currentStep")
        fields["checkpoints"] = job["activity"]["checkpoints"]
        print("RETAINED_JOB", test, json.dumps(fields, sort_keys=True))
        name = "gametest/phases.jsonl" if test == "gametest" else "client-candidate/server/game/world/data/cognitivecraft/recipe-evidence/phases.jsonl"
        if prefix + name in normalized:
            for line in stored(name).splitlines()[-20:]:
                row = json.loads(line)
                print("RETAINED_PHASE", test, json.dumps(row, sort_keys=True))
    for target in ("gametest/journal-required.json", "gametest/leases.jsonl"):
        if prefix + target in normalized:
            print("RETAINED_A_OWNER", target, stored(target)[-9000:])
    native = "gametest/stdout.log"
    for line in stored(native).splitlines():
        if any(word in line for word in ("FENCE", "DISPATCH", "J03", "lease", "DEPOSIT", "Job", "recipe", "ERROR", "WARN")):
            if "minecraft:" not in line or len(line) < 4000:
                print("RETAINED_NATIVE_LOG", line)
PY
  exit 0
fi

python3 - <<'PY' | tee "$J03_ROOT/request.log"
import json
from pathlib import Path
root = Path("e2e/joint_cd")
request = json.loads((root / "verification-request.json").read_bytes())
proof = json.loads((root / "j03-docs-snapshot.json").read_bytes())
assert request["stage"] == "J03" and request["purpose"] == "same-root-player-assistance"
assert request["docs_sha"] == proof["commit"]["sha"]
print(json.dumps(request))
PY
python3 e2e/joint_cd/prerequisites.py --stage J03 --require-qualified-a10-i00-c08-d11 | tee "$J03_ROOT/prerequisites.log"
python3 e2e/joint_cd/contracts/verify_contract.py --contract e2e/joint_cd/contracts | tee "$J03_ROOT/contracts.log"
python3 e2e/joint_cd/docs_check.py --stage J03 --docs-root "$J00_DOCS" --materialize | tee "$J03_ROOT/docs-input.log"
python3 e2e/joint_cd/ownership.py --stage J03 --docs-root "$J00_DOCS" | tee "$J03_ROOT/pre-build-audit.log"
build_result=0
bash gradlew --no-daemon --stacktrace --no-build-cache \
  -I e2e/parallel_d/native/fixture.init.gradle \
  -I e2e/joint_cd/native/fixture.init.gradle \
  -I e2e/joint_cd/native/j02/fixture.init.gradle \
  -I e2e/joint_cd/native/j03/fixture.init.gradle \
  :core:test :providers:test :fabric:test :fabric:build :fabric:gameTestJar :fabric:parallelDNativeJar \
  :fabric:jointCdNativeJar :fabric:jointCdLogisticsNativeJar :fabric:jointCdAssistanceNativeJar 2>&1 | tee "$J03_ROOT/gradle.log" || build_result=$?
for cc_module in core providers fabric; do
  mkdir -p "$J03_ROOT/module-xml/$cc_module"
  if compgen -G "$cc_module/build/test-results/test/TEST-*.xml" > /dev/null; then
    cp "$cc_module/build/test-results/test"/TEST-*.xml "$J03_ROOT/module-xml/$cc_module/"
    cp -a "$cc_module/build/test-results/test/binary" "$J03_ROOT/module-xml/$cc_module/"
  fi
done

if [ "$build_result" -ne 0 ]; then
  python3 - "$J03_ROOT" <<'PY'
from pathlib import Path
import sys
from xml.etree import ElementTree as ET
for path in Path(sys.argv[1]).glob("module-xml/*/TEST-*.xml"):
    for case in ET.parse(path).getroot().findall("testcase"):
        for failed in case.findall("failure") + case.findall("error"):
            print(case.get("classname"), case.get("name"), failed.get("message"))
            print((failed.text or "")[:5000])
PY
  exit "$build_result"
fi
sha256sum fabric/build/libs/ai-villages-0.1.0.jar | tee "$J03_ROOT/release.sha256"
python3 e2e/runtime.py prepare 2>&1 | tee "$J03_ROOT/sdk-prepare.log"
python3 e2e/runtime.py compile 2>&1 | tee "$J03_ROOT/driver-compile.log"
mkdir -p "$J03_ROOT/j02-regression"
cc_j02_evidence_root=$(realpath "$J03_ROOT/j02-regression")
(
  cd e2e/parallel_d
  CC_D_ACL_EVIDENCE="$cc_j02_evidence_root/d03-acl" CC_D_RESOLUTION_EVIDENCE="$cc_j02_evidence_root/d04-resolution" \
    python3 -m unittest -v test_acl_sequences test_resolution_order
) 2>&1 | tee "$J03_ROOT/j02-regression/d-storage-policy-regressions.log"
cc_j02_base_image=$(python3 -c 'import json; print(json.load(open("e2e/joint_cd/stage-plan.json"))["frozen_native_image"])')
docker pull "$cc_j02_base_image"
docker tag "$cc_j02_base_image" eclipse-temurin:25-jdk-noble
docker image inspect "$cc_j02_base_image" > "$J03_ROOT/base-image.json"
docker build --build-arg E2E_UID="$(id -u)" --build-arg E2E_GID="$(id -g)" \
  -f e2e/Dockerfile -t cognitivecraft-e2e:java25 . 2>&1 | tee "$J03_ROOT/runtime-build.log"
docker image inspect cognitivecraft-e2e:java25 > "$J03_ROOT/runtime-image.json"
export CC_J00_RUNTIME_IMAGE_ID
CC_J00_RUNTIME_IMAGE_ID=$(docker image inspect --format '{{.Id}}' cognitivecraft-e2e:java25)
gh api repos/senavirathne/CognitiveCraft-public/actions/artifacts/15454556723/zip > build/e2e/joint-cd/j02-package.zip
gh api repos/senavirathne/CognitiveCraft-public/actions/artifacts/15315781746/zip > build/e2e/joint-cd/i00-method-seed.zip
stage_result=0
python3 e2e/joint_cd/stage.py run --stage J03 --built --root "$J03_ROOT" 2>&1 | tee "$J03_ROOT/stage.log" || stage_result=$?
python3 e2e/joint_cd/docs_check.py --stage J03 --docs-root "$J00_DOCS" | tee "$J03_ROOT/docs-final.log"
python3 e2e/joint_cd/ownership.py --stage J03 --docs-root "$J00_DOCS" \
  --jar fabric/build/libs/ai-villages-0.1.0.jar | tee "$J03_ROOT/post-build-audit.log"
sha256sum --check "$J03_ROOT/release.sha256"
if [ "$stage_result" -ne 0 ]; then
  python3 - "$J03_ROOT" <<'PY'
import json
from pathlib import Path
import re
import sys
root = Path(sys.argv[1])
for name in ("gametest/stdout.log", "gametest/native-results.xml", "gametest/native.jsonl", "gametest/jobs.jsonl",
             "client-baseline.log", "client-candidate.log", "client-candidate/clients/PlayerA/events.jsonl", "client-candidate/server/game/logs/latest.log",
             "j01-registration-regression/gametest/stdout.log", "d-regression/stdout.log"):
    path = root / name
    if not path.is_file():
        continue
    print("\nEvidence " + name, flush=True)
    lines = path.read_text(errors="replace").splitlines()
    if name.endswith("stdout.log"):
        lines = [line for line in lines if not re.search(r"INFO\]: \[[+_X]+\]", line)]
    if name.endswith("events.jsonl"):
        lines = [line for line in lines if "Assistance" in line or "unavailable in your" in line]
    if name == "gametest/stdout.log":
        first = [line for line in lines if re.search(r"J02 native route|LEASE_OBSERVATION|Exception:", line)]
        for line in first[:30]:
            print(line[:1700])
    for line in lines[-48:]:
        print(line[:1200])
PY
  exit "$stage_result"
fi
python3 e2e/joint_cd/verify.py --stage J03 --root "$J03_ROOT" --source "$GITHUB_SHA" \
  --tree "$(git rev-parse 'HEAD^{tree}')" --jar fabric/build/libs/ai-villages-0.1.0.jar \
  --docs-root "$J00_DOCS" --output "$J03_ROOT/qualified.json"

python3 - "$J03_ROOT/qualified.json" <<'PY'
import json
from pathlib import Path
import sys
value = json.loads(Path(sys.argv[1]).read_bytes())
keys = ("source_sha", "tree_sha", "jar_sha256", "docs_sha", "docs_tree", "workflow_run", "attempt",
        "gate_status", "module_tests", "required_cases", "native", "connected", "performance_ms_per_tick")
print("J03_RECEIPT " + json.dumps({key: value[key] for key in keys} |
      {"raw_files": len(value["raw_digests"]), "d_native_processes": value["regressions"]["D"]["processes"]},
      sort_keys=True, separators=(",",":")))
PY
sha256sum "$J03_ROOT/qualified.json"
