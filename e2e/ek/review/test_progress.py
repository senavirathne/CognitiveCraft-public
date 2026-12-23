"""Counterexamples against the evidence reader, independent of the live case selection."""
import unittest

import progress

from movement import movement_traffic
from oracle import Violation, sha, stack
from progress import (AXE, DST, TICKS, TRAVEL, WHEAT, axe_stock, compare_limits, expected_outcome,
                      native_path, verify_axe, verify_wheat, wheat_stock)


class ProgressReview(unittest.TestCase):
    def test_idle_contact_cannot_count_as_a_gateway_path(self):
        samples = [dict(call=call, tick=tick, actor="v", incarnation=10, feet=[x,208,73.48],
                        grounded=True, accepted=True)
                   for tick, (call,x) in enumerate((("stop",79.138), ("tick",79.971),
                                                    ("tick",80.041), ("stop",80.769)))]
        for legacy in (False, True):
            with self.assertRaisesRegex(Violation, "missing path acceptance"):
                native_path(samples, "v", 1, legacy)

    def test_prevent_the_second_villager_from_pushing_the_worker(self):
        other = dict(uuid="b", pos=[81.5,208.,64.5], alive=True, noAI=False, controlled=False, slots=[])
        worker = dict(uuid="a", pos=[79.138,208.,73.48])
        def check(actor):
            return progress.axe_companion([[dict(actors=[actor, worker]),worker]],
                                          [["first","a"],["second","b"]])
        for change in (dict(pos=[78.535,208.,73.496]), dict(noAI=True), dict(alive=False),
                       dict(controlled=True), dict(uuid="substitute"), dict(slots=[{}])):
            with self.subTest(change=change), self.assertRaises(Violation):
                check({**other, **change})
        self.assertEqual(check(other), "b")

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


class StartupTrace(unittest.TestCase):
    first = {"pid": 21, "time": 1234550}
    launch = '21 1234.5 execve("/opt/java/openjdk/bin/java", ["java"], 0x0) = 0\n'
    stop = "21 1234.6 +++ exited with 0 +++\n"
    helper = ('32 1234.51 execve("/opt/java/openjdk/lib/jspawnhelper", '
              '["/opt/java/openjdk/lib/jspawnhelper", "25.0.4.1+1-LTS", "129:130:132"], '
              '0x123 /* 17 vars */) = 0\n')
    lookup = '32 1234.52 execve("/usr/bin/cpuid", ["cpuid", "-1r"], 0x321 /* 1 var */'
    result = ") = -1 ENOENT (No such file or directory)\n"
    begin = lookup + " <unfinished ...>\n"
    resume = "32 1234.53 <... execve resumed>" + result
    exit = "32 1234.54 +++ exited with 255 +++\n"

    def trace(self, fragment):
        return self.launch + self.helper + fragment + self.exit + self.stop

    def test_thread_exit_between_halves_of_one_failed_lookup(self):
        other = "51 1234.525 +++ exited with 0 +++\n"
        full = self.trace(self.lookup + self.result + other)
        raw = self.trace(self.begin + other + self.resume)
        normal = movement_traffic(full, self.first)
        proof = movement_traffic(raw, self.first)
        self.assertEqual(normal["startupProbes"], proof["startupProbes"])
        self.assertEqual(1, proof["startupProbes"][0]["failedLookups"])
        self.assertEqual(0, proof["connectAttempts"])
        self.assertEqual(sha(raw.encode()), proof["traceSha256"])
        self.assertEqual(normal["traceSha256"], proof["joinedTraceSha256"])
        self.assertEqual([{"pid":32, "start":3, "resume":5}], proof["joins"])

    def test_two_pending_lookups_preserve_interleaved_inference_attempt(self):
        def other(line):
            return line.replace("32 ", "45 ", 1)
        raw = self.trace(other(self.helper) + self.begin + other(self.begin) +
                         self.resume + other(self.resume) + other(self.exit))
        proof = movement_traffic(raw, self.first)
        self.assertEqual({32,45}, {p["pid"] for p in proof["startupProbes"]})
        call = "22 1234.525 connect(12, {sa_family=AF_INET6, sin6_port=htons(11434)}, 28) = -1 ECONNREFUSED\n"
        with self.assertRaisesRegex(ValueError, "Unexpected inference connection"):
            movement_traffic(raw.replace(self.resume, call + self.resume), self.first)

    def test_incomplete_late_and_mismatched_pairs_fail_closed(self):
        a, b = self.begin, self.resume
        for fragment in (a, b, a+b+b, a+a+b, a+self.exit+b, a+self.helper+b,
                         a+b.replace("32 ", "61 "), a+b.replace("1234.53", "1234.519"),
                         a+b.replace("1234.53", "1234.55"), a+b.replace("execve ", "execveat "),
                         a.replace("cpuid", "unknown")+b, a.replace("execve(", "execveat(")+b,
                         a+b.replace(self.result, ") = 0\n"), a+b.replace("ENOENT", "EACCES")):
            with self.subTest(fragment=fragment), self.assertRaises(ValueError):
                movement_traffic(self.trace(fragment), self.first)
