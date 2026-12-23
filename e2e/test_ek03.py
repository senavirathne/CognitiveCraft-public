"""An owner must catch the outbound crossing even when the player's walk takes longer."""
import unittest
from unittest.mock import patch

import ek03


class ReplacementSubmitted(Exception):
    pass


class Passage:
    def __init__(self, finish, cargo=False):
        self.finish = finish
        self.cargo = cargo
        self.x = 2
        self.cancelled = False
        self.calls = []
        self.arrived = False
        self.citizens = {ek03.A: "citizen"}
        self.entities = {ek03.A: "worker"}

    def release_gate(self):
        pass

    def walk(self, player, target, reach, on_step=None):
        for x in range(3, self.finish + 1):
            self.x = x
            if on_step:
                on_step()
        self.arrived = True

    def wait(self, predicate, reason, timeout):
        for x in range(self.x, 15):
            self.x = x
            result = predicate()
            if result:
                return result
        raise AssertionError(reason)

    def job_view(self, player, job):
        return {"state": "CANCELLED" if self.cancelled else "ACTIVE", "attempts": [{"id": "old"}]}

    def motion(self):
        return [{"controller": "old", "path": 12, "done": False, "feet": [self.x, 201, 11]}]

    def command(self, player, text, pattern):
        self.calls.append((player, text.split()[2], self.x))

    def cancel_job(self, player, job):
        self.calls.append((player, "cancel", self.x))
        self.cancelled = True

    def snapshot(self):
        return {"knownPlayers": {ek03.B: {"jobs": {}}}}

    def container(self, source, item):
        return 0 if self.cargo else 1

    def submit(self, harness, stores, mode):
        if mode == "transfer-existing":
            return "shipment"
        if not (self.arrived and self.cancelled):
            raise AssertionError("Replacement raced the owner's walk or cancellation")
        raise ReplacementSubmitted()


class HandoverTest(unittest.TestCase):
    def play(self, case, harness):
        evidence = {"stores": ["from", "to"]}
        with patch.object(ek03, "submit", harness.submit), patch.object(ek03, "observed", lambda h: h.motion()):
            ek03.handover(harness, evidence, case, {"endpoint": [1, 201, 10], "cancelAt": 10})

    def test_interventions_can_precede_the_end_of_the_walk(self):
        for finish in (2, 6, 12, 14):
            with self.subTest(finish=finish):
                h = Passage(finish)
                with self.assertRaises(ReplacementSubmitted):
                    self.play("foreign", h)
                self.assertEqual(h.calls, [(ek03.B, "logistics", 3), (ek03.B, "job-cancel", 3),
                                           (ek03.A, "cancel", 11)])

    def test_reconnect_has_only_the_owner_intervention(self):
        h = Passage(14)
        with self.assertRaises(ReplacementSubmitted):
            self.play("reconnect", h)
        self.assertEqual(h.calls, [(ek03.A, "cancel", 11)])

    def test_return_trip_is_never_a_substitute_for_the_outbound_crossing(self):
        h = Passage(12, cargo=True)
        with self.assertRaisesRegex(AssertionError, "withdrawal"):
            self.play("foreign", h)
        self.assertEqual(h.calls, [])
