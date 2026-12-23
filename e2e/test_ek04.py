"""The divider can load before its saved entities do."""
import unittest
from unittest.mock import Mock

import ek04


class CompanionSetup(unittest.TestCase):
    def test_one_placement_after_load_and_wait_for_native_confirmation(self):
        worker = dict(uuid="worker", pos=[80.8,208.,70.5])
        other = dict(uuid="neighbor", pos=[80.5,208.,67.5], alive=True, noAI=False,
                     controlled=False, inventory={})
        behind = {**other, "pos":[81.5,208.,64.5]}
        h = Mock(entities={ek04.A: "worker"})
        observed = []
        def next_frame():
            observed.append("frame")
            return {"actors":[worker] + next(frames)}
        frames = iter([[], [other], [other], [behind]])
        h.snapshot.side_effect = next_frame
        def observe(predicate, reason):
            for _ in range(2):
                value = predicate()
                if value:
                    return value
            self.fail(reason)
        h.wait.side_effect = observe
        h.console.side_effect = lambda commands: observed.extend(commands)
        ek04.separate_companion(h, "neighbor")
        self.assertEqual(observed, ["frame", "frame", "tp neighbor 81.5 208 64.5", "frame", "frame"])
        h.console.assert_called_once()

    def test_never_position_the_assigned_worker(self):
        h = Mock(entities={ek04.A: "worker"})
        with self.assertRaises(AssertionError):
            ek04.separate_companion(h, "worker")
        h.console.assert_not_called()
