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


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def inspect_change(raw):
    """Inspect every commit, including protected changes reverted before the final tree."""
    paths = set()
    for row in raw.splitlines():
        metadata, path = row.split("\t")
        old, new, _, _, operation = metadata.split()
        require(path in EK01 and (old, new, operation) in {
            (":000000", "100644", "A"), (":100644", "100644", "M")
        }, "Unowned EK01 path, deletion or mode change: " + path)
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


def marker(before, after, parent):
    needle = "# EK01 source: pending\n"
    require(before.count(needle) == 1 and after == before.replace(needle, "# EK01 source: " + parent + "\n"),
            "Only the exact source pin may change at launch")


def event():
    """Called from the inherited gates. No environment variable can opt an arbitrary tree into joint mode."""
    head = git("rev-parse", "HEAD")
    require(os.environ.get("GITHUB_REF") == REF and os.environ.get("GITHUB_SHA") == head,
            "Wrong EK qualification event or checkout")
    require(git("rev-parse", INTEGRATION) == EK00, "EK00 is no longer the accepted predecessor")
    require(not git("status", "--porcelain", "--untracked-files=no"), "Dirty EK checkout")
    parent = git("rev-parse", "HEAD^")
    require(git("diff", "--name-only", parent, head) == CI, "Expected only the launch marker")
    marker(git("show", parent + ":" + CI), git("show", head + ":" + CI), parent)
    ancestry(head)
    return J06


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight", action="store_true", help="inspect local history without accepting an event")
    if parser.parse_args().preflight:
        print("EK01 staging paths checked:", len(ancestry(git("rev-parse", "HEAD"))))
    else:
        print(event())
