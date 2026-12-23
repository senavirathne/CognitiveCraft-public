"""Branch and artifact regressions independent of the blind gameplay population."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from ek import lineage
from ek.qualify import profiles

D = Path(__file__).resolve().parent / "parallel_d"
DISCOVER = """import json, unittest
def ids(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from ids(test)
        else:
            yield test.id()
print(json.dumps(list(ids(unittest.defaultTestLoader.discover(".", pattern="test_*.py")))))
"""


class Ownership(unittest.TestCase):
    def test_delta_rejects_deletion_mode_changes_and_unowned_sources(self):
        self.assertEqual({"e2e/ek01.py"}, lineage.inspect_change(":000000 100644 0 a A\te2e/ek01.py"))
        self.assertEqual({"e2e/suite.py"}, lineage.inspect_change(":100644 100644 a b M\te2e/suite.py"))
        for raw in [":100644 000000 a 0 D\te2e/suite.py", ":100644 100755 a b M\te2e/suite.py",
                    ":000000 120000 0 b A\te2e/ek01.py", ":100644 100644 a b M\tcore/build.gradle",
                    ":100644 100644 a b M\te2e/joint_cd/contracts/contract.schema.json",
                    ":100644 100644 a b M\t.github/workflows/goal-planning.yml"]:
            with self.assertRaises(ValueError, msg=raw):
                lineage.inspect_change(raw)

    def test_exact_marker_binds_the_entire_reviewed_parent(self):
        parent = "a"*40
        before = "on: push\n  # EK01 source: pending\n  job"
        after = before.replace("pending", parent)
        lineage.marker(before, after, parent)
        for original, current in [(before, before), (before, after+" altered"), (before, after.replace(parent, "b"*40)),
                                  (before*2, after*2), ("no marker", "no marker")]:
            with self.assertRaises(ValueError):
                lineage.marker(original, current, parent)

    def test_unrelated_event_cannot_enter_joint_mode(self):
        for ref, head in [("refs/heads/main", "a"), ("refs/tags/"+lineage.BRANCH, "a"),
                          (lineage.REF+"-fork", "a"), (lineage.REF, "b")]:
            with patch.dict(os.environ, GITHUB_REF=ref, GITHUB_SHA=head), patch.object(lineage, "git", return_value="a"):
                with self.assertRaisesRegex(ValueError, "Wrong EK"):
                    lineage.event()

    def test_current_release_must_descend_from_the_accepted_integration_ref(self):
        with patch.dict(os.environ, GITHUB_REF=lineage.REF, GITHUB_SHA="a"):
            with patch.object(lineage, "git", side_effect=["a", "b"]):
                with self.assertRaisesRegex(ValueError, "accepted predecessor"):
                    lineage.event()
            with patch.object(lineage, "git", side_effect=["a", lineage.EK00, " M e2e/suite.py"]):
                with self.assertRaisesRegex(ValueError, "Dirty"):
                    lineage.event()

    def test_every_inherited_d_case_is_registered(self):
        # The D runner refuses an unregistered case before it records ACL evidence.
        found = json.loads(subprocess.check_output([sys.executable, "-c", DISCOVER], cwd=D, text=True))
        registry = json.loads((D / "case-registry.json").read_text())
        known = {case for spec in registry.values() for case in spec["python_cases"]}
        self.assertEqual(len(found), len(set(found)))
        self.assertEqual(set(found) - known, set())

    def test_predecessor_runs_the_public_example_first_and_w00_is_cumulative(self):
        self.assertEqual([("ek01-public-base", "public")], profiles(True, "ek00"))
        self.assertEqual([("ek00-live", "gameplay"), ("ek01-public", "public"), ("ek01-blind", "blind")],
                         profiles(True, "candidate"))
        for lane in ("j06", "candidate"):
            self.assertEqual([("ek00-live", "gameplay")], profiles(False, lane))
        with self.assertRaises(ValueError):
            profiles(True, "j06")

    def test_address_run_requires_ek01_and_adds_to_inherited_profiles(self):
        self.assertEqual(profiles(True, "ek01", True), [("ek02-public-base", "public")])
        self.assertEqual(profiles(True, "ek00", True), profiles(True, "ek00"))
        self.assertEqual(profiles(True, "candidate", True),
                         profiles(True, "candidate") + [("ek02-address", "address")])
        parent = "d"*40
        before = "# EK02 source: pending\n"
        lineage.marker(before, before.replace("pending", parent), parent, "EK02")
        with self.assertRaises(ValueError):
            lineage.marker(before, before.replace("pending", parent), parent)
        with self.assertRaises(ValueError):
            lineage.inspect_change(":100644 100644 a b M\te2e/ek00.py", lineage.ADDRESS_PATHS)

    def test_movement_run_adds_public_pair_and_separate_world_copies(self):
        self.assertEqual(profiles(True, "ek02", True, True), [("ek03-public", "movement")])
        for lane in ("ek01", "ek00"):
            self.assertEqual(profiles(True, lane, True, True), profiles(True, lane, True))
        self.assertEqual(profiles(True, "candidate", True, True), profiles(True, "candidate", True)
                         + [("ek03-public", "movement"), ("ek03-trials", "trials")])
        with self.assertRaises(ValueError):
            profiles(True, "candidate", False, True)
        with self.assertRaises(ValueError):
            lineage.inspect_change(":100644 100644 a b M\te2e/ek02.py", lineage.MOVEMENT_PATHS)
        with self.assertRaises(ValueError):
            lineage.inspect_change(":100644 100644 a b M\te2e/ek_evidence.py", lineage.MOVEMENT_PATHS)

    def test_progress_run_preserves_the_controls_and_all_previous_lanes(self):
        self.assertEqual(profiles(True, "ek03", True, True, True),
                         [("ek04-base", "progress"), ("ek04-wheat", "wheat")])
        for lane in ("ek02", "ek01", "ek00"):
            self.assertEqual(profiles(True, lane, True, True, True), profiles(True, lane, True, True))
        self.assertEqual(profiles(True, "candidate", True, True, True), profiles(True, "candidate", True, True)
                         + [("ek04-progress", "progress"), ("ek04-wheat", "wheat"), ("ek04-boundary", "boundary")])
        with self.assertRaises(ValueError):
            profiles(True, "candidate", True, False, True)
        for path in ("e2e/ek03.py", "e2e/ek_evidence.py", "e2e/test_ek_evidence.py", "e2e/ek/review/oracle.py"):
            with self.assertRaises(ValueError):
                lineage.inspect_change(":100644 100644 a b M\t"+path, lineage.PROGRESS_PATHS)

    def test_courier_keeps_every_previous_lane_and_existing_writers(self):
        self.assertEqual(profiles(True, "ek04", True, True, True, True), [("ek05-public", "carry")])
        for lane in ("ek03", "ek02", "ek01", "ek00"):
            self.assertEqual(profiles(True,lane,True,True,True,True), profiles(True,lane,True,True,True))
        self.assertEqual(profiles(True,"candidate",True,True,True,True), profiles(True,"candidate",True,True,True)
                         + [("ek05-public","carry"), ("ek05-trials","carry-trials")])
        with self.assertRaises(ValueError):
            profiles(True,"candidate",True,True,False,True)
        for path in ("e2e/ek04.py","e2e/ek_evidence.py","e2e/ek/review/oracle.py",
                     "fabric/src/main/java/dev/aivillages/fabric/FabricLogisticsRuntime.java"):
            with self.assertRaises(ValueError):
                lineage.inspect_change(":100644 100644 a b M\t"+path, lineage.CARRY_PATHS)

    def test_a09_setup_is_pinned_and_does_not_open_the_reviewer(self):
        paths = {"e2e/generalization_support.py", "e2e/parallel_a/activity_connected.py"}
        pin = lineage.ARENA_REPAIR
        self.assertEqual(lineage.craft_paths(pin), paths)
        for other in (pin[:-1], pin+"0", lineage.CRAFT_TEST, lineage.PICKUP_REPAIR):
            self.assertFalse(paths.intersection(lineage.craft_paths(other)))
        for commit in (pin, lineage.CRAFT_TEST):
            with self.assertRaises(ValueError):
                lineage.inspect_change(":100644 100644 a b M\te2e/parallel_a/review_activity_connected.py",
                                       lineage.craft_paths(commit))

    def test_only_the_pinned_pickup_commit_can_touch_the_w05_driver(self):
        driver = ":100644 100644 a b M\te2e/ek05.py"
        pin = lineage.PICKUP_REPAIR
        self.assertEqual(lineage.inspect_change(driver, lineage.craft_paths(pin)), {"e2e/ek05.py"})
        for other in (pin[:-1], pin + "0", lineage.CRAFT_TEST):
            with self.assertRaises(ValueError):
                lineage.inspect_change(driver, lineage.craft_paths(other))
        with self.assertRaises(ValueError):
            lineage.inspect_change(driver + "\n:100644 100644 a b M\te2e/ek/review/carry.py",
                                   lineage.craft_paths(pin))

    def test_harvest_preserves_inherited_lanes_and_limits(self):
        self.assertEqual(profiles(True, "ek06", True, True, True, True, True, True), [("ek07-base","base")])
        for lane in ("ek05", "ek04", "ek03", "ek02", "ek01", "ek00", "candidate"):
            self.assertEqual(profiles(True, lane, True, True, True, True, True, True),
                             profiles(True, lane, True, True, True, True, True)
                             + ([("ek07-harvest","harvest")] if lane == "candidate" else []))
        with self.assertRaises(ValueError):
            profiles(True, "candidate", True, True, True, True, False, True)
        for path in ("e2e/ek06.py","e2e/ek05.py","e2e/ek_evidence.py","e2e/compose.yml",*lineage.CARRY_READBACK):
            with self.assertRaises(ValueError):
                lineage.inspect_change(":100644 100644 a b M\t"+path, lineage.HARVEST_PATHS)

    def test_craft_preserves_all_lanes_and_original_logistics_boundaries(self):
        self.assertEqual(profiles(True, "ek05", True, True, True, True, True), [("ek06-base","base")])
        for lane in ("ek04", "ek03", "ek02", "ek01", "ek00", "candidate"):
            self.assertEqual(profiles(True, lane, True, True, True, True, True),
                             profiles(True, lane, True, True, True, True)
                             + ([("ek06-craft", "craft")] if lane == "candidate" else []))
        with self.assertRaises(ValueError):
            profiles(True, "candidate", True, True, True, False, True)
        for path in ("e2e/ek05.py","e2e/ek_evidence.py",*lineage.CARRY_READBACK):
            with self.assertRaises(ValueError):
                lineage.inspect_change(":100644 100644 a b M\t"+path, lineage.CRAFT_PATHS)
