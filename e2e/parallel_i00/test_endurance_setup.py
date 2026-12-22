"""Keep the single-worker interruption separate from both idle admissions."""
import unittest
from unittest.mock import Mock, patch

from e2e.parallel_i00.endurance import EnduranceHarness


class PinSetupTests(unittest.TestCase):
    def setUp(self):
        self.h = object.__new__(EnduranceHarness)
        self.h.entities = {"PlayerA":"reserve", "PlayerB":"second"}
        self.h.prelude_workers = ("first", "second")
        self.h.family = "pinned-original"
        self.h.actions_active = False
        self.h.console = Mock()
        self.h.event = Mock()
        self.h.wait = lambda check, *args: check()
        self.unrelated = self.enterContext(patch("activity.ActivityHarness.prepare_unrelated"))

    def test_only_idle_actors_can_be_moved_before_work(self):
        self.h.snapshot = lambda: self.frame()
        self.h.prepare_unrelated()
        self.unrelated.assert_called_once()
        self.h.console.assert_called_once()
        commands, = self.h.console.call_args.args
        self.assertEqual([s for s in commands if s.startswith("tp ")],
                         ["tp first 83.5 208 64.5", "tp second 83.5 208 68.5"])
        self.assertEqual(len(commands), 10)
        for line in commands:
            if not line.startswith("tp "):
                self.assertRegex(line, r"^fill 8[234] 208 6[3-9] 8[234] 209 6[3-9] minecraft:glass$")

    @staticmethod
    def frame():
        actors = [{"uuid":name, "pos":pos, "alive":True, "baby":False, "controlled":False, "noAI":False}
                  for name,pos in [("first",[83.5,208,64.5]), ("second",[83.5,208,68.5]),
                                   ("reserve",[67.5,208,68.5])]]
        blocks = {f"{x},208,{z}":"Block{minecraft:glass}" for x in range(82,85) for z in range(63,70)
                  if x != 83 or z not in (64,68)}
        return {"actors":actors,"blocks":blocks,"gameTick":123}

    def test_stale_position_missing_wall_and_disabled_ai_are_not_evidence(self):
        for change in ("pos", "noAI", "controlled", "missing wall", "worker inside"):
            frame = self.frame()
            if change == "pos":
                frame["actors"][1]["pos"] = [70.49,208,67.52]
            elif change == "missing wall":
                del frame["blocks"]["82,208,65"]
            elif change == "worker inside":
                frame["actors"][2]["pos"] = [83.5,208,64.5]
            else:
                frame["actors"][1][change] = True
            self.assertFalse(self.h.pin_separated(frame), change)

    def test_no_active_or_substituted_worker_can_be_parked(self):
        for active,ids in [(True,("first","second")), (False,("reserve","second")),
                           (False,("first","first")), (False,("first","other"))]:
            self.h.actions_active = active
            self.h.prelude_workers = ids
            with self.assertRaises(AssertionError):
                self.h.prepare_unrelated()
        self.h.console.assert_not_called()
        self.unrelated.assert_not_called()
