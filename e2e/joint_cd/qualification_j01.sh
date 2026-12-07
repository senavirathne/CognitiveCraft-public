#!/usr/bin/env bash
set -euo pipefail
mkdir -p "$J01_ROOT"
python3 - <<'PY' | tee "$J01_ROOT/request.log"
import json
from pathlib import Path
request = json.loads(Path("e2e/joint_cd/verification-request.json").read_bytes())
snapshot = json.loads(Path("e2e/joint_cd/j01-docs-snapshot.json").read_bytes())
assert request["stage"] == "J01" and request["purpose"] == "coordinate-free-storage-registration"
assert request["docs_sha"] == snapshot["commit"]["sha"]
print(json.dumps(request))
PY
python3 e2e/joint_cd/prerequisites.py --stage J01 --require-qualified-a10-i00-c08-d11 | tee "$J01_ROOT/prerequisites.log"
python3 e2e/joint_cd/docs_check.py --stage J01 --docs-root "$J00_DOCS" --materialize | tee "$J01_ROOT/docs-input.log"
python3 e2e/joint_cd/ownership.py --stage J01 --docs-root "$J00_DOCS" | tee "$J01_ROOT/pre-build-audit.log"
bash gradlew --no-daemon --stacktrace --no-build-cache   -I e2e/parallel_d/native/fixture.init.gradle -I e2e/joint_cd/native/fixture.init.gradle   :core:test :providers:test :fabric:test :fabric:build :fabric:gameTestJar :fabric:parallelDNativeJar :fabric:jointCdNativeJar   2>&1 | tee "$J01_ROOT/gradle.log"
for cc_module in core providers fabric; do
  mkdir -p "$J01_ROOT/module-xml/$cc_module"
  cp "$cc_module/build/test-results/test"/TEST-*.xml "$J01_ROOT/module-xml/$cc_module/"
  cp -a "$cc_module/build/test-results/test/binary" "$J01_ROOT/module-xml/$cc_module/"
done
sha256sum fabric/build/libs/ai-villages-0.1.0.jar > "$J01_ROOT/release.sha256"
python3 e2e/runtime.py prepare 2>&1 | tee "$J01_ROOT/sdk-prepare.log"
python3 e2e/runtime.py compile 2>&1 | tee "$J01_ROOT/driver-compile.log"
cc_evidence_root=$(realpath "$J01_ROOT")
(
    cd e2e/parallel_d
    CC_D_ACL_EVIDENCE="$cc_evidence_root/d03-acl" CC_D_RESOLUTION_EVIDENCE="$cc_evidence_root/d04-resolution" \
      python3 -m unittest -v test_acl_sequences test_resolution_order
) 2>&1 | tee "$J01_ROOT/d-storage-policy-regressions.log"
cc_base_image=$(python3 -c 'import json; print(json.load(open("e2e/joint_cd/stage-plan.json"))["frozen_native_image"])')
python3 e2e/fetch.py pull "$cc_base_image"
docker tag "$cc_base_image" eclipse-temurin:25-jdk-noble
docker image inspect "$cc_base_image" > "$J01_ROOT/base-image.json"
docker build --build-arg E2E_UID="$(id -u)" --build-arg E2E_GID="$(id -g)"   -f e2e/Dockerfile -t cognitivecraft-e2e:java25 . | tee "$J01_ROOT/runtime-build.log"
docker image inspect cognitivecraft-e2e:java25 > "$J01_ROOT/runtime-image.json"
export CC_J00_RUNTIME_IMAGE_ID
CC_J00_RUNTIME_IMAGE_ID=$(docker image inspect --format '{{.Id}}' cognitivecraft-e2e:java25)
gh api repos/senavirathne/CognitiveCraft-public/actions/artifacts/15350134480/zip > build/e2e/joint-cd/j00-package.zip
python3 e2e/joint_cd/stage.py run --stage J01 --built --root "$J01_ROOT" 2>&1 | tee "$J01_ROOT/stage.log"
python3 e2e/joint_cd/docs_check.py --stage J01 --docs-root "$J00_DOCS" | tee "$J01_ROOT/docs-final.log"
python3 e2e/joint_cd/ownership.py --stage J01 --docs-root "$J00_DOCS"   --jar fabric/build/libs/ai-villages-0.1.0.jar | tee "$J01_ROOT/post-build-audit.log"
sha256sum --check "$J01_ROOT/release.sha256"
python3 e2e/joint_cd/verify.py --stage J01 --root "$J01_ROOT" --source "$GITHUB_SHA"   --tree "$(git rev-parse 'HEAD^{tree}')" --jar fabric/build/libs/ai-villages-0.1.0.jar   --docs-root "$J00_DOCS" --output "$J01_ROOT/qualified.json"
