"""Keep J06 and each accepted EK delta separate in the cumulative owner audit."""
import argparse
import os
from pathlib import Path
import subprocess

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


def marker(before, after, parent, stage="EK01"):
    needle = f"# {stage} source: pending\n"
    require(before.count(needle) == 1 and after == before.replace(needle, f"# {stage} source: " + parent + "\n"),
            "Only the exact source pin may change at launch")


def event():
    """Called from the inherited gates. No environment variable can opt an arbitrary tree into joint mode."""
    head = git("rev-parse", "HEAD")
    address = os.environ.get("GITHUB_REF") == ADDRESS_REF
    require((address or os.environ.get("GITHUB_REF") == REF) and os.environ.get("GITHUB_SHA") == head,
            "Wrong EK qualification event or checkout")
    require(git("rev-parse", INTEGRATION) == (PREVIOUS if address else EK00), "Wrong accepted predecessor")
    require(not git("status", "--porcelain", "--untracked-files=no"), "Dirty EK checkout")
    parent = git("rev-parse", "HEAD^")
    require(git("diff", "--name-only", parent, head) == CI, "Expected only the launch marker")
    marker(git("show", parent + ":" + CI), git("show", head + ":" + CI), parent, "EK02" if address else "EK01")
    (address_ancestry if address else ancestry)(head)
    return J06


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight", action="store_true", help="inspect local history without accepting an event")
    if parser.parse_args().preflight:
        print("EK02 staging paths checked:", len(address_ancestry(git("rev-parse", "HEAD"))))
    else:
        print(event())
