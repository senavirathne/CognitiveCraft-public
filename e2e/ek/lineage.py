"""Keep J06 and each accepted EK delta separate in the cumulative owner audit."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
J06 = "033f8bc101c6d4d3e2ca9770a1ae60b26028e552"
EK00 = "eb649bd4c0517c102ba7ac74c5dcedce67d5474a"
FIRST = "1cc8d2375bdf52ba5a575814ba016eafd089c174"
BRANCH = "work/ek01-learn-procedure"
REF = "refs/heads/" + BRANCH
PREVIOUS = "338775a230385e73016d4682a35843dfcb44b79f"
PREVIOUS_TREE = "57f9e10300e90a3e71b39e5d5922eff36b6267b5"
ADDRESS_REF = "refs/heads/work/ek02-address-learned-work"
ADDRESS_TEST = "fe84dfeb236cd987a27dfef0f2beded6a237da52"
EK02 = "5ae6fda571aec5b98e2496d5ce6a105cc70144b9"
EK02_TREE = "f9c521a2b78177b9053a09ed362cb1ff9d5b4d23"
MOVEMENT_REF = "refs/heads/work/ek03-movement-owner"
MOVEMENT_TEST = "5e2fd27ae6660d2335c7f58eab944a2b70d4da07"
EK03 = "6f331ab8607403154e2eca112a95c57c67e823d9"
EK03_TREE = "cf0fadc5c45b1c55a5a88a3306169208be55efd5"
PROGRESS_REF = "refs/heads/work/ek04-progress-budget"
PROGRESS_TEST = "4813a26c9e05e8ceb61e8d969f620d74a5e58df9"
EK04 = "9020b24ab326fe117b04190c9c469b7e9bce300d"
EK04_TREE = "b22a1bed7399744bdc0d86859bbffc79c9f6ffa7"
CARRY_REF = "refs/heads/work/ek05-carry-stock"
CARRY_TEST = "c1151e34e9b79e555f94303aec8a66725f9d45f0"
EK05 = "ab5693e8250c460ce39c64f807906e90228a7b3e"
EK05_TREE = "13c96f5eaff28b13681f26906023797f5a87432f"
CRAFT_REF = "refs/heads/work/ek06-installed-recipe"
CRAFT_TEST = "45782b547ec73ae5c880e61b16e069ecd61697eb"
EK06 = "c56ee7091bed554b3f986b270acafa74758025c7"
EK06_TREE = "a17b1e439d4706a7e26a26c8a9b0ee14dd8c3f88"
HARVEST_REF = "refs/heads/work/ek07-harvest-and-collect"
HARVEST_TEST = "636c5976cd24ae652b820c22bc1f05f0e91baf1c"
CI = ".github/workflows/ci.yml"
INTEGRATION = "refs/remotes/origin/integration/ek-executable-knowledge"
HISTORY = {
    J06: "90d10411a4f173adb864458f3b835d9fceb32c8b",
    EK00: "bbef46e9e098dc78058901bb0d9001127f426722",
}


def classes(module, tier, names):
    package = "core/kernel" if module == "core" else module
    return {f"{module}/src/{tier}/java/dev/aivillages/{package}/{name}.java" for name in names.split()}


EK01 = {
    *classes("core", "main", """BootstrapController BoundedSkillExecutor CapabilityResolver CropFixtureRunner
            JobCodec JobLeaseOwners JobLifecycleStore Jobs KnowledgeAccessStore LeasedGateway Procedure
            RequestValidator ResearchAdmissionController ResourceDelivery SkillCompiler SurvivalGateway"""),
    *classes("core", "test", """KnowledgeAccessStoreTest OakPlankTestSupport ProcedureLeaseTest
            ProcedureTest ResearchChecks"""),
    *classes("providers", "main", "LocalGenerationAdapter ProcedureProposal"),
    *classes("providers", "test", "ProcedureProposalTest"),
    *classes("fabric", "main", "FabricGatewayWorld KernelCommands KernelSession"),
    "e2e/observer/java/dev/aivillages/fabric/E2EObserver.java", "e2e/suite.py", "e2e/compose.yml",
    "e2e/ek/review/PLAN.md", "e2e/ek/review/review.py", "e2e/ek/review/oracle.py", "e2e/ek/review/test_review.py",
    "e2e/ek/transport.py", "e2e/ek/lineage.py", "e2e/ek/qualify.py", "e2e/ek00.py", "e2e/ek01.py",
    "e2e/test_ek01.py", "e2e/test_ek_lineage.py", "e2e/joint_cd/ownership.py",
    "e2e/parallel_i00/identity.py", "e2e/parallel_a/lifecycle_connected.py", "e2e/parallel_a/prepare.py",
    "e2e/parallel_c/ownership.py", "e2e/parallel_d/ownership.py",
    "e2e/parallel_d/client_runner.py", "e2e/parallel_d/test_client_launch.py", "e2e/parallel_d/case-registry.json",
    CI, ".github/workflows/joint-cd-qualification.yml", ".github/workflows/shared-owners.yml",
}


ADDRESS_PATHS = {
    *classes("core", "main", "BootstrapController CitizenOccupation JobLifecycleStore KnowledgeAccessStore LearnedWork"),
    *classes("core", "test", "BootstrapControllerTest KnowledgeAccessStoreTest LearnedWorkTest LogisticsRuntimeAdapterTest"),
    *classes("fabric", "main", "FabricConversation FabricGatewayWorld FabricRecipeTransactions KernelCommands KernelSession"),
    *classes("fabric", "main", "logistics/MinecraftTransferAdapter"),
    *classes("fabric", "test", "logistics/MinecraftTransferAdapterTest"),
    "e2e/compose.yml", "e2e/suite.py", "e2e/ek01.py", "e2e/ek02.py", "e2e/test_ek02.py",
    "e2e/ek/review/PLAN.md", "e2e/ek/review/address.py",
    "e2e/ek/review/review.py", "e2e/ek/review/test_review.py", "e2e/ek/review/oracle.py",
    "e2e/ek/lineage.py", "e2e/ek/qualify.py", "e2e/test_ek_lineage.py",
    "core/src/test/java/dev/aivillages/core/kernel/runtime/evidence/NativeJoinedDepositTest.java",
    "e2e/joint_cd/full_conversation_client.py", "e2e/joint_cd/test_storage_approach.py",
    "e2e/parallel_i00/campaign.py", "e2e/parallel_i00/walkthrough.py", "e2e/parallel_i00/test_native_gameplay_review.py",
    "e2e/parallel_a/lifecycle_connected.py", CI,
}


MOVEMENT_PUBLIC = {
    "e2e/compose.yml", "e2e/ek03.py", "e2e/runtime.py", "e2e/suite.py",
    "e2e/ek/movement/ek-movement.mixins.json",
    "e2e/ek/movement/java/dev/aivillages/e2e/motion/NavigationMixin.java",
    "e2e/ek/movement/java/dev/aivillages/fabric/MovementWitness.java",
}
MOVEMENT_PATHS = {
    *MOVEMENT_PUBLIC,
    *classes("core", "main", "RecentSettlements"),
    *classes("core", "test", "JobArchiveTest"),
    "e2e/joint_cd/full_conversation_client.py", "e2e/joint_cd/test_storage_approach.py",
    "e2e/test_model_pull.py",
    "e2e/launch.py", "e2e/test_launch.py",
    *classes("fabric", "gameTest", "FollowRouteGameTests"),
    *classes("fabric", "main", "logistics/FollowObservationAdapter"),
    "e2e/observer/java/dev/aivillages/fabric/E2EObserver.java",
    *classes("core", "main", "JobLifecycleStore"),
    *classes("core", "test", "LogisticsRuntimeAdapterTest"),
    *classes("fabric", "main", "KernelSession"),
    *classes("core", "main", "logistics/FollowPolicy"),
    *classes("core", "test", "logistics/FollowPolicyTest logistics/FollowArrivalTest"),
    *classes("core", "main", "runtime/evidence/HarvestEvidenceStore runtime/evidence/PickupEvidenceStore"),
    *classes("core", "test", "runtime/evidence/NativeJoinedDepositTest"),
    *classes("fabric", "main", "logistics/MinecraftNavigationAdapter"),
    *classes("fabric", "test", "logistics/MinecraftNavigationAdapterTest"),
    *classes("core", "main", "SurvivalGateway"),
    *classes("core", "test", """AxeTestSupport GatewayChecks GatewayJUnitTest OakLogTestSupport
                                OakPlankTestSupport PlacementTestSupport StickTestSupport TableTestSupport"""),
    *classes("fabric", "main", "FabricGatewayWorld FabricLogisticsRuntime FarmPort GatewayControl"),
    *classes("fabric", "test", "GatewayControlTest"),
    *classes("fabric", "gameTest", "RecipeLandingGameTests"),
    "e2e/ek/review/PLAN.md", "e2e/ek/review/review.py", "e2e/ek/review/address.py",
    "e2e/ek/review/movement.py", "e2e/ek/review/test_movement.py",
    "e2e/ek/lineage.py", "e2e/ek/qualify.py", "e2e/test_ek_lineage.py",
    "e2e/parallel_a/lifecycle_connected.py", CI,
}


PROGRESS_PUBLIC = {"e2e/compose.yml", "e2e/ek04.py", "e2e/suite.py"}
PROGRESS_PATHS = {
    "e2e/parallel_d/native/storage/DComponentCase.java",
    "e2e/parallel_d/native/storage/DComeScene.java", "e2e/parallel_d/native/storage/DVillagerHandoffScene.java",
    "e2e/parallel_i00/gameplay.py", "e2e/parallel_i00/test_native_gameplay_review.py",
    *PROGRESS_PUBLIC,
    "e2e/ek/review/test_review.py",
    *classes("core", "main", "runtime/evidence/PickupEvidenceStore"),
    *classes("core", "test", "runtime/evidence/PickupEvidenceStoreTest"),
    "e2e/test_setup_snapshot.py", "e2e/test_a07_memory.py",
    *classes("fabric", "main", "storage/MinecraftStorageAdapter"),
    *classes("fabric", "test", "storage/StorageItemDescriptionTest"),
    *classes("core", "main", "LeasedGateway ResourceLeaseService"),
    *classes("core", "test", "HarvestLeasePublicationTest"),
    *classes("core", "main", "CitizenRegistry MandateWorkers WorkerDispatcher"),
    *classes("core", "test", "runtime/evidence/ActivityAssignmentWindowTest"),
    *classes("core", "main", "SurvivalGateway runtime/activity/ProductionActivityPlanner"),
    *classes("core", "test", """OakLogGatewayTest OakLogTestSupport interaction/AssistanceRuntimeAdapterTest
                                interaction/ProductionBudgetTest"""),
    *classes("fabric", "main", "FabricGatewayWorld FabricActivityRecipeEffects NavigationRoute"),
    *classes("fabric", "test", "NavigationRouteTest"),
    *classes("fabric", "main", "logistics/FollowObservationAdapter"),
    *classes("fabric", "gameTest", "FollowRouteGameTests NavigationObstacleGameTests TravelLimitGameTests"),
    "fabric/src/gameTest/resources/fabric.mod.json",
    *classes("fabric", "main", "logistics/MinecraftNavigationAdapter"),
    "e2e/observer/java/dev/aivillages/fabric/E2EObserver.java",
    "e2e/ek/movement/ek-movement.mixins.json",
    "e2e/ek/movement/java/dev/aivillages/e2e/motion/QuoteMixin.java",
    "e2e/ek/movement/java/dev/aivillages/e2e/motion/UsageMixin.java",
    "e2e/ek/movement/java/dev/aivillages/fabric/MovementWitness.java",
    "e2e/ek04_wheat.py", "e2e/ek/review/PLAN.md", "e2e/ek/review/review.py", "e2e/ek/review/address.py",
    "e2e/ek/review/movement.py", "e2e/ek/review/progress.py", "e2e/ek/review/test_progress.py",
    "e2e/ek/lineage.py", "e2e/ek/qualify.py", "e2e/test_ek_lineage.py",
    "e2e/parallel_a/lifecycle_connected.py", CI,
}


CARRY_PUBLIC = {"e2e/compose.yml", "e2e/ek05.py", "e2e/suite.py"}
# Only the reviewed asynchronous readback, replay and dispatch change is allowed
# in production. Keep the native writers and the lifecycle owner frozen.
CARRY_READBACK = {
    "fabric/src/main/java/dev/aivillages/fabric/FabricLogisticsRuntime.java": "0c59d472a0eacea2e723229682d5fe11efcc8c38",
    "fabric/src/main/java/dev/aivillages/fabric/FabricLogisticsSavedEvidence.java": "8b177b087aaa337b760e1c8dc7844015ba40c3e9",
    "fabric/src/main/java/dev/aivillages/fabric/SettlementReadbacks.java": "3344435ee13f62f617762052e84807407f377d11",
}
CARRY_PATHS = {
    "e2e/parallel_i00/endurance.py", "e2e/parallel_i00/test_endurance_setup.py",
    *classes("fabric", "test", "SettlementReadbacksTest"),
    "e2e/parallel_c/ownership.py", "e2e/parallel_c/test_ownership.py",
    *CARRY_PUBLIC, "e2e/ek/review/PLAN.md", "e2e/ek/review/review.py", "e2e/ek/review/address.py",
    "e2e/ek/review/movement.py", "e2e/ek/review/progress.py", "e2e/ek/review/carry.py",
    "e2e/ek/review/test_carry.py", "e2e/ek/lineage.py", "e2e/ek/qualify.py", "e2e/test_ek_lineage.py",
    "e2e/parallel_a/lifecycle_connected.py", CI,
}


CRAFT_PUBLIC = {"e2e/ek06.py", "e2e/suite.py"}
CRAFT_PATHS = {
    "e2e/parallel_d/native/storage/DComeScene.java",
    *classes("core", "main", """CapabilityResolver Contracts CraftFixture CropFixtureRunner GatewayPrimitives
            InstalledCraft JobCodec JobLifecycleStore LeasedGateway RecipeActivityContinuation RecipeProduction
            RequestCodec RequestValidator ResearchAdmissionController ResourceDelivery SkillCompiler SurvivalGateway
            production/RecipeChoice production/RecipeChoicePlan production/planning/PlanningModel
            runtime/activity/ActivityPayload runtime/activity/ActivityRecipeEvidence runtime/activity/ProductionActivityPlanner"""),
    *classes("core", "test", "InstalledCraftTest PlacementProductionTest PlacementTestSupport"),
    *classes("fabric", "main", "AiVillages GatewayControl mixin/VillagerMixin"),
    *classes("fabric", "main", """FabricActivityRecipeEffects FabricConcreteRecipeChoices FabricProductionActivities
            FabricGatewayWorld FabricTablePlacement FabricRecipeTransactions FarmPort InstalledRecipes KernelCommands KernelSession
            CraftWakeups runtime/evidence/DepositParticipantState"""),
    *classes("fabric", "main", "logistics/FollowObservationAdapter"),
    *classes("fabric", "gameTest", "FollowRouteGameTests TravelLimitGameTests"),
    *classes("fabric", "test", "CraftWakeupsTest"),
    *classes("providers", "main", "LocalGenerationAdapter"),
    *CRAFT_PUBLIC, "e2e/test_ek05.py", "e2e/test_ek06.py", "e2e/test_activity_arena.py",
    "e2e/ek04.py", "e2e/test_ek04.py", "e2e/ek/review/test_progress.py",
    "e2e/ek00.py", "e2e/ek01.py", "e2e/ek03.py", "e2e/test_ek03.py", "e2e/ek/owners.py", "e2e/ek/transport.py",
    "e2e/observer/java/dev/aivillages/fabric/E2EObserver.java",
    "e2e/ek/review/PLAN.md", "e2e/ek/review/address.py", "e2e/ek/review/carry.py", "e2e/ek/review/movement.py",
    "e2e/ek/review/oracle.py", "e2e/ek/review/progress.py", "e2e/ek/review/review.py", "e2e/ek/review/test_review.py",
    "e2e/ek/review/craft.py", "e2e/ek/review/test_craft.py", "e2e/ek/lineage.py", "e2e/ek/qualify.py",
    "e2e/test_ek_lineage.py", "e2e/parallel_a/lifecycle_connected.py", CI,
}


HARVEST_PUBLIC = {"e2e/ek07.py", "e2e/suite.py"}
HARVEST_PATHS = {
    *classes("core", "main", """CapabilityResolver Contracts CropFixtureRunner GatewayPrimitives LeasedGateway
            LogAcquisition ObservedWorldKnowledgeStore RequestCodec ResearchAdmissionController ResourceDelivery
            ResourceLeaseService ResourceLeases SurvivalGateway runtime/evidence/DepositReceiptCodec
            runtime/evidence/HarvestStoppedSource runtime/evidence/JoinedDepositStoppedSource
            runtime/evidence/NativeDeposit runtime/evidence/NativeHarvest runtime/evidence/PickupStoppedSource
            runtime/evidence/ResourceReceiptPrefixCodec"""),
    *classes("core", "test", "LogFamilyTest"),
    *classes("fabric", "gameTest", "FarmingGameTests"),
    *classes("fabric", "test", "CraftWakeupsTest runtime/evidence/HarvestSourceStateTest"),
    *classes("fabric", "main", "CraftWakeups runtime/evidence/HarvestSourceState"),
    *classes("fabric", "main", """CropDrops FabricGatewayWorld FabricProductionActivities FabricResourceItems
            FabricResourceLeaseWorld FarmPort KernelCommands KernelSession mixin/HarvestCustodyPickupMixin
            mixin/HarvestDropParticipantMixin mixin/ItemPickupOwnershipMixin runtime/evidence/FabricHarvestProtocol
            runtime/evidence/FabricPickupProtocol runtime/evidence/LiveHarvestDrop"""),
    *classes("providers", "main", "LocalGenerationAdapter"),
    "e2e/parallel_i00/walkthrough.py", "e2e/parallel_i00/joint_controls.py",
    *HARVEST_PUBLIC, "e2e/ek/owners.py", "e2e/ek/transport.py", "e2e/test_ek07.py", "e2e/test_ek_lineage.py", "e2e/ek/lineage.py", "e2e/ek/qualify.py",
    "e2e/client/java/dev/aivillages/e2e/ClientDriver.java", "e2e/observer/java/dev/aivillages/fabric/E2EObserver.java",
    "e2e/ek/review/PLAN.md", "e2e/ek/review/review.py", "e2e/ek/review/address.py", "e2e/ek/review/movement.py",
    "e2e/ek/review/progress.py", "e2e/ek/review/carry.py", "e2e/ek/review/craft.py",
    "e2e/ek/review/harvest.py", "e2e/ek/review/test_harvest.py", "e2e/parallel_a/lifecycle_connected.py", CI,
}


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def inspect_change(raw, allowed=EK01):
    """Inspect every commit, including protected changes reverted before the final tree."""
    paths = set()
    for row in raw.splitlines():
        metadata, path = row.split("\t")
        old, new, _, _, operation = metadata.split()
        require(path in allowed and (old, new, operation) in {
            (":000000", "100644", "A"), (":100644", "100644", "M")
        }, "Unowned EK path, deletion or mode change: " + path)
        paths.add(path)
    return paths


def ancestry(head):
    for source, tree in HISTORY.items():
        require(git("rev-parse", source + "^{tree}") == tree, "Historical source/tree mismatch")
    git("merge-base", "--is-ancestor", J06, EK00)
    require(git("rev-parse", EK00 + "^") == "c5697f2ee532693b7000f4d872b9224aefbf7a06"
            and git("rev-parse", EK00 + "^^{tree}") == HISTORY[EK00], "EK00 differs from its tested tree")
    git("merge-base", "--is-ancestor", FIRST, head)
    previous, paths = EK00, set()
    for index, row in enumerate(git("rev-list", "--parents", "--reverse", EK00 + ".." + head).splitlines()):
        current, *parents = row.split()
        require(parents == [previous], "Expected a single EK01 history from the accepted predecessor")
        delta = inspect_change(git("diff", "--raw", "--no-renames", previous, current))
        if not index:
            require(current == FIRST and delta == {"e2e/ek01.py", "e2e/suite.py"}, "Public regression must come first")
        paths.update(delta)
        previous = current
    require(previous == head and paths, "Empty EK01 history")
    return paths


def address_ancestry(head):
    ancestry(PREVIOUS)
    require(git("rev-parse", PREVIOUS + "^") == "a8ff8a8d24d4d5702f4fdd9db99da2b96993a621" and
            all(git("rev-parse", PREVIOUS + suffix) == PREVIOUS_TREE for suffix in ("^{tree}", "^^{tree}")),
            "EK01 differs from the tested tree")
    previous, paths = PREVIOUS, set()
    for index, row in enumerate(git("rev-list", "--reverse", "--parents", PREVIOUS + ".." + head).splitlines()):
        current, *parents = row.split()
        require(parents == [previous], "Nonlinear EK02 history")
        delta = inspect_change(git("diff", "--raw", "--no-renames", previous, current), ADDRESS_PATHS)
        if not index:
            require(current == ADDRESS_TEST and delta == {"e2e/compose.yml", "e2e/ek01.py", "e2e/ek02.py",
                    "e2e/suite.py", "e2e/test_ek02.py"}, "Named discovery regression must come first")
        paths.update(delta)
        previous = current
    require(previous == head and paths, "Empty EK02 history")
    return paths


def movement_ancestry(head):
    address_ancestry(EK02)
    require(git("rev-parse", EK02 + "^") == "669e9e3fcb5b9834ef88ef46f4316f0cdf2cee09" and
            all(git("rev-parse", EK02 + suffix) == EK02_TREE for suffix in ("^{tree}", "^^{tree}")),
            "EK02 differs from the tested tree")
    previous, paths = EK02, set()
    for index, row in enumerate(git("rev-list", "--reverse", "--parents", EK02 + ".." + head).splitlines()):
        current, *parents = row.split()
        require(parents == [previous], "Nonlinear EK03 history")
        delta = inspect_change(git("diff", "--raw", "--no-renames", previous, current), MOVEMENT_PATHS)
        if not index:
            require(current == MOVEMENT_TEST and delta == MOVEMENT_PUBLIC, "Movement regression must come first")
        paths.update(delta)
        previous = current
    require(previous == head and paths, "Empty EK03 history")
    return paths


def progress_ancestry(head):
    movement_ancestry(EK03)
    require(git("rev-parse", EK03 + "^") == "0d925b365b8659eb94f61b1d15bcafa4b72a70d7" and
            all(git("rev-parse", EK03 + suffix) == EK03_TREE for suffix in ("^{tree}", "^^{tree}")),
            "EK03 differs from the tested tree")
    previous, paths = EK03, set()
    for index, row in enumerate(git("rev-list", "--reverse", "--parents", EK03 + ".." + head).splitlines()):
        current, *parents = row.split()
        require(parents == [previous], "Nonlinear EK04 history")
        delta = inspect_change(git("diff", "--raw", "--no-renames", previous, current), PROGRESS_PATHS)
        if not index:
            require(current == PROGRESS_TEST and delta == PROGRESS_PUBLIC, "Saved axe regression must come first")
        paths.update(delta)
        previous = current
    require(previous == head and paths, "Empty EK04 history")
    return paths


def carry_ancestry(head):
    progress_ancestry(EK04)
    require(git("rev-parse", EK04 + "^") == "b265060b89fae462a5cae0923e5009adbeba0714" and
            all(git("rev-parse", EK04 + suffix) == EK04_TREE for suffix in ("^{tree}", "^^{tree}")),
            "EK04 differs from the tested tree")
    previous, paths = EK04, set()
    for index, row in enumerate(git("rev-list", "--reverse", "--parents", EK04 + ".." + head).splitlines()):
        current, *parents = row.split()
        require(parents == [previous], "Nonlinear EK05 history")
        delta = inspect_change(git("diff", "--raw", "--no-renames", previous, current),
                               CARRY_PATHS | CARRY_READBACK.keys())
        for path in delta & CARRY_READBACK.keys():
            require(git("rev-parse", current + ":" + path) == CARRY_READBACK[path],
                    "Unexpected change to the courier owner: " + path)
        if not index:
            require(current == CARRY_TEST and delta == CARRY_PUBLIC, "Public transfer regression must come first")
        paths.update(delta)
        previous = current
    require(previous == head and paths, "Empty EK05 history")
    return paths


# W05 lost the broken barrel outside pickup range in run 51280045396.
# Bind the movement-only driver change to its exact commit and parent. No later
# EK06 change may edit the W05 scenario, its order requests or its assertions.
PICKUP_REPAIR = "5a63a9bbfe64f236185ca1e623f4aa1874a174dd"


# The original A09 actor could walk outside before the perimeter was built
# in run 51317552486. Only the tested setup change can edit these drivers.
ARENA_REPAIR = "da88f109f7406c52355ecc6f6a125bfe3f1ae986"


def craft_paths(commit):
    if commit == ARENA_REPAIR:
        return {"e2e/generalization_support.py", "e2e/parallel_a/activity_connected.py"}
    if commit == PICKUP_REPAIR:
        return {"e2e/ek05.py", "e2e/ek/lineage.py"}
    return CRAFT_PATHS


def craft_ancestry(head):
    carry_ancestry(EK05)
    require(git("rev-parse", EK05 + "^") == "553655df5adbf90bb66e0f4ff5d5dbd817de59ac" and
            all(git("rev-parse", EK05 + suffix) == EK05_TREE for suffix in ("^{tree}", "^^{tree}")),
            "EK05 differs from its tested tree")
    previous, paths = EK05, set()
    for index, row in enumerate(git("rev-list", "--parents", "--reverse", EK05+".."+head).splitlines()):
        current, *parents = row.split()
        require(parents == [previous], "Nonlinear EK06 history")
        delta = inspect_change(git("diff","--raw","--no-renames",previous,current), craft_paths(current))
        if not index:
            require(current == CRAFT_TEST and delta == CRAFT_PUBLIC, "Public crafting regression must come first")
        paths.update(delta)
        previous = current
    require(previous == head and paths, "Empty EK06 history")
    return paths


def harvest_ancestry(head):
    craft_ancestry(EK06)
    require(git("rev-parse", EK06 + "^") == "5a75f6104dd1987f3b02369ad62e787e6f45fd9e" and
            all(git("rev-parse", EK06 + suffix) == EK06_TREE for suffix in ("^{tree}", "^^{tree}")),
            "EK06 differs from its tested tree")
    previous, paths = EK06, set()
    for index, row in enumerate(git("rev-list", "--parents", "--reverse", EK06+".."+head).splitlines()):
        current, *parents = row.split()
        require(parents == [previous], "Nonlinear EK07 history")
        delta = inspect_change(git("diff","--raw","--no-renames",previous,current), HARVEST_PATHS)
        if not index:
            require(current == HARVEST_TEST and delta == HARVEST_PUBLIC, "Public harvesting regression must come first")
        paths.update(delta)
        previous = current
    require(previous == head and paths, "Empty EK07 history")
    return paths


def marker(before, after, parent, stage="EK01"):
    needle = f"# {stage} source: pending\n"
    require(before.count(needle) == 1 and after == before.replace(needle, f"# {stage} source: " + parent + "\n"),
            "Only the exact source pin may change at launch")


def check_review_history():
    # Run the draw owner's Git check in its own interpreter. No world, inventory or entropy is used.
    return subprocess.check_output([sys.executable, "-B", ROOT / "e2e/ek/review/review.py", "preflight", ROOT],
                                   cwd=ROOT, text=True).strip()


def event():
    """Called from the inherited gates. No environment variable can opt an arbitrary tree into joint mode."""
    head = git("rev-parse", "HEAD")
    stages = {REF: ("EK01", EK00, ancestry), ADDRESS_REF: ("EK02", PREVIOUS, address_ancestry),
              MOVEMENT_REF: ("EK03", EK02, movement_ancestry), PROGRESS_REF: ("EK04", EK03, progress_ancestry),
              CARRY_REF: ("EK05", EK04, carry_ancestry), CRAFT_REF: ("EK06", EK05, craft_ancestry),
              HARVEST_REF: ("EK07", EK06, harvest_ancestry)}
    ref = os.environ.get("GITHUB_REF")
    require(ref in stages and os.environ.get("GITHUB_SHA") == head, "Wrong EK qualification event or checkout")
    stage, predecessor, verify = stages[ref]
    require(git("rev-parse", INTEGRATION) == predecessor, "Wrong accepted predecessor")
    require(not git("status", "--porcelain", "--untracked-files=no"), "Dirty EK checkout")
    parent = git("rev-parse", "HEAD^")
    require(git("diff", "--name-only", parent, head) == CI, "Expected only the launch marker")
    marker(git("show", parent + ":" + CI), git("show", head + ":" + CI), parent, stage)
    verify(head)
    if ref in (PROGRESS_REF, CARRY_REF, CRAFT_REF, HARVEST_REF):
        check_review_history()
    return J06


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight", action="store_true", help="inspect local history without accepting an event")
    if parser.parse_args().preflight:
        print("Separate reviewer commit:", check_review_history())
        print("EK07 staging paths checked:", len(harvest_ancestry(git("rev-parse", "HEAD"))))
    else:
        print(event())
