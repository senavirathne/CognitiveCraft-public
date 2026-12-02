#!/usr/bin/env bash
set -euo pipefail
mkdir -p "$J04_ROOT"
python3 - <<'PY' | tee "$J04_ROOT/request.log"
from pathlib import Path
import json
import subprocess
request = json.loads(Path("e2e/joint_cd/verification-request.json").read_bytes())
assert request["stage"] == "J04" and request["purpose"] in {
    "courier-participant-save-review", "conversation-courier-review"
}
plan = json.loads(Path("e2e/joint_cd/j04-plan.json").read_bytes())
assert [story["id"] for story in plan["stories"]] == [f"S{i:02}" for i in range(1, 21)]
pin = "da7779eff7616212495fcc3b8475adfdcdb51933"
assert subprocess.check_output(["git","rev-parse",pin+"^{tree}"]).decode().strip() == "cd3c97016647b0cc9ca7d2f900524947cea614d5"
subprocess.run(["git","merge-base","--is-ancestor",pin,"HEAD"],check=True)
for name in ("logistics_saved_client.py", "review_courier_saves.py"):
    path = Path("e2e/joint_cd") / name
    compile(path.read_bytes(), str(path), "exec")
print(json.dumps(request))
PY
python3 e2e/joint_cd/prerequisites.py --stage J03 --require-qualified-a10-i00-c08-d11 | tee "$J04_ROOT/prerequisites.log"
python3 e2e/joint_cd/contracts/verify_contract.py --contract e2e/joint_cd/contracts | tee "$J04_ROOT/contracts.log"
build_result=0
bash gradlew --no-daemon --stacktrace --no-build-cache :core:test :providers:test :fabric:test :fabric:build :fabric:gameTestJar 2>&1 | tee "$J04_ROOT/gradle.log" || build_result=$?
for cc_module in core providers fabric; do
  mkdir -p "$J04_ROOT/module-xml/$cc_module"
  if compgen -G "$cc_module/build/test-results/test/TEST-*.xml" > /dev/null; then
    cp "$cc_module/build/test-results/test"/TEST-*.xml "$J04_ROOT/module-xml/$cc_module/"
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
cc_courier_mode=$(python3 -c 'import json; print(json.load(open("e2e/joint_cd/verification-request.json"))["purpose"])')
cc_courier_args=()
if [ "$cc_courier_mode" = "conversation-courier-review" ]; then cc_courier_args=(--conversation); fi
python3 e2e/joint_cd/logistics_saved_client.py --root "$J04_ROOT/courier" "${cc_courier_args[@]}" 2>&1 | tee "$J04_ROOT/client-run.log"
python3 e2e/joint_cd/review_courier_saves.py "$J04_ROOT"
sha256sum --check "$J04_ROOT/release.sha256"
