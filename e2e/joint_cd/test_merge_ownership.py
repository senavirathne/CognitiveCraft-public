import unittest

from ownership import component_delta, composed_workflow
from prerequisites import HERE, LOCK, digest, git, read


class MergeOwnershipTest(unittest.TestCase):
    def test_only_owned_additions_and_exact_ci_exceptions(self):
        base = {"core/Jobs.java": ("100644", "before"),
                ".github/workflows/ci.yml": ("100644", "before")}
        owned = "e2e/parallel_c/owned.py"
        added = {**base, owned: ("100644", "new")}
        added[".github/workflows/ci.yml"] = ("100644", "after")
        self.assertEqual(component_delta("C08", base, added, {".github/workflows/ci.yml"}), {owned})
        with self.assertRaisesRegex(ValueError, "protected path"):
            component_delta("D11", base, added, {".github/workflows/ci.yml"})

    def test_existing_a_and_b_files_cannot_change_mode_or_content(self):
        for path in ("core/Jobs.java", "core/PlanningCoordinator.java"):
            base = {path: ("100644", "before")}
            for entry in (("100755", "before"), ("100644", "after")):
                with self.subTest(path=path, entry=entry), self.assertRaisesRegex(ValueError, "protected path"):
                    component_delta("C08", base, {path: entry}, set())

    def test_changed_c_or_d_workflow_body_is_rejected(self):
        manifest = read(HERE / "ci-freeze/trigger-patch-manifest.json")
        entry = manifest["files"][0]
        pins = read(LOCK)["required"]
        before, base, c, d = (git("show", pins[s]["source_sha"] + ":" + entry["path"])
                              for s in ("B08", "I00", "C08", "D11"))
        candidate = composed_workflow(before, base, c, d, entry, manifest["branches"])
        recorded = next(p for p in read(LOCK)["reviewed_conflicts"] if p["path"] == entry["path"])
        self.assertEqual(digest(candidate), recorded["resolved_sha256"])
        with self.assertRaisesRegex(ValueError, "Frozen trigger delta"):
            composed_workflow(before, base, c, d + b"\n", entry, manifest["branches"])
