"""Counterexamples against the evidence reader, independent of the live case selection."""
import unittest

from oracle import Violation, stack
from progress import (AXE, DST, TICKS, TRAVEL, WHEAT, axe_stock, compare_limits, expected_outcome,
                      native_path, verify_axe, verify_wheat, wheat_stock)


class ProgressReview(unittest.TestCase):
    def test_charge_backward_crossings_but_never_poll_count(self):
        samples = [dict(call=kind, tick=t, actor="v", grounded=True, incarnation=7, feet=[x,0,0], accepted=True, goal=[4,0,0])
                   for t, (kind, x) in enumerate((("stop",0), ("start",0), ("tick",1), ("tick",1),
                                                 ("tick",0), ("stop",1)))]
        self.assertEqual(native_path(samples, "v", 3, False)["actual"], 3)
        with self.assertRaises(Violation):
            native_path(samples, "v", 2, False)
        with self.assertRaises(Violation):
            native_path(samples[:2]+samples[3:], "v", 3, False)
        samples[-1]["incarnation"] = 8
        with self.assertRaises(Violation):
            native_path(samples, "v", 3, False)

    def test_airborne_height_needs_a_landing_but_motion_and_falls_always_count(self):
        samples = [dict(call=kind, tick=t, actor="v", incarnation=7, feet=[x,y,0],
                        grounded=landed, accepted=True, goal=[4,0,0])
                   for t, (kind,x,y,landed) in enumerate([
                       ("stop",0,1,True), ("start",0,1,True), ("tick",0,2.2,False),
                       ("tick",1,2.1,False), ("tick",1,1.8,False), ("tick",1,1,True),
                       ("tick",1,2.1,False), ("tick",1,2,True), ("tick",1,1.8,False),
                       ("stop",1,0,True)])]
        proof = native_path(samples, "v", 4, False)
        self.assertEqual(proof["crossings"], [(3,(1,1,0)), (7,(1,2,0)), (8,(1,1,0)), (9,(1,0,0))])
        self.assertEqual(len(proof["rawCrossings"]), 6)
        for charge in (3, 5, 6):
            with self.assertRaises(Violation):
                native_path(samples, "v", charge, False)
        samples[2]["feet"][1] = 4
        with self.assertRaises(Violation):
            native_path(samples, "v", 4, False)

    def test_contact_requires_the_exact_actor_position_and_sample_tick(self):
        from progress import contacts
        actor = dict(uuid="v", pos=[1,1,0], grounded=False)
        frame = ({"gameTick":7}, actor)
        stop = dict(call="stop", tick=7, actor="v", feet=actor["pos"])
        tick = dict(stop, call="tick", tick=8)
        self.assertEqual([s["grounded"] for s in contacts([stop, tick], [frame])], [False, False])
        for changed in (dict(uuid="other"), dict(pos=[1.1,1,0]), dict(grounded=1), dict(grounded=None)):
            with self.assertRaises(Violation):
                contacts([tick], [(frame[0], {**actor, **changed})])
        for frames in ([], [frame, frame], [({"gameTick":8}, actor)]):
            with self.assertRaises(Violation):
                contacts([tick], frames)

    def test_unchanged_deadline_and_charges(self):
        root = {"deadline":10100,"maxima":{TICKS:1800, TRAVEL:128}}
        use = {TICKS:250,TRAVEL:33}
        job = {"allowance":root,"usage":{**use,"INSTRUCTIONS":1}}
        root["maxima"]["INSTRUCTIONS"] = 20
        attempt = {"id":"run","terminal":{"status":"SUCCEEDED"},"allowance":root,"usage":use}
        actual = {"deadlineEpochMillis":10100, "maxima":root["maxima"]}
        finished = {"usage":use,"status":"SUCCEEDED","reason":"null","run":"run","tick":250,
                    "limits":{"total":actual,"actionDeadlineMillis":15000}}
        compare_limits(job, attempt, finished, True)
        for tamper in ({"usage":{TICKS:249,TRAVEL:33}},
                       {"limits":{**finished["limits"],"total":{**actual,"deadlineEpochMillis":10101}}}):
            with self.assertRaises(Violation):
                compare_limits(job, attempt, {**finished, **tamper}, True)

    def test_refusal_does_not_complete_a_positive(self):
        attempt = {"effects":2,"credited":0,"terminal":{"status":"BLOCKED","reason":"BUDGET_EXHAUSTED",
                   "committedEffects":2}, "usage":{TRAVEL:32}}
        self.assertEqual(expected_outcome("beyond",attempt,False), "expected refusal")
        with self.assertRaises(Violation):
            expected_outcome("exact",attempt,False)
        with self.assertRaises(Violation):
            expected_outcome("beyond",{**attempt,"usage":{TRAVEL:31}},False)

    def test_receipt_cannot_hide_an_extra_axe(self):
        frames = [({"containerSlots":axe_stock(i)[0],"gameTick":i,"drops":[]},
                   {"inventory":axe_stock(i)[1]}) for i in range(4)]
        verify_axe(frames, 3)
        frames[2][0]["containerSlots"][DST] = stack(AXE,1)
        with self.assertRaises(ValueError):
            verify_axe(frames,3)

    def test_drop_or_delivery_swap(self):
        p = {"positions":[[1,2,3]],"destination":[4,5,6],"quantity":1}
        frames = [({"containerSlots":wheat_stock(p["destination"],int(i==4),False),"gameTick":i,
                    "crops":{"1,2,3":"minecraft:wheat[age=7]"} if not i else {},
                    "drops":[{"item":WHEAT,"count":1,"uuid":"a","patch":"{}"}] if i in (1,2) else []},
                   {"inventory":{WHEAT:1} if i==3 else {}}) for i in range(5)]
        verify_wheat(frames,p,3,False)
        frames[2][0]["drops"][0]["uuid"] = "b"
        with self.assertRaises(Violation):
            verify_wheat(frames,p,3,False)
