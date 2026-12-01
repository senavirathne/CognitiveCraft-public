#!/usr/bin/env bash
set -euo pipefail
mkdir -p "$J02_ROOT"
if grep -Fq '"purpose": "review-latest-j02-native-evidence"' e2e/joint_cd/verification-request.json; then
  cc_audit_zip=$(mktemp)
  trap 'rm -f "$cc_audit_zip"' EXIT
  gh api repos/senavirathne/CognitiveCraft-public/actions/artifacts/15452861715/zip > "$cc_audit_zip"
  python3 - "$cc_audit_zip" <<'PY' | tee "$J02_ROOT/failed-run-review.log"
import hashlib,json,re,sys
from pathlib import Path
from zipfile import ZipFile
arc=Path(sys.argv[1])
with arc.open("rb") as reader:
    assert hashlib.file_digest(reader, "sha256").hexdigest()=="99294d6ed7c381a20e77e3560819b493e1a9da47f67b300514eb497cb44b51a7"
prefix="build/e2e/joint-cd/J02/"
with ZipFile(arc) as z:
    print("Archived candidate identity", z.read(prefix+"identity.json").decode().strip())
    log=z.read(prefix+"gametest/stdout.log").decode(errors="replace")
    for line in log.splitlines():
        if re.search(r"J02|LEASE_OBSERVATION|Navigation|Exception|read-only|Storage unavailable",line) and "tickInternal" not in line:
            print(line[:1700])
    for name in ("gametest/native.jsonl","gametest/leases.jsonl","gametest/phases.jsonl","gametest/journal-required.json"):
        if prefix+name in z.namelist():
            print(name)
            for line in z.read(prefix+name).decode().splitlines():
                print(line[:1910])
    for name in ("before","withdrawn","cancelled","after"):
        data=json.loads(z.read(prefix+"client-candidate/"+name+".json"))
        state=data["observed"]
        print(name, {"tick":state["gameTick"],"counts":data["counts"],"statuses":data["statuses"],
              "actors":[(node["pos"],node["uuid"],node.get("inventory")) for node in state["actors"]]})
    for name in ("client-candidate/saved-owners/recipe-evidence/phases.jsonl",
                 "client-candidate/saved-owners/leases/v1/state.jsonl"):
        print(name)
        for line in z.read(prefix+name).decode().splitlines():
            print(line[:1700])
    for name in ("gametest/native-results.xml", "j01-registration-regression/gametest/exit.json","d-regression/exit.json"):
        print(name,z.read(prefix+name).decode().strip()[:1600])
PY
  exit 0
fi
python3 - <<'PY' | tee "$J02_ROOT/request.log"
import json
from pathlib import Path
root = Path("e2e/joint_cd")
request = json.loads((root / "verification-request.json").read_bytes())
proof = json.loads((root / "j02-docs-snapshot.json").read_bytes())
assert request["stage"] == "J02" and request["purpose"] == "original-job-native-logistics"
assert request["docs_sha"] == proof["commit"]["sha"]
print(json.dumps(request))
PY
python3 e2e/joint_cd/prerequisites.py --stage J02 --require-qualified-a10-i00-c08-d11 | tee "$J02_ROOT/prerequisites.log"
python3 e2e/joint_cd/contracts/verify_contract.py --contract e2e/joint_cd/contracts | tee "$J02_ROOT/contracts.log"
python3 e2e/joint_cd/docs_check.py --stage J02 --docs-root "$J00_DOCS" --materialize | tee "$J02_ROOT/docs-input.log"
python3 e2e/joint_cd/ownership.py --stage J02 --docs-root "$J00_DOCS" | tee "$J02_ROOT/pre-build-audit.log"
build_result=0
bash gradlew --no-daemon --stacktrace --no-build-cache \
  -I e2e/parallel_d/native/fixture.init.gradle \
  -I e2e/joint_cd/native/fixture.init.gradle \
  -I e2e/joint_cd/native/j02/fixture.init.gradle \
  :core:test :providers:test :fabric:test :fabric:build :fabric:gameTestJar :fabric:parallelDNativeJar \
  :fabric:jointCdNativeJar :fabric:jointCdLogisticsNativeJar 2>&1 | tee "$J02_ROOT/gradle.log" || build_result=$?
for cc_module in core providers fabric; do
  mkdir -p "$J02_ROOT/module-xml/$cc_module"
  if compgen -G "$cc_module/build/test-results/test/TEST-*.xml" > /dev/null; then
    cp "$cc_module/build/test-results/test"/TEST-*.xml "$J02_ROOT/module-xml/$cc_module/"
    cp -a "$cc_module/build/test-results/test/binary" "$J02_ROOT/module-xml/$cc_module/"
  fi
done
if [ "$build_result" -ne 0 ]; then exit "$build_result"; fi
sha256sum fabric/build/libs/ai-villages-0.1.0.jar | tee "$J02_ROOT/release.sha256"
python3 e2e/runtime.py prepare 2>&1 | tee "$J02_ROOT/sdk-prepare.log"
python3 e2e/runtime.py compile 2>&1 | tee "$J02_ROOT/driver-compile.log"
cc_j02_evidence_root=$(realpath "$J02_ROOT")
(
  cd e2e/parallel_d
  CC_D_ACL_EVIDENCE="$cc_j02_evidence_root/d03-acl" CC_D_RESOLUTION_EVIDENCE="$cc_j02_evidence_root/d04-resolution" \
    python3 -m unittest -v test_acl_sequences test_resolution_order
) 2>&1 | tee "$J02_ROOT/d-storage-policy-regressions.log"
cc_j02_base_image=$(python3 -c 'import json; print(json.load(open("e2e/joint_cd/stage-plan.json"))["frozen_native_image"])')
docker pull "$cc_j02_base_image"
docker tag "$cc_j02_base_image" eclipse-temurin:25-jdk-noble
docker image inspect "$cc_j02_base_image" > "$J02_ROOT/base-image.json"
docker build --build-arg E2E_UID="$(id -u)" --build-arg E2E_GID="$(id -g)" \
  -f e2e/Dockerfile -t cognitivecraft-e2e:java25 . 2>&1 | tee "$J02_ROOT/runtime-build.log"
docker image inspect cognitivecraft-e2e:java25 > "$J02_ROOT/runtime-image.json"
export CC_J00_RUNTIME_IMAGE_ID
CC_J00_RUNTIME_IMAGE_ID=$(docker image inspect --format '{{.Id}}' cognitivecraft-e2e:java25)
gh api repos/senavirathne/CognitiveCraft-public/actions/artifacts/15379740271/zip > build/e2e/joint-cd/j01-package.zip
stage_result=0
python3 e2e/joint_cd/stage.py run --stage J02 --built --root "$J02_ROOT" 2>&1 | tee "$J02_ROOT/stage.log" || stage_result=$?
python3 e2e/joint_cd/docs_check.py --stage J02 --docs-root "$J00_DOCS" | tee "$J02_ROOT/docs-final.log"
python3 e2e/joint_cd/ownership.py --stage J02 --docs-root "$J00_DOCS" \
  --jar fabric/build/libs/ai-villages-0.1.0.jar | tee "$J02_ROOT/post-build-audit.log"
sha256sum --check "$J02_ROOT/release.sha256"
if [ "$stage_result" -ne 0 ]; then
  python3 - "$J02_ROOT" <<'PY'
import json
from pathlib import Path
import re
import sys
root = Path(sys.argv[1])
for name in ("gametest/stdout.log", "gametest/native-results.xml", "gametest/phases.jsonl",
             "client-baseline.log", "client-candidate.log", "client-candidate/clients/PlayerB/events.jsonl",
             "j01-registration-regression/gametest/stdout.log", "d-regression/stdout.log"):
    path = root / name
    if not path.is_file():
        continue
    print("\nEvidence " + name, flush=True)
    lines = path.read_text(errors="replace").splitlines()
    if name.endswith("stdout.log"):
        lines = [line for line in lines if not re.search(r"INFO\]: \[[+_X]+\]", line)]
    if name.endswith("events.jsonl"):
        lines = [line for line in lines if "Logistics" in line or "unavailable in your" in line]
    for line in lines[-48:]:
        print(line[:1200])
PY
  exit "$stage_result"
fi
python3 e2e/joint_cd/verify.py --stage J02 --root "$J02_ROOT" --source "$GITHUB_SHA" \
  --tree "$(git rev-parse 'HEAD^{tree}')" --jar fabric/build/libs/ai-villages-0.1.0.jar \
  --docs-root "$J00_DOCS" --output "$J02_ROOT/qualified.json"

python3 - "$J02_ROOT/qualified.json" <<'PY'
import json
from pathlib import Path
import sys
value = json.loads(Path(sys.argv[1]).read_bytes())
keys = ("source_sha", "tree_sha", "jar_sha256", "docs_sha", "docs_tree", "workflow_run", "attempt",
        "gate_status", "module_tests", "required_cases", "native", "connected", "performance_ms_per_tick")
print("J02_RECEIPT " + json.dumps({key: value[key] for key in keys} |
      {"raw_files": len(value["raw_digests"]), "d_native_processes": value["affected_d_regressions"]["processes"]},
      sort_keys=True, separators=(",",":")))
PY
sha256sum "$J02_ROOT/qualified.json"
