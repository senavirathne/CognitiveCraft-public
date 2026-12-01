#!/usr/bin/env bash
set -euo pipefail
mkdir -p "$J02_ROOT"
if grep -Fq '"purpose": "review-failed-j02-artifact"' e2e/joint_cd/verification-request.json; then
  cc_previous_artifact=$(mktemp)
  trap 'rm -f "$cc_previous_artifact"' EXIT
  gh api repos/senavirathne/CognitiveCraft-public/actions/artifacts/15452182501/zip > "$cc_previous_artifact"
  python3 - "$cc_previous_artifact" <<'PY' | tee "$J02_ROOT/failed-run-review.log"
import collections
import hashlib
import json
from pathlib import Path
import re
import sys
from xml.etree import ElementTree as ET
from zipfile import ZipFile
path = Path(sys.argv[1])
with path.open("rb") as handle:
    assert hashlib.file_digest(handle, "sha256").hexdigest() == "f435110f2cf79f3262af9f130de30cabd0777158974a8ee96a54ef7fa253059f"
print("Raw failed candidate: 75eef69ac5263ce311e25af09fbf49b6b1629606, workflow run 46573612788, artifact 15452182501")
prefix = "build/e2e/joint-cd/J02/"
with ZipFile(path) as archive:
    members = archive.namelist()
    assert len(set(members)) == len(members)
    counts = collections.Counter()
    for member in members:
        if member.startswith(prefix + "module-xml/") and member.endswith(".xml"):
            for case in ET.fromstring(archive.read(member)).iter("testcase"):
                module = member.removeprefix(prefix).split("/")[1]
                counts[(module, "fail" if case.find("failure") is not None or case.find("error") is not None else "pass")] += 1
    print("Module XML counts:", dict(counts))
    for name in ("identity.json", "release.sha256", "gametest/exit.json", "gametest/native-results.xml",
                 "gametest/native.jsonl", "gametest/jobs.jsonl", "gametest/phases.jsonl",
                 "gametest/leases.jsonl", "gametest/stdout.log", "client-candidate.log",
                 "client-candidate/clients/PlayerB/events.jsonl",
                 "client-candidate/server/game/world/data/cognitivecraft/jobs/v1/state.jsonl",
                 "client-candidate/server/game/world/data/cognitivecraft/recipe-evidence/phases.jsonl",
                 "client-candidate/docker.log", "client-candidate/server/stdout.log",
                 "client-candidate/server/game/logs/latest.log", "client-candidate/supervisor.jsonl",
                 "client-candidate/withdrawn.json", "d-regression/exit.json",
                 "j01-registration-regression/gametest/exit.json"):
        key = prefix + name
        if key not in members:
            continue
        text = archive.read(key).decode(errors="replace")
        lines = text.splitlines()
        if name == "gametest/stdout.log":
            lines = [line for line in lines if not re.search(r"INFO\]: \[[+_X]+\]", line)]
        if name.endswith("events.jsonl"):
            lines = [line for line in lines if 'Logistics' in line or 'Citizen unavailable' in line]
        if name.endswith(("jobs.jsonl", "state.jsonl", "leases.jsonl")):
            compact = []
            for line in lines:
                row = json.loads(line)
                compact.append({key: row[key] for key in ("kind","id","world","state","reason","resource","owner","revision","generation","expires","granted","usage","cancellationOutcome") if key in row} |
                               {"native_attempts": [{k: a.get(k) for k in ("id","worker","effects","uncertain","usage","terminal")}
                                                     for a in row.get("attempts",[])]})
            lines = [json.dumps(row,separators=(",",":")) for row in compact]
        if name.endswith("supervisor.jsonl"):
            lines = [line for line in lines if any(tag in line for tag in ('"kind": "command"', '"kind": "fixture-setup"', 'status'))]
        if name.endswith("withdrawn.json"):
            evidence = json.loads(text)
            print("Client withdrawal vector:", evidence.get("counts"))
            continue
        print("\n -- " + name + " --")
        for line in lines[-95:]:
            print(line[:900])
print("This report is diagnosis of archived evidence from the failed run.")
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
sha256sum fabric/build/libs/ai-villages-0.1.0.jar > "$J02_ROOT/release.sha256"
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
if [ "$stage_result" -ne 0 ]; then exit "$stage_result"; fi
python3 e2e/joint_cd/verify.py --stage J02 --root "$J02_ROOT" --source "$GITHUB_SHA" \
  --tree "$(git rev-parse 'HEAD^{tree}')" --jar fabric/build/libs/ai-villages-0.1.0.jar \
  --docs-root "$J00_DOCS" --output "$J02_ROOT/qualified.json"
