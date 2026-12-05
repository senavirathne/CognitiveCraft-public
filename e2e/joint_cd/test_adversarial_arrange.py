import re
import unittest

import adversarial


class Recorder:
    """Stands in for the adversarial harness and records what each case arranges."""

    def __init__(self):
        self.lines = []

    def arrange(self, lines):
        self.lines.extend(lines)

    def __getattr__(self, name):
        return lambda *args, **kwargs: ""


class SamePositionReplacementTest(unittest.TestCase):
    def test_the_destroyed_chest_leaves_no_loose_logs(self):
        # J06 attempt 6: PlayerA, 1.4 blocks away, picked up the destroyed chest's 10 logs,
        # which the conservation check had counted as drops.
        h = Recorder()
        adversarial.same_position_replacement(h, {"storage": ["s", "d"], "carrier": "c"})
        destroy = next(i for i, line in enumerate(h.lines) if line.startswith("setblock 2 201 8") and line.endswith("destroy"))
        cleared = [i for i, line in enumerate(h.lines)
                   if re.fullmatch(r"kill @e\[type=minecraft:item,x=2,y=201,z=8,distance=\.\.\d+\]", line)]
        self.assertTrue(cleared and cleared[0] > destroy, h.lines)


class CompetingCouriersTest(unittest.TestCase):
    def test_a_refused_second_courier_is_recorded_not_awaited(self):
        # J06 attempt 6: the second courier was refused with BUDGET_EXHAUSTED and the client waited for admission.
        class Couriers(Recorder):
            players = {adversarial.A: "pa", adversarial.B: "pb"}
            finals = []

            def submit(self, player, mode, arguments, proposal):
                return "11111111-1111-1111-1111-111111111111"

            def command(self, player, text, expected):
                self.expected = expected
                return "Logistics admitted=false job=- reason=BUDGET_EXHAUSTED"

            def final(self, root, *args, **kwargs):
                self.finals.append(root)
                return {"state": "SUCCEEDED"}

        h = Couriers()
        ids = {"storage": ["s", "d"], "carrier": "c", "citizens": {adversarial.B: "bea"},
               "entities": {adversarial.B: "e"}}
        first, facts = adversarial.competing_couriers(h, ids)
        self.assertRegex("Logistics admitted=false job=- reason=BUDGET_EXHAUSTED", h.expected)
        self.assertEqual([first], h.finals)
        self.assertEqual("Logistics admitted=false job=- reason=BUDGET_EXHAUSTED", facts["second_admission"])


if __name__ == "__main__":
    unittest.main()
