"""Regression controls for evidence transport and exact candidate identity."""
import json
from pathlib import Path
import tempfile
import subprocess
from unittest.mock import patch
import unittest

from e2e.parallel_i00.campaign import PROFILE
from e2e.parallel_i00.campaign_review import HELD_OUT_PROFILE, aggregate, verify_review
from e2e.parallel_i00.frozen_campaign import controls_for, held_out, material_controls, original, shard
from e2e.parallel_i00.gameplay import NativeGameplay, ready_kernel, startup_failure


class ImageSetupTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.harness = object.__new__(NativeGameplay)
        self.harness.root = Path(work.name)
        self.harness.project = "single"
        self.harness.env = {"COMPOSE_PROFILES": "ai"}
        self.ok = subprocess.CompletedProcess([], 0, "", "")
        self.reset = subprocess.CompletedProcess([], 1, "",
            'failed to copy: httpReadSeeker: failed open: failed to do request: '
            'Get "https://registry.invalid/object?signature=private": read: connection reset by peer')
        self.pull = ["pull", "--policy", "missing", "ollama"]
        self.launch = ["up", "-d", "ollama"]
        module = "e2e.parallel_i00.gameplay."
        self.run = self.enterContext(patch(module + "subprocess.run"))
        self.sleep = self.enterContext(patch("time.sleep"))

    def test_download_can_resume_but_service_starts_once(self):
        self.run.side_effect = [self.reset, self.ok, self.ok]
        self.harness.compose(*self.launch)
        first, second, start = self.run.call_args_list
        self.assertEqual(self.pull, first.args[0][-4:])
        self.assertEqual(first.args, second.args)
        self.assertEqual(self.launch, start.args[0][-3:])
        self.assertEqual(first.args[0][:-4], start.args[0][:-3])
        self.sleep.assert_called_once_with(5)
        log = (self.harness.root / "docker.log").read_text()
        self.assertIn("connection reset by peer", log)
        self.assertNotIn("signature=private", log)

    def test_permanent_error_or_persistent_disconnect_never_starts_service(self):
        for failure, attempts in [(subprocess.CompletedProcess([], 1, "", "no space left"), 1), (self.reset, 4)]:
            self.run.reset_mock()
            self.run.return_value = failure
            with self.assertRaises(RuntimeError):
                self.harness.compose(*self.launch)
            self.assertEqual(attempts, self.run.call_count)
            self.assertTrue(all(c.args[0][-4:] == self.pull for c in self.run.call_args_list))

    def test_a_service_or_game_failure_never_repeats_the_operation(self):
        for command in (self.launch, ["up", "-d", "minecraft"], ["exec", "-T", "ollama", "list"]):
            self.run.reset_mock()
            self.run.side_effect = [self.ok, self.reset] if command == self.launch else [self.reset]
            with self.assertRaises(RuntimeError):
                self.harness.compose(*command)
            self.assertEqual(1, sum(c.args[0][-len(command):] == command for c in self.run.call_args_list))
        self.sleep.assert_not_called()

    def test_image_setup_and_service_share_the_original_deadline(self):
        now = [1000.]
        def elapsed(*a, **kw):
            now[0] += 398
            return self.reset
        self.run.side_effect = elapsed
        with patch("time.monotonic", side_effect=lambda: now[0]):
            with self.assertRaises(subprocess.TimeoutExpired):
                self.harness.compose(*self.launch)
        self.assertEqual(1, self.run.call_count)
        self.sleep.assert_not_called()


class NativeGameplayReviewTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)
        self.identity = {"source": "1" * 40, "tree": "2" * 40, "productionSha256": "3" * 64,
                         "run": "4", "attempt": "1"}

    def report(self, path, profile, definitions, **fields):
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [{"id": case["id"], "status": "PASS", "resultSha256": "5" * 64} for case in definitions]
        path.write_text(json.dumps({**self.identity, **fields, "profile": profile,
          "status": "PASS_INDEPENDENT_NATIVE_REVIEW", "requiredCases": len(rows), "cases": rows}))

    def test_gathering_keeps_prior_legacy_and_idle_citizens_out_of_the_break_path(self):
        from e2e.parallel_i00.campaign import OriginalCampaign
        from unittest.mock import patch

        h = object.__new__(OriginalCampaign)
        h.subjects = [("first", "a"), ("second", "b")]
        h.legacy_entity = "bread"
        h.actions_active = False
        stale = {"actors": [{"uuid": "bread", "pos": [69.7, 209, 65.9]}]}

        def observe(probe, *args):
            self.assertFalse(probe())
            h.snapshot = lambda: current
            return probe()

        h.wait = observe
        commands = []
        h.console = commands.extend
        with patch("e2e.parallel_i00.campaign.NativeGameplay.prepare", return_value={}):
            for index, worker, idle in ((0, "a", "b"), (1, "b", "a")):
                commands.clear()
                h.entities = {"PlayerA": worker}
                h.snapshot = lambda: stale
                current = {"actors": [{"uuid": worker, "pos": [66.5, 208, 67.5]},
                                      {"uuid": idle, "pos": [83.5, 208, 64.5]},
                                      {"uuid": "bread", "pos": [83.5, 208, 68.5]}]}
                self.assertIs(current, h.prepare({"mode": "compose", "worldLogs": 4, "actor": index}))
                moves = [cmd.split() for cmd in commands if cmd.startswith("tp ")]
                self.assertEqual({idle, "bread"}, {cmd[1] for cmd in moves})
                self.assertEqual(2, len({tuple(cmd[2:]) for cmd in moves}))
                self.assertTrue(all(cmd.startswith(("tp ", "fill ")) for cmd in commands))
                for cmd in commands:
                    if cmd.startswith("fill "):
                        _, x, y, z, u, v, w, block = cmd.split()
                        self.assertEqual("minecraft:glass", block)
                        self.assertTrue(82 <= int(x) <= int(u) <= 84)
                        self.assertTrue(63 <= int(z) <= int(w) <= 70)
                        self.assertEqual((208,209), (int(y),int(v)))
            commands.clear()
            h.prepare({"mode": "compose", "worldLogs": 0, "actor": 1})
            h.prepare({"mode": "recipe", "dynamic": "competing-actors", "worldLogs": 4, "actor": 1})
            self.assertEqual([], commands)
            h.actions_active = True
            with self.assertRaises(AssertionError):
                h.prepare({"mode": "compose", "worldLogs": 4, "actor": 1})
            self.assertEqual([], commands)

    def test_admission_keeps_only_the_idle_villager_out_of_the_work_area(self):
        from e2e.parallel_i00.walkthrough import AdmissionHarness
        from unittest.mock import patch

        harness = object.__new__(AdmissionHarness)
        harness.subjects = [("ada", "worker"), ("mira", "bystander")]
        harness.entities = {"PlayerA": "worker"}
        harness.actions_active = False
        commands = []
        harness.console = commands.extend
        harness.snapshot = lambda: {}
        with patch("e2e.parallel_i00.walkthrough.NativeGameplay.prepare"):
            harness.prepare({"actor": 0})
            self.assertEqual(["tp bystander 80.5 208 67.5"], [c for c in commands if c.startswith("tp ")])
            self.assertFalse(any("worker" in c or "NoAI" in c for c in commands))
            walls = set()
            for cmd in commands:
                if cmd.startswith("fill "):
                    _, x1, y1, z1, x2, y2, z2, block = cmd.split()
                    self.assertEqual("minecraft:glass", block)
                    walls.update((x,y,z) for x in range(int(x1),int(x2)+1)
                                 for y in range(int(y1),int(y2)+1) for z in range(int(z1),int(z2)+1))
            self.assertEqual({(x,y,z) for x in range(79,82) for y in (208,209) for z in range(66,69)
                              if (x,z) != (80,67)}, walls)
            harness.release_bystander()
            self.assertEqual("fill 79 208 66 81 209 68 minecraft:air replace minecraft:glass", commands[-1])
            harness.actions_active = True
            with self.assertRaises(AssertionError):
                harness.prepare({"actor": 0})
            with self.assertRaises(AssertionError):
                harness.release_bystander()

    def test_missing_generation_counter_does_not_hide_failed_native_kernel(self):
        self.assertFalse(ready_kernel({"needleCalls": 0, "kernelLoading": True}))
        self.assertTrue(ready_kernel({"needleCalls": 0, "generationCalls": 0}))
        self.assertFalse(ready_kernel({"needleCalls": 0, "generationCalls": True}))
        log = ("[15:30:03] [Server thread/ERROR]: CognitiveCraft kernel disabled\n"
               "Caused by: java.lang.IllegalArgumentException: Owner registration\n"
               "  at knot//dev.aivillages.fabric.KernelSession.lambda$new$2(KernelSession.java:344)\n"
               "[15:30:03] [Server thread/INFO]: Done\n")
        failure = startup_failure(log)
        self.assertIn("Owner registration", failure)
        self.assertIn("KernelSession.java:344", failure)
        self.assertNotIn("Done", failure)

    def test_frozen_denominators_reject_duplicate_later_cases_and_other_attempts(self):
        frozen, later = original(), held_out()["cases"]
        campaign, extra = self.directory / "campaign", self.directory / "later/review.json"
        shards = [shard(frozen, index, 6) for index in range(6)]
        self.assertEqual([len(rows) for rows in shards], [62, 61, 57, 30, 62, 62])
        controls = material_controls()
        for index, cases in enumerate(shards):
            witnesses = [{"id": c["id"], "status": "PASS", "cohort": c["cohort"], "originalId": c["originalId"],
                          "nativeQuantities": c["expected"], "resultSha256": "6" * 64} for c in controls_for(cases, controls)]
            self.report(campaign / str(index) / "review.json", PROFILE, cases, shardIndex=index, shardCount=6,
                        materialControls=witnesses)
        self.report(extra, HELD_OUT_PROFILE, later)
        value = aggregate(campaign, 6, extra, self.identity)
        self.assertEqual(value["status"], "PASS_INDEPENDENT_CAMPAIGN_REVIEW")
        self.assertEqual(value["materialControls"]["verifiedCases"], 12)
        self.assertEqual([value["original"][key] for key in ("verifiedDevelopment", "verifiedHeldOut", "verifiedHistoricalGaps")], [316, 18, 42])
        self.report(extra, HELD_OUT_PROFILE, later[:-1] + later[:1])
        self.assertEqual(aggregate(campaign, 6, extra, self.identity)["laterHeldOut"]["status"], "FAIL_REVIEW")
        self.report(extra, HELD_OUT_PROFILE, later, attempt="2")
        self.assertEqual(aggregate(campaign, 6, extra, self.identity)["status"], "FAIL_REQUIRED_CAMPAIGN")
        self.report(extra, HELD_OUT_PROFILE, later)
        path = campaign / "0/review.json"
        incomplete = json.loads(path.read_text())
        incomplete["materialControls"].pop()
        path.write_text(json.dumps(incomplete))
        self.assertEqual(aggregate(campaign, 6, extra, self.identity)["status"], "FAIL_REQUIRED_CAMPAIGN")

    def test_an_original_positive_recipe_refusal_cannot_pass(self):
        case = next(case for case in original() if case["mode"] == "recipe" and not case.get("dynamic"))
        path = self.directory / "review.json"
        self.report(path, PROFILE, [case])
        value = json.loads(path.read_text())
        value["cases"][0]["status"] = "PASS_EXPECTED_REFUSAL"
        path.write_text(json.dumps(value))
        with self.assertRaises(AssertionError):
            verify_review(path, PROFILE, [case], self.identity)
