#!/usr/bin/env bash
set -euo pipefail
mkdir -p "$J04_ROOT"
cc_j04_mode=$(python3 -c 'import json; print(json.load(open("e2e/joint_cd/verification-request.json"))["purpose"])')
if [ "$cc_j04_mode" = "recover-run-46934641818-archive" ]; then
  cc_previous_artifact=$(mktemp)
  trap 'rm -f "$cc_previous_artifact"' EXIT
  gh api repos/senavirathne/CognitiveCraft-public/actions/artifacts/15639467156/zip > "$cc_previous_artifact"
  python3 - "$cc_previous_artifact" "$J04_ROOT" <<'PY'
import hashlib
import json
import sys
from pathlib import Path
from zipfile import ZipFile

archive, evidence = map(Path, sys.argv[1:])
expected = "d8c0acc711f2adfc7eb569f2257ad55c81573e7900b11d8f5a721472ca4e85de"
with archive.open("rb") as stream:
    assert hashlib.file_digest(stream, "sha256").hexdigest() == expected
with ZipFile(archive) as original:
    identity = json.loads(original.read(str(evidence / "identity.json")))
    assert identity["source_sha"] == "02f962c03c5db9f26f8fac09fedc8e9facaf0b3d"
    assert identity["tree_sha"] == "4bccfb6bd96fd7674a02b2e71ed91a849adb2cb9"
    assert identity["workflow_run"] == 46934641818 and identity["attempt"] == 1
    assert str(evidence / "qualified.json") not in original.namelist()
    prefixes = (str(evidence) + "/", "build/e2e-driver/", "build/e2e-sdk/", "build/joint-cd-",
                "build/parallel-d-native/", "core/build/classes/java/main/", "fabric/build/")
    assert all(name.startswith(prefixes) for name in original.namelist())
    original.extractall()
report = {"qualification": "ARCHIVE_RECOVERY_ONLY", "original_artifact": 15639467156,
          "original_archive_sha256": expected, "original_identity": identity}
(evidence / "archive-recovery.json").write_text(json.dumps(report, indent=2) + "\n")
print(json.dumps(report))
PY
  exit 0
fi
python3 - <<'PY' | tee "$J04_ROOT/request.log"
from pathlib import Path
import json
import subprocess
request = json.loads(Path("e2e/joint_cd/verification-request.json").read_bytes())
assert request["stage"] == "J04" and request["purpose"] in {
    "courier-participant-save-review", "conversation-courier-review", "full-conversation"
}
if request["purpose"] == "full-conversation":
    proof = json.loads(Path("e2e/joint_cd/j04-docs-snapshot.json").read_bytes())
    assert request["docs_sha"] == proof["commit"]["sha"]
plan = json.loads(Path("e2e/joint_cd/j04-plan.json").read_bytes())
assert [story["id"] for story in plan["stories"]] == [f"S{i:02}" for i in range(1, 21)]
pin = "da7779eff7616212495fcc3b8475adfdcdb51933"
assert subprocess.check_output(["git","rev-parse",pin+"^{tree}"]).decode().strip() == "cd3c97016647b0cc9ca7d2f900524947cea614d5"
subprocess.run(["git","merge-base","--is-ancestor",pin,"HEAD"],check=True)
for name in ("logistics_saved_client.py", "review_courier_saves.py", "full_conversation_client.py",
             "run_j04.py", "verify_j04.py"):
    path = Path("e2e/joint_cd") / name
    compile(path.read_bytes(), str(path), "exec")
print(json.dumps(request))
PY
python3 e2e/joint_cd/prerequisites.py --stage J04 --require-qualified-a10-i00-c08-d11 | tee "$J04_ROOT/prerequisites.log"
python3 e2e/joint_cd/contracts/verify_contract.py --contract e2e/joint_cd/contracts | tee "$J04_ROOT/contracts.log"
cc_j04_init=()
cc_j04_tasks=()
if [ "$cc_j04_mode" = "full-conversation" ]; then
  python3 e2e/joint_cd/docs_check.py --stage J04 --docs-root "$J00_DOCS" --materialize | tee "$J04_ROOT/docs-input.log"
  python3 e2e/joint_cd/ownership.py --stage J04 --docs-root "$J00_DOCS" | tee "$J04_ROOT/pre-build-audit.log"
  cc_j04_init=(-I e2e/parallel_d/native/fixture.init.gradle -I e2e/joint_cd/native/fixture.init.gradle
    -I e2e/joint_cd/native/j02/fixture.init.gradle -I e2e/joint_cd/native/j03/fixture.init.gradle
    -I e2e/joint_cd/native/j04/fixture.init.gradle)
  cc_j04_tasks=(:fabric:parallelDNativeJar :fabric:jointCdNativeJar :fabric:jointCdLogisticsNativeJar
    :fabric:jointCdAssistanceNativeJar :fabric:jointCdConversationNativeJar)
fi
build_result=0
bash gradlew --no-daemon --stacktrace --no-build-cache "${cc_j04_init[@]}" \
  :core:test :providers:test :fabric:test :fabric:build :fabric:gameTestJar "${cc_j04_tasks[@]}" \
  2>&1 | tee "$J04_ROOT/gradle.log" || build_result=$?
for cc_module in core providers fabric; do
  mkdir -p "$J04_ROOT/module-xml/$cc_module"
  if compgen -G "$cc_module/build/test-results/test/TEST-*.xml" > /dev/null; then
    cp "$cc_module/build/test-results/test"/TEST-*.xml "$J04_ROOT/module-xml/$cc_module/"
    cp -a "$cc_module/build/test-results/test/binary" "$J04_ROOT/module-xml/$cc_module/"
  fi
done
if [ "$build_result" -ne 0 ]; then exit "$build_result"; fi
sha256sum fabric/build/libs/ai-villages-0.1.0.jar | tee "$J04_ROOT/release.sha256"
python3 -m unittest discover -s e2e/joint_cd -p 'test_*.py' -v 2>&1 | tee "$J04_ROOT/python.log"
python3 e2e/runtime.py prepare 2>&1 | tee "$J04_ROOT/sdk-prepare.log"
python3 e2e/runtime.py compile 2>&1 | tee "$J04_ROOT/driver-compile.log"
cc_base_image=$(python3 -c 'import json; print(json.load(open("e2e/joint_cd/stage-plan.json"))["frozen_native_image"])')
docker pull "$cc_base_image"
docker tag "$cc_base_image" eclipse-temurin:25-jdk-noble
docker image inspect "$cc_base_image" > "$J04_ROOT/base-image.json"
docker build --build-arg E2E_UID="$(id -u)" --build-arg E2E_GID="$(id -g)" \
  -f e2e/Dockerfile -t cognitivecraft-e2e:java25 . 2>&1 | tee "$J04_ROOT/runtime-build.log"
docker image inspect cognitivecraft-e2e:java25 > "$J04_ROOT/runtime-image.json"
export CC_J00_RUNTIME_IMAGE_ID
CC_J00_RUNTIME_IMAGE_ID=$(docker image inspect --format '{{.Id}}' cognitivecraft-e2e:java25)
if [ "$cc_j04_mode" = "full-conversation" ]; then
  cc_j04_regressions=$(realpath "$J04_ROOT")
  mkdir -p "$cc_j04_regressions/regressions/j02-regression"
  (
    cd e2e/parallel_d
    CC_D_ACL_EVIDENCE="$cc_j04_regressions/regressions/j02-regression/d03-acl" \
    CC_D_RESOLUTION_EVIDENCE="$cc_j04_regressions/regressions/j02-regression/d04-resolution" \
      python3 -m unittest -v test_acl_sequences test_resolution_order
  ) 2>&1 | tee "$J04_ROOT/regressions/j02-regression/d-storage-policy-regressions.log"
  gh api repos/senavirathne/CognitiveCraft-public/actions/artifacts/15521914681/zip > build/e2e/joint-cd/j03-package.zip
  gh api repos/senavirathne/CognitiveCraft-public/actions/artifacts/15454556723/zip > build/e2e/joint-cd/j02-package.zip
  gh api repos/senavirathne/CognitiveCraft-public/actions/artifacts/15315781746/zip > build/e2e/joint-cd/i00-method-seed.zip
  cc_j04_collection=0
  python3 e2e/joint_cd/stage.py run --stage J04 --built --root "$J04_ROOT" \
    2>&1 | tee "$J04_ROOT/stage.log" || cc_j04_collection=$?
  python3 e2e/joint_cd/docs_check.py --stage J04 --docs-root "$J00_DOCS" | tee "$J04_ROOT/docs-final.log"
  python3 e2e/joint_cd/ownership.py --stage J04 --docs-root "$J00_DOCS" \
    --jar fabric/build/libs/ai-villages-0.1.0.jar | tee "$J04_ROOT/post-build-audit.log"
  sha256sum --check "$J04_ROOT/release.sha256"
  if [ "$cc_j04_collection" -ne 0 ]; then exit "$cc_j04_collection"; fi
  python3 e2e/joint_cd/verify.py --stage J04 --root "$J04_ROOT" --source "$GITHUB_SHA" \
    --tree "$(git rev-parse 'HEAD^{tree}')" --jar fabric/build/libs/ai-villages-0.1.0.jar \
    --docs-root "$J00_DOCS" --output "$J04_ROOT/qualified.json"
  sha256sum "$J04_ROOT/qualified.json"
  exit 0
fi
cc_courier_args=()
if [ "$cc_j04_mode" = "conversation-courier-review" ]; then cc_courier_args=(--conversation); fi
python3 e2e/joint_cd/logistics_saved_client.py --root "$J04_ROOT/courier" "${cc_courier_args[@]}" 2>&1 | tee "$J04_ROOT/client-run.log"
python3 e2e/joint_cd/review_courier_saves.py "$J04_ROOT"
sha256sum --check "$J04_ROOT/release.sha256"
