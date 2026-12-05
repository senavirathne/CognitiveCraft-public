"""Owner harnesses accept the joint integration branch, and only that extra branch."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

E2E = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(E2E))

from parallel_i00 import identity  # noqa: E402


def owner_audit(folder, module_name="ownership"):
    """Import one owner's module in isolation from the other owner's same-named modules."""
    import importlib.util
    path = E2E / folder
    for name in ("common", "ownership", "packaging"):
        sys.modules.pop(name, None)
    sys.path.insert(0, str(path))
    try:
        spec = importlib.util.spec_from_file_location(folder + "_" + module_name, path / (module_name + ".py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(path))

JOINT = "integration/qualified-ab-conversation-logistics"


def ref(branch):
    return mock.patch.dict(os.environ, {"GITHUB_REF": "refs/heads/" + branch})


class EventBranchTest(unittest.TestCase):
    def test_accepts_the_original_i00_branch(self):
        with ref(identity.BRANCH):
            self.assertEqual(identity.event_branch(), identity.BRANCH)

    def test_accepts_the_joint_integration_branch(self):
        with ref(JOINT):
            self.assertEqual(identity.event_branch(), JOINT)

    def test_refuses_any_other_branch_or_a_tag(self):
        for value in ("refs/heads/main", "refs/heads/feature/" + JOINT, "refs/tags/" + identity.BRANCH, ""):
            with mock.patch.dict(os.environ, {"GITHUB_REF": value}), self.assertRaises(ValueError):
                identity.event_branch()

    def test_metadata_must_name_the_event_branch(self):
        expected = {"source": "s", "tree": "t", "productionSha256": "j", "ci": {"GITHUB_RUN_ID": "1"}}
        metadata = {"sourceCommit": "s", "sourceTree": "t", "releaseSha256": "j", "dirty": False,
                    "topology": "compose", "ci": {"GITHUB_RUN_ID": "1"}}
        with ref(JOINT):
            identity.verify_metadata({**metadata, "sourceBranch": JOINT}, expected)
            with self.assertRaises(ValueError):
                identity.verify_metadata({**metadata, "sourceBranch": identity.BRANCH}, expected)


class PeerOwnerJointModeTest(unittest.TestCase):
    def test_joint_mode_only_on_the_exact_joint_branch(self):
        for folder in ("parallel_c", "parallel_d"):
            module = owner_audit(folder)
            with ref(JOINT):
                self.assertTrue(module.joint_candidate(), folder)
            for other in (identity.BRANCH, "feature/" + JOINT, "main"):
                with ref(other):
                    self.assertFalse(module.joint_candidate(), folder + " " + other)

    def test_joint_mode_starts_from_each_owner_qualified_source(self):
        lock = __import__("json").loads((Path(__file__).parent / "integration-lock.json").read_text())["required"]
        self.assertEqual(owner_audit("parallel_c").QUALIFIED, lock["C08"]["source_sha"])
        self.assertEqual(owner_audit("parallel_d").QUALIFIED, lock["D11"]["source_sha"])


class CUnitRegistryTest(unittest.TestCase):
    """C's frozen unit registry is exact on C's branch; on the joint candidate it binds C's own test classes."""
    EXPECTED = {"c.Kernel#a()", "c.Kernel#b()"}

    def problem(self, added, joint):
        return owner_audit("parallel_c", "verify").unregistered_owned_cases(set(added), self.EXPECTED, joint)

    def test_branch_mode_stays_exact(self):
        self.assertFalse(self.problem(self.EXPECTED, joint=False))
        self.assertTrue(self.problem(self.EXPECTED | {"d.Storage#x()"}, joint=False))

    def test_joint_mode_allows_peer_cases(self):
        self.assertFalse(self.problem(self.EXPECTED | {"d.Storage#x()", "j.Joint#y()"}, joint=True))

    def test_joint_mode_still_needs_every_c_case_and_no_unregistered_c_case(self):
        self.assertTrue(self.problem({"c.Kernel#a()", "d.Storage#x()"}, joint=True))
        self.assertTrue(self.problem(self.EXPECTED | {"c.Kernel#c()"}, joint=True))

    def test_c_counts_only_baseline_and_registered_cases(self):
        verify = owner_audit("parallel_c", "verify")
        unit = {case: {"outcome": "PASS"} for case in ("base#t()", *self.EXPECTED, "d.Storage#x()")}
        self.assertEqual(set(verify.owned_cases(unit, {"base#t()"}, self.EXPECTED)), {"base#t()", *self.EXPECTED})


class DReleaseDescriptorsTest(unittest.TestCase):
    """D11 compares the release descriptors with its base; the joint candidate ships its own peer mixins."""

    def test_joint_candidate_expects_its_own_descriptors(self):
        import subprocess
        import tempfile
        from zipfile import ZipFile
        folder = str(E2E / "parallel_d")
        packaging = owner_audit("parallel_d", "packaging")
        sys.modules.pop("ownership", None)

        def show(revision, name):
            return subprocess.run(["git", "show", f"{revision}:fabric/src/main/resources/{name}"], cwd=E2E.parent,
                                  check=True, capture_output=True, text=True).stdout

        with tempfile.TemporaryDirectory() as d, mock.patch.object(sys, "path", [folder, *sys.path]):
            jar = Path(d) / "release.jar"
            with ZipFile(jar, "w") as z:
                for name in ("fabric.mod.json", "ai-villages.mixins.json"):
                    z.writestr(name, show("HEAD", name).replace("${version}", "0.1.0"))
            with mock.patch.dict(os.environ, {"GITHUB_REF": "refs/heads/" + JOINT}):
                packaging.inspect_release(jar)
            if show("HEAD", "fabric.mod.json") != show(packaging.BASE, "fabric.mod.json"):
                with mock.patch.dict(os.environ, {"GITHUB_REF": "refs/heads/other"}):
                    with self.assertRaisesRegex(ValueError, "entrypoints"):
                        packaging.inspect_release(jar)
        sys.modules.pop("ownership", None)


if __name__ == "__main__":
    unittest.main()
