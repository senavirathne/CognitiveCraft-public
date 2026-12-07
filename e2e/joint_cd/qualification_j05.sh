#!/usr/bin/env bash
# J05 command plan: one release build, the 24 witnessed save cuts, the 20 adversarial client cases,
# the affected prior-stage clients, then independent verification. Runs locally or in the single
# joint-cd qualification job. J05_ROOT and J00_DOCS name the evidence root and the docs checkout.
set -euo pipefail
: "${J05_ROOT:=build/e2e/joint-cd/J05}" "${J00_DOCS:=../CognitiveCraft-Documentation-J}"
mkdir -p "$J05_ROOT"
python3 e2e/joint_cd/prerequisites.py --stage J05 --require-qualified-a10-i00-c08-d11 | tee "$J05_ROOT/prerequisites.log"
python3 e2e/joint_cd/contracts/verify_contract.py --contract e2e/joint_cd/contracts | tee "$J05_ROOT/contracts.log"
if [ "${CC_J05_MATERIALIZE_DOCS:-false}" = "true" ]; then
  python3 e2e/joint_cd/docs_check.py --stage J05 --docs-root "$J00_DOCS" --materialize | tee "$J05_ROOT/docs-input.log"
fi
python3 e2e/joint_cd/ownership.py --stage J05 --docs-root "$J00_DOCS" | tee "$J05_ROOT/pre-build-audit.log"
build_result=0
bash gradlew --no-daemon --stacktrace --no-build-cache -I e2e/joint_cd/native/j05/fixture.init.gradle \
  :core:test :providers:test :fabric:test :fabric:build :fabric:gameTestJar :fabric:jointCdCrashNativeJar \
  2>&1 | tee "$J05_ROOT/gradle.log" || build_result=$?
for cc_module in core providers fabric; do
  mkdir -p "$J05_ROOT/module-xml/$cc_module"
  if compgen -G "$cc_module/build/test-results/test/TEST-*.xml" > /dev/null; then
    cp "$cc_module/build/test-results/test"/TEST-*.xml "$J05_ROOT/module-xml/$cc_module/"
    cp -a "$cc_module/build/test-results/test/binary" "$J05_ROOT/module-xml/$cc_module/"
  fi
done
if [ "$build_result" -ne 0 ]; then exit "$build_result"; fi
sha256sum fabric/build/libs/ai-villages-0.1.0.jar | tee "$J05_ROOT/release.sha256"
python3 -m unittest discover -s e2e/joint_cd -p 'test_*.py' -v 2>&1 | tee "$J05_ROOT/python.log"
python3 e2e/runtime.py prepare 2>&1 | tee "$J05_ROOT/sdk-prepare.log"
python3 e2e/runtime.py compile 2>&1 | tee "$J05_ROOT/driver-compile.log"
if [ "${CC_J05_REUSE_IMAGE:-false}" != "true" ]; then
  cc_base_image=$(python3 -c 'import json; print(json.load(open("e2e/joint_cd/stage-plan.json"))["frozen_native_image"])')
  python3 e2e/fetch.py pull "$cc_base_image"
  docker tag "$cc_base_image" eclipse-temurin:25-jdk-noble
  docker image inspect "$cc_base_image" > "$J05_ROOT/base-image.json"
  docker build --build-arg E2E_UID="$(id -u)" --build-arg E2E_GID="$(id -g)" \
    -f e2e/Dockerfile -t cognitivecraft-e2e:java25 . 2>&1 | tee "$J05_ROOT/runtime-build.log"
fi
docker image inspect cognitivecraft-e2e:java25 > "$J05_ROOT/runtime-image.json"
export CC_J00_RUNTIME_IMAGE_ID
CC_J00_RUNTIME_IMAGE_ID=$(docker image inspect --format '{{.Id}}' cognitivecraft-e2e:java25)
# The admitted I00 method seed and its J02 package, already verified by digest in run_j03.package.
mkdir -p build/e2e/joint-cd
[ -f build/e2e/joint-cd/j02-package.zip ] || gh api repos/senavirathne/CognitiveCraft-public/actions/artifacts/15454556723/zip > build/e2e/joint-cd/j02-package.zip
[ -f build/e2e/joint-cd/i00-method-seed.zip ] || gh api repos/senavirathne/CognitiveCraft-public/actions/artifacts/15315781746/zip > build/e2e/joint-cd/i00-method-seed.zip
cc_collection=0
python3 e2e/joint_cd/stage.py run --stage J05 --built --root "$J05_ROOT" 2>&1 | tee "$J05_ROOT/stage.log" \
  || cc_collection=$?
python3 e2e/joint_cd/oracle.py --root "$J05_ROOT" > "$J05_ROOT/oracle.json"
sha256sum --check "$J05_ROOT/release.sha256"
if [ "$cc_collection" -ne 0 ]; then exit "$cc_collection"; fi
python3 e2e/joint_cd/verify.py --stage J05 --root "$J05_ROOT" --source "$(git rev-parse HEAD)" \
  --tree "$(git rev-parse 'HEAD^{tree}')" --jar fabric/build/libs/ai-villages-0.1.0.jar \
  --docs-root "$J00_DOCS" --output "$J05_ROOT/qualified.json"
python3 e2e/joint_cd/docs_check.py --stage J05 --docs-root "$J00_DOCS" | tee "$J05_ROOT/docs-final.log"
python3 e2e/joint_cd/ownership.py --stage J05 --docs-root "$J00_DOCS" \
  --jar fabric/build/libs/ai-villages-0.1.0.jar | tee "$J05_ROOT/post-build-audit.log"
sha256sum "$J05_ROOT/qualified.json"
