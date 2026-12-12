#!/usr/bin/env python3
"""Reconcile C/D tree ownership with immutable I00 runtime and workflow bytes."""
import argparse
import os
from pathlib import Path
import re
import subprocess
from zipfile import ZipFile

from prerequisites import CI, CONTRACT, HERE, LOCK, ROOT, digest, git, read, require, text, validate, validate_j01, validate_j02, validate_j03, validate_j04, validate_j05, validate_j06

COMPONENT_PATHS = {
    "C08": (
        r"core/src/(main|test)/java/dev/aivillages/core/kernel/interaction/",
        r"providers/src/(main|test)/java/dev/aivillages/providers/interaction/",
        r"e2e/parallel_c/",
        r"\.github/workflows/parallel-c-[^/]+\.yml$",
    ),
    "D11": (
        r"core/src/(main|test)/java/dev/aivillages/core/kernel/(storage|logistics)/",
        r"fabric/src/(main|test)/java/dev/aivillages/fabric/(storage|logistics)/",
        r"e2e/parallel_d/",
        r"\.github/workflows/parallel-d-[^/]+\.yml$",
    ),
}
J00_TEST = "fabric/src/test/java/dev/aivillages/fabric/joint/CombinedCompilationTest.java"
WORKFLOW = ".github/workflows/joint-cd-qualification.yml"
KERNEL = "core/src/main/java/dev/aivillages/core/kernel/"
FABRIC = "fabric/src/main/java/dev/aivillages/fabric/"
J04_COMPOSITION = {
    *(KERNEL + name + ".java" for name in (
        "JobLifecycleStore", "LanguageRequests", "LogisticsInvocation", "LogisticsRuntimeAdapter",
        "interaction/IntentParser", "interaction/InteractionRouting", "runtime/activity/ActivityCodec",
        "runtime/activity/ActivityPayload", "storage/contract/StorageCodec")),
    *(FABRIC + name + ".java" for name in (
        "FabricActivityRecipeEffects", "FabricConversation", "FabricLogisticsRuntime", "FabricLogisticsSavedEvidence",
        "FabricProductionActivities", "FabricRecipeParticipants", "KernelCommands", "KernelSession",
        "storage/StorageIncarnationAdapter", "storage/StorageRegistration")),
    "core/src/test/java/dev/aivillages/core/kernel/LogisticsRuntimeAdapterTest.java",
    "core/src/test/java/dev/aivillages/core/kernel/interaction/InteractionRoutingTest.java",
}
J05_COMPOSITION = {
    *(FABRIC + name + ".java" for name in (
        "NativeCutPoints", "FabricLogisticsRuntime", "FabricPlayerAssistance", "storage/StorageRegistration")),
    "fabric/src/test/java/dev/aivillages/fabric/NativeCutPointsTest.java",
    KERNEL + "LogisticsRuntimeAdapter.java",
    "core/src/test/java/dev/aivillages/core/kernel/LogisticsRuntimeAdapterTest.java",
}
# J06 lets the unchanged owner gates rerun on the joint branch; the user approved this cross-owner amendment.
J06_OWNER_AMENDMENT = {
    "e2e/parallel_i00/identity.py", "e2e/parallel_i00/gameplay.py", "e2e/parallel_i00/adversarial.py",
    "e2e/parallel_b/guards.py", "e2e/parallel_a/activity_connected.py", "e2e/parallel_a/lifecycle_connected.py",
    "e2e/parallel_c/ownership.py", "e2e/parallel_d/ownership.py",
    # J06 CI repairs: pass GITHUB_REF to C/D containers, build llama.cpp without the remote UI,
    # and re-pin A's regenerated three-admission seed.
    "e2e/parallel_c/ci_host.py", "e2e/parallel_d/compose.yml", "e2e/parallel_c/ci/ModelDockerfile",
    "e2e/parallel_a/recovery_seed.py", "e2e/parallel_i00/pinned_fixture.py", ".github/workflows/joint-cd-seed.yml",
    # J06 movement fixes: A's travel meter ignores jump height; D's route waits for an airborne citizen to land.
    FABRIC + "MovementTravel.java", FABRIC + "FabricGatewayWorld.java",
    FABRIC + "logistics/MinecraftNavigationAdapter.java",
    "fabric/src/test/java/dev/aivillages/fabric/MovementTravelTest.java",
    "fabric/src/test/java/dev/aivillages/fabric/logistics/MinecraftNavigationAdapterTest.java",
    # J06 attempt-4 repair: A's legacy farm approach also waits for an airborne villager to land.
    FABRIC + "FarmPort.java", "fabric/src/test/java/dev/aivillages/fabric/FarmPortPathTest.java",
    # J06 joint-scoped owner checks: C's unit registry and D's release descriptors on the joint candidate.
    "e2e/parallel_c/verify.py", "e2e/parallel_d/packaging.py",
    # J06 attempt-4 repair: the shared model pull resumes after a compose timeout.
    "e2e/suite.py", "e2e/test_model_pull.py",
    # J06 attempt-5 repairs: D's follow STOP waits for a live chase; D's reload fixture persists its marker edit.
    "e2e/parallel_d/client_campaign.py", "e2e/parallel_d/native/storage/DStorageTopologyReloadGameTests.java",
    # J06 attempt-7 production fix (user-approved): citizens keep still between a live job's runs and never trample farmland.
    "core/src/main/java/dev/aivillages/core/kernel/CitizenOccupation.java",
    "core/src/test/java/dev/aivillages/core/kernel/CitizenOccupationTest.java",
    FABRIC + "AiVillages.java", FABRIC + "KernelSession.java", FABRIC + "mixin/VillagerMixin.java",
    FABRIC + "mixin/FarmlandTrampleMixin.java", "fabric/src/main/resources/ai-villages.mixins.json",
    # J06 attempt-7: storage admission retries a scan invalidated by world opening instead of going read-only.
    FABRIC + "storage/StorageRegistration.java",
    "fabric/src/test/java/dev/aivillages/fabric/storage/StorageAdmissionTest.java",
    # J06 attempt-9 (user-approved): log approaches prefer the ground, so a held citizen never stands on its next log.
    FABRIC + "FabricGatewayWorld.java", "fabric/src/gameTest/java/dev/aivillages/fabric/VerticalLogGameTests.java",
    # J06 attempt-10 (user-approved): production steps are quoted from the work site and the walk to it is charged once.
    "core/src/main/java/dev/aivillages/core/kernel/production/planning/PlanningModel.java",
    "core/src/main/java/dev/aivillages/core/kernel/production/planning/StaticProductionPlanner.java",
    "core/src/main/java/dev/aivillages/core/kernel/production/planning/PlanningCoordinator.java",
    "core/src/main/java/dev/aivillages/core/kernel/runtime/activity/ProductionActivityPlanner.java",
    "core/src/main/java/dev/aivillages/core/kernel/interaction/PlanningExplanationAdapter.java",
    "core/src/main/java/dev/aivillages/core/kernel/interaction/AssistanceRuntimeAdapter.java",
    "core/src/test/java/dev/aivillages/core/kernel/production/planning/PlannerFixtures.java",
    "core/src/test/java/dev/aivillages/core/kernel/production/planning/WorkSiteApproachTest.java",
    FABRIC + "FabricProductionActivities.java", FABRIC + "FabricProductionTravel.java",
    "fabric/src/test/java/dev/aivillages/fabric/FabricProductionTravelTest.java",
    # J06 attempt-11: a held citizen standing on its approved table site does not obstruct planning; the placement move steps it off.
    FABRIC + "FabricTablePlacement.java", "fabric/src/gameTest/java/dev/aivillages/fabric/WorldPlacementGameTests.java",
    # J06 attempt-12 (user-approved): recipe and placement quotes are calibrated to measured native work
    # (FabricProductionTravel, FabricProductionActivities and FabricProductionTravelTest, listed above).
    # J06 tick-cost refinement (user-approved): a stored skill version is assessed once per catalog and runtime revision.
    "core/src/main/java/dev/aivillages/core/kernel/VersionedSkillRepository.java",
    # The cache test first landed in ArtifactCompatibilityTest, whose pinned case count it broke; it now has its own class.
    "core/src/test/java/dev/aivillages/core/kernel/ArtifactCompatibilityTest.java",
    "core/src/test/java/dev/aivillages/core/kernel/ResolvedViewCacheTest.java",
    # A job publication skips the job-local checks of job instances that already passed validation.
    "core/src/main/java/dev/aivillages/core/kernel/JobLifecycleStore.java",
    "core/src/test/java/dev/aivillages/core/kernel/ActivityRuntimeTest.java",
    # J06 attempt-13: a move that arrives on exactly its travel allowance confirms arrival on a motionless poll.
    "core/src/main/java/dev/aivillages/core/kernel/SurvivalGateway.java",
    "core/src/test/java/dev/aivillages/core/kernel/OakLogGatewayTest.java",
    "core/src/test/java/dev/aivillages/core/kernel/OakLogTestSupport.java",
    # J06 attempt-15: a native trace names the rule that ended a follow (J05-ADV-14/15 inconclusives).
    "fabric/src/main/java/dev/aivillages/fabric/logistics/FollowObservationAdapter.java",
    # J06 attempt-16: follow proposals stand on their floor's height, not an interpolated one.
    "fabric/src/gameTest/java/dev/aivillages/fabric/FollowRouteGameTests.java",
    "fabric/src/gameTest/resources/fabric.mod.json",
    # J06 attempt-16: D's console handoff waits through a partially written acknowledgement.
    "e2e/parallel_d/client_runner.py",
    "e2e/joint_cd/test_d_console_handoff.py",
    # J06 attempt-16 lifecycle refinement: a just-settled job stays hot before the archive may take it.
    "core/src/main/java/dev/aivillages/core/kernel/RecentSettlements.java",
    "core/src/test/java/dev/aivillages/core/kernel/RecentSettlementsTest.java",
    "fabric/src/main/java/dev/aivillages/fabric/KernelSession.java",
    # J06 failure analysis class 1: tick and capture gates judge server-thread CPU time; wall time keeps a stall bound.
    "e2e/parallel_a/timing_gate.py",
    "e2e/parallel_a/deposit_fixture.py",
    "e2e/parallel_a/deposits.py",
    "e2e/parallel_a/freeze_early_review.py",
    "e2e/parallel_a/freeze_storage_review.py",
    "e2e/parallel_a/java/dev/aivillages/fabric/RuntimeADepositTiming.java",
    "e2e/parallel_a/java/dev/aivillages/fabric/RuntimeAObserver.java",
    "e2e/parallel_a/jobs.py",
    "e2e/parallel_a/persistence.py",
    "e2e/parallel_a/recovery_controls.py",
    "e2e/parallel_a/review_recovery_current.py",
    "e2e/parallel_a/test_deposit_fixture.py",
    "e2e/parallel_i00/endurance_review.py",
    "e2e/parallel_i00/java/dev/aivillages/fabric/RuntimeI00EnduranceMeter.java",
    # J06 failure analysis class 3: one writer per evidence file; whole-file state is replaced atomically.
    "e2e/observer/java/dev/aivillages/fabric/E2EObserver.java",
    "e2e/parallel_a/prepare.py",
    "e2e/launch.py",
    # J06 failure analysis class 2: a reconciliation names the rule that decided it.
    "core/src/main/java/dev/aivillages/core/kernel/runtime/evidence/DepositEvidenceStore.java",
    "core/src/main/java/dev/aivillages/core/kernel/runtime/evidence/NativeDeposit.java",
    "core/src/main/java/dev/aivillages/core/kernel/runtime/evidence/NativeJoinedDeposit.java",
    "core/src/test/java/dev/aivillages/core/kernel/runtime/evidence/NativeJoinedDepositTest.java",
    "e2e/parallel_a/java/dev/aivillages/fabric/RuntimeADepositProbe.java",
    "e2e/parallel_a/java/dev/aivillages/fabric/RuntimeAHarvestProbe.java",
    # Class 2: a server tick past 5 s logs the server thread's stack; a failed logistics stop logs its native rule.
    "fabric/src/main/java/dev/aivillages/fabric/AiVillages.java",
    "fabric/src/main/java/dev/aivillages/fabric/FabricLogisticsRuntime.java",
    "fabric/src/main/java/dev/aivillages/fabric/TickStallWatch.java",
    "fabric/src/main/java/dev/aivillages/fabric/TickWatchdog.java",
    "fabric/src/test/java/dev/aivillages/fabric/TickStallWatchTest.java",
    # Class 6: storage admission waits out world opening within a window instead of a retry count.
    "fabric/src/main/java/dev/aivillages/fabric/storage/StorageRegistration.java",
    # Class 7: container image pulls retry with backoff through one helper.
    "e2e/fetch.py",
    "e2e/parallel_a/freeze_runtime.py",
    "e2e/parallel_i00/endurance.py",
    # Class 2: harvest and pickup reconciliations name their rule too.
    "core/src/main/java/dev/aivillages/core/kernel/runtime/evidence/HarvestEvidenceStore.java",
    "core/src/main/java/dev/aivillages/core/kernel/runtime/evidence/NativeHarvest.java",
    "core/src/main/java/dev/aivillages/core/kernel/runtime/evidence/NativePickup.java",
    "core/src/main/java/dev/aivillages/core/kernel/runtime/evidence/PickupEvidenceStore.java",
    "core/src/test/java/dev/aivillages/core/kernel/runtime/evidence/NativeHarvestTest.java",
    "core/src/test/java/dev/aivillages/core/kernel/runtime/evidence/NativePickupTest.java",
}
J01_COMPOSITION = {
    "core/src/main/java/dev/aivillages/core/kernel/WorldRetentionManager.java",
    "fabric/src/main/java/dev/aivillages/fabric/KernelCommands.java",
    "fabric/src/main/java/dev/aivillages/fabric/KernelSession.java",
    "fabric/src/main/resources/fabric.mod.json",
    "fabric/src/main/resources/ai-villages-storage.mixins.json",
    "e2e/parallel_d/native_runner.py",
    WORKFLOW,
}
J01_STORAGE = (
    "fabric/src/main/java/dev/aivillages/fabric/storage/",
    "fabric/src/test/java/dev/aivillages/fabric/storage/",
    "core/src/main/java/dev/aivillages/core/kernel/storage/",
)

J02_OWNED_FILES = {
    ".github/workflows/joint-cd-qualification.yml",
    "core/src/main/java/dev/aivillages/core/kernel/Contracts.java",
    "core/src/main/java/dev/aivillages/core/kernel/GatewayPrimitives.java",
    "core/src/main/java/dev/aivillages/core/kernel/JobJournal.java",
    "core/src/main/java/dev/aivillages/core/kernel/JobLeaseOwners.java",
    "core/src/main/java/dev/aivillages/core/kernel/JobLifecycleStore.java",
    "core/src/main/java/dev/aivillages/core/kernel/LogisticsInvocation.java",
    "core/src/main/java/dev/aivillages/core/kernel/LogisticsRuntimeAdapter.java",
    "core/src/main/java/dev/aivillages/core/kernel/RequestCodec.java",
    "core/src/main/java/dev/aivillages/core/kernel/RequestValidator.java",
    "core/src/main/java/dev/aivillages/core/kernel/WorkerDispatcher.java",
    "core/src/test/java/dev/aivillages/core/kernel/LogisticsRuntimeAdapterTest.java",
    "e2e/joint_cd/docs_check.py",
    "e2e/joint_cd/j02-docs-snapshot.json",
    "e2e/joint_cd/j02-plan.json",
    "e2e/joint_cd/j02-predecessor.json",
    "e2e/joint_cd/logistics_owner_client.py",
    "e2e/joint_cd/native/j02/compose.yml",
    "e2e/joint_cd/native/j02/fixture.init.gradle",
    "e2e/joint_cd/native/j02/java/dev/aivillages/fabric/IntegratedLogisticsGameTests.java",
    "e2e/joint_cd/native/j02/resources/fabric.mod.json",
    "e2e/joint_cd/native/j02/resources/data/cognitivecraft_j02_tests/gametest/structure/logistics.snbt",
    "e2e/joint_cd/ownership.py",
    "e2e/joint_cd/prerequisites.py",
    "e2e/joint_cd/qualification_j02.sh",
    "e2e/joint_cd/run_j02.py",
    "e2e/joint_cd/source-paths.json",
    "e2e/joint_cd/stage.py",
    "e2e/joint_cd/verification-request.json",
    "e2e/joint_cd/verify.py",
    "e2e/joint_cd/verify_j02.py",
    "fabric/src/main/java/dev/aivillages/fabric/FabricLogisticsRuntime.java",
    "fabric/src/main/java/dev/aivillages/fabric/FabricRecipeParticipants.java",
    "fabric/src/main/java/dev/aivillages/fabric/GatewayControl.java",
    "fabric/src/main/java/dev/aivillages/fabric/KernelCommands.java",
    "fabric/src/main/java/dev/aivillages/fabric/KernelSession.java",
    "fabric/src/main/java/dev/aivillages/fabric/logistics/FollowObservationAdapter.java",
    "fabric/src/main/java/dev/aivillages/fabric/logistics/MinecraftNavigationAdapter.java",
    "fabric/src/main/java/dev/aivillages/fabric/storage/StorageRegistration.java",
}


J03_COMPOSITION = {
    "core/src/main/java/dev/aivillages/core/kernel/Jobs.java",
    "core/src/main/java/dev/aivillages/core/kernel/JobCodec.java",
    "core/src/main/java/dev/aivillages/core/kernel/JobJournal.java",
    "core/src/main/java/dev/aivillages/core/kernel/JobLifecycleStore.java",
    "core/src/main/java/dev/aivillages/core/kernel/runtime/activity/ActivityRuntime.java",
    "core/src/main/java/dev/aivillages/core/kernel/interaction/AssistanceRuntimeAdapter.java",
    "core/src/main/java/dev/aivillages/core/kernel/interaction/PlanningExplanationAdapter.java",
    "core/src/main/java/dev/aivillages/core/kernel/interaction/AssistanceFeasibility.java",
    "core/src/test/java/dev/aivillages/core/kernel/interaction/AssistanceRuntimeAdapterTest.java",
    "fabric/src/main/java/dev/aivillages/fabric/KernelSession.java",
    "fabric/src/main/java/dev/aivillages/fabric/KernelCommands.java",
    "fabric/src/main/java/dev/aivillages/fabric/FabricProductionActivities.java",
    "fabric/src/main/java/dev/aivillages/fabric/FabricPlayerAssistance.java",
    "fabric/src/main/java/dev/aivillages/fabric/FabricActivityRecipeEffects.java",
    "fabric/src/main/java/dev/aivillages/fabric/storage/StorageIncarnationAdapter.java",
    "fabric/src/main/java/dev/aivillages/fabric/storage/StorageRegistration.java",
    "fabric/src/main/java/dev/aivillages/fabric/storage/MinecraftStorageAdapter.java",
}


def tree_at(ref, root=ROOT):
    rows = git("ls-tree", "-r", "-z", ref, root=root).split(b"\0")
    result = {}
    for row in rows:
        if row:
            entry, path = row.split(b"\t", 1)
            mode, kind, sha = entry.decode("ascii").split()
            require(kind == "blob", "Unexpected tracked tree permission or entry: " + path.decode())
            result[path.decode("utf-8")] = (mode, sha)
    return result


def delta(base, head):
    return {path for path in base.keys() | head.keys() if base.get(path) != head.get(path)}


def component_delta(stage, base, current, frozen_paths):
    changed = delta(base, current)
    for path in sorted(changed - frozen_paths):
        require(path not in base and path in current
                and any(re.match(pattern, path) for pattern in COMPONENT_PATHS[stage]),
                stage + " changes a protected path: " + path)
    return changed - frozen_paths


def composed_workflow(base, current, c, d, manifest, branches):
    require(digest(base) == manifest["before_sha256"]
            and digest(c) == digest(d) == manifest["after_sha256"], "Frozen trigger delta differs.")
    previous = b"    branches-ignore: [integration/activity-runtime-production]\n"
    require(current.count(previous) == 1 and b"  push:\n" + previous in current,
            "Unknown I00 workflow push exclusion.")
    updated = b"    branches-ignore:\n" + b"".join(
        b"      - '" + branch.encode() + b"'\n" for branch in ["integration/activity-runtime-production", *branches])
    return current.replace(previous, updated)


def release_check(jar, stage="J00"):
    with ZipFile(jar) as package:
        names = package.namelist()
        require(len(set(names)) == len(names), "Duplicate release JAR member.")
        require({"fabric.mod.json",
                 "dev/aivillages/core/kernel/interaction/contract/InteractionCodec.class",
                 "dev/aivillages/core/kernel/storage/contract/StorageCodec.class"} <= set(names),
                "The release is missing its normal descriptor or combined components.")
        require(not any(re.search(r"(?i)(e2e|gametest|parallel[-_](c|d)|joint/CombinedCompilationTest)", name)
                        for name in names), "Test-only authority entered the release JAR.")
        require(not any("StorageRegistrationCommandTest" in name for name in names), "A registration fixture entered the release.")
        if stage in {"J01", "J02", "J03", "J04", "J05", "J06"}:
            require("ai-villages-storage.mixins.json" in names
                    and b'"ai-villages-storage.mixins.json"' in package.read("fabric.mod.json")
                    and "dev/aivillages/fabric/storage/StorageRegistration.class" in names,
                    "The release does not install the production storage composition.")
        if stage in {"J02", "J03", "J04", "J05", "J06"}:
            require({"dev/aivillages/fabric/FabricLogisticsRuntime.class",
                     "dev/aivillages/core/kernel/LogisticsRuntimeAdapter.class"} <= set(names)
                    and not any("IntegratedLogisticsGameTests" in name or "LogisticsRuntimeAdapterTest" in name for name in names),
                    "J02 production classes missing or fixture authority entered the release.")

        if stage in {"J03", "J04", "J05", "J06"}:
            require({"dev/aivillages/fabric/FabricPlayerAssistance.class",
                     "dev/aivillages/core/kernel/interaction/AssistanceRuntimeAdapter.class"} <= set(names)
                    and not any("J03AdmittedMethodFixture" in name or "AssistanceRuntimeAdapterTest" in name for name in names),
                    "J03 production classes missing or test authority present.")
        if stage in {"J04", "J05", "J06"}:
            require("dev/aivillages/fabric/FabricConversation.class" in names
                    and not any("J04ClientFixture" in name or "InteractionRoutingTest" in name for name in names),
                    "J04 production composition missing or fixture authority present.")
        if stage in {"J05", "J06"}:
            require("dev/aivillages/fabric/NativeCutPoints.class" in names
                    and not any("IntegratedCrashBoundaryFixture" in name or "NativeCutPointsTest" in name for name in names),
                    "J05 cut extension point missing or crash fixture authority present.")
        require(package.read("fabric.mod.json") == (ROOT / "fabric/build/resources/main/fabric.mod.json").read_bytes(),
                "The packaged descriptor differs from the established build input.")
    result = subprocess.check_output(["python3", "-c",
                                     "import ownership; print(ownership.core_boundary(require_classes=True))"],
                                    cwd=ROOT / "e2e/parallel_d", text=True)
    return int(result.strip())


def audit(lock_path=LOCK, jar=None, stage="J00"):
    lock = validate(lock_path)
    sources = {stage: row["source_sha"] for stage, row in lock["required"].items()}
    baseline = tree_at(sources["B08"])
    i00 = tree_at(sources["I00"])
    base_ref = validate_j01()["source_sha"] if stage in {"J01", "J02", "J03", "J04", "J05", "J06"} else "HEAD"
    current = tree_at(base_ref)
    c08 = tree_at(sources["C08"])
    d11 = tree_at(sources["D11"])
    manifest_path = HERE / "ci-freeze/trigger-patch-manifest.json"
    require(digest(manifest_path.read_bytes()) == CI, "Incorrect CI manifest.")
    manifest = read(manifest_path)
    require(digest((HERE / "ci-freeze/minimal-push-triggers.patch").read_bytes()) == manifest["patch_sha256"],
            "The frozen trigger patch differs.")
    exceptions = {row["path"]: row for row in manifest["files"]}
    ownership = {row["path"]: row for row in lock["reviewed_conflicts"]}
    require(set(ownership) == set(exceptions) and len(ownership) == len(lock["reviewed_conflicts"]),
            "Missing or duplicate workflow resolution.")
    expected = dict(i00)
    owner_counts = {}
    for label, owner in (("C08", c08), ("D11", d11)):
        paths = component_delta(label, baseline, owner, set(exceptions))
        require(not paths & expected.keys(), label + " overlaps an existing I00 or peer path.")
        expected.update({path: owner[path] for path in paths})
        owner_counts[label] = len(paths)
    for path, entry in exceptions.items():
        before, integrated, c, d = (git("show", sources[stage] + ":" + path)
                                    for stage in ("B08", "I00", "C08", "D11"))
        resolved = composed_workflow(before, integrated, c, d, entry, manifest["branches"])
        row = ownership[path]
        require([row[k] for k in ("base_B_sha256", "I00_sha256", "C08_sha256", "D11_sha256", "resolved_sha256")]
                == [digest(value) for value in (before, integrated, c, d, resolved)], "Unrecorded resolution: " + path)
        require(git("show", base_ref + ":" + path) == resolved and current[path][0] == i00[path][0],
                "A workflow changed outside its push exclusions: " + path)
        expected[path] = current[path]
    for path in sorted(delta(expected, current)):
        require(path not in expected and (path.startswith("e2e/joint_cd/") or path in {J00_TEST, WORKFLOW}),
                "Combined candidate changed an I00 or frozen owner path: " + path)
    merge_parents = [line.split()[2:] for line in text("rev-list", "--first-parent", "--min-parents=2", "--parents",
                                                     "--reverse", sources["I00"] + "..HEAD").splitlines()]
    require(merge_parents == [[sources["C08"]], [sources["D11"]]], "Exact C08 then D11 merge ancestry is required.")
    if stage in {"J01", "J02", "J03", "J04", "J05", "J06"}:
        tip = tree_at(validate_j02()["source_sha"] if stage in {"J02", "J03", "J04", "J05", "J06"} else "HEAD")
        for path in sorted(delta(current, tip)):
            joint = path.startswith("e2e/joint_cd/") and not path.startswith((
                "e2e/joint_cd/contracts/", "e2e/joint_cd/ci-freeze/"))
            require(path in tip and tip[path][0] == current.get(path, ("100644", ""))[0]
                    and (joint or path in J01_COMPOSITION or path.startswith(J01_STORAGE)),
                    "J01 changed a protected path or file mode: " + path)
    if stage in {"J02", "J03", "J04", "J05", "J06"}:
        candidate = tree_at(validate_j03()["source_sha"] if stage in {"J03", "J04", "J05", "J06"} else "HEAD")
        for path in sorted(delta(tip, candidate)):
            require(path in J02_OWNED_FILES and path in candidate and candidate[path][0] == tip.get(path, ("100644", ""))[0],
                    "J02 changed a protected path or file mode: " + path)

    if stage in {"J03", "J04", "J05", "J06"}:
        head = tree_at(validate_j04()["source_sha"] if stage in {"J04", "J05", "J06"} else "HEAD")
        for path in sorted(delta(candidate, head)):
            joint = path.startswith("e2e/joint_cd/") and not path.startswith((
                "e2e/joint_cd/contracts/", "e2e/joint_cd/ci-freeze/"))
            require(path in head and head[path][0] == candidate.get(path, ("100644", ""))[0]
                    and (joint or path in J03_COMPOSITION or path == WORKFLOW), "J03 changed a protected path: " + path)
    if stage in {"J04", "J05", "J06"}:
        current = tree_at(validate_j05()["source_sha"] if stage in {"J05", "J06"} else "HEAD")
        for path in sorted(delta(head, current)):
            joint = path.startswith("e2e/joint_cd/") and not path.startswith((
                "e2e/joint_cd/contracts/", "e2e/joint_cd/ci-freeze/"))
            require(path in current and current[path][0] == head.get(path, ("100644", ""))[0]
                    and (joint or path in J04_COMPOSITION or path == WORKFLOW),
                    "J04 changed a protected path: " + path)
    if stage in {"J05", "J06"}:
        head, current = current, tree_at(validate_j06()["source_sha"] if stage == "J06" else "HEAD")
        for path in sorted(delta(head, current)):
            joint = path.startswith("e2e/joint_cd/") and not path.startswith((
                "e2e/joint_cd/contracts/", "e2e/joint_cd/ci-freeze/"))
            require(path in current and current[path][0] == head.get(path, ("100644", ""))[0]
                    and (joint or path in J05_COMPOSITION or path == WORKFLOW),
                    "J05 changed a protected path: " + path)
    if stage == "J06":
        # Keep the original J05..J06 boundary. EK descendants must also prove each subsequent delta.
        tip = "HEAD"
        if os.environ.get("GITHUB_REF", "").startswith("refs/heads/work/ek"):
            tip = subprocess.check_output(["python3", ROOT / "e2e/ek/lineage.py"], text=True).strip()
            require(tip == "033f8bc101c6d4d3e2ca9770a1ae60b26028e552", "Unexpected J06 handoff")
        head, current = current, tree_at(tip)
        for path in sorted(delta(head, current)):
            joint = path.startswith("e2e/joint_cd/") and not path.startswith((
                "e2e/joint_cd/contracts/", "e2e/joint_cd/ci-freeze/"))
            require(path in current and current[path][0] == head.get(path, ("100644", ""))[0]
                    and (joint or path in J06_OWNER_AMENDMENT or path == WORKFLOW),
                    "J06 changed a protected path: " + path)
    require(not text("status", "--porcelain", "--untracked-files=no"), "Tracked checkout differs from candidate.")
    for path in (ROOT / "core/src/main/java").rglob("*.java"):
        require(re.search(rb"(?m)^\s*import\s+(?:static\s+)?(?:net\.minecraft|net\.fabricmc|dev\.aivillages\.fabric)",
                          path.read_bytes()) is None, "Core has a native import: " + str(path))
    compiled = release_check(jar, stage) if jar else None
    return {"component_paths": owner_counts, "workflow_resolutions": len(exceptions), "core_classes_checked": compiled}


def main():
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("--lock", type=Path, default=LOCK)
    arguments.add_argument("--stage", choices=("J00", "J01", "J02", "J03", "J04", "J05", "J06"), required=True)
    arguments.add_argument("--docs-root", type=Path, required=True)
    arguments.add_argument("--contract-sha256", default=CONTRACT)
    arguments.add_argument("--jar", type=Path)
    args = arguments.parse_args()
    require(args.contract_sha256 == CONTRACT, "Incorrect external contract digest.")
    lock_path = LOCK if args.lock == Path("integration-lock.json") else args.lock
    print(audit(lock_path, args.jar, args.stage))
    subprocess.run(["python3", str(HERE / "contract-parity.py"), "--docs-root", str(args.docs_root)], check=True)


if __name__ == "__main__":
    main()
