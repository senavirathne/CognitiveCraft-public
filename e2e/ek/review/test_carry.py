"""Reject convincing totals, misattribution, missing custody and false restarts."""
import copy
import unittest

import carry as c
from oracle import Violation


class Evidence(unittest.TestCase):
    def test_original_and_edit_are_not_interchangeable(self):
        positive = [c.INITIAL, c.PICKED, c.PLACED]
        edited = positive + [(6,3,0,0,6), c.PLACED]
        c.trajectory("intact",positive)
        c.trajectory("edited",edited)
        for name, sequence in (("edited",positive), ("intact",edited), ("intact",positive[::2]),
                               ("revoked",positive), ("cut",positive+positive), ("replacement",positive),
                               ("competing",positive), ("competing",[c.INITIAL,(2,11,2,8,0),(2,3,10,0,0)])):
            with self.assertRaises(Violation):
                c.trajectory(name,sequence)

    def test_revision_and_effect_are_required(self):
        proof = {"intent":"original", "result":"deposit", "phase":"RESULT", "effect":"hash"}
        dest = c.SITES[1]
        markers = {dest:({"incarnation":"original","revision":1},proof)}
        state = dict(incarnation="original",revision=1,marker=c.canonical(proof).decode())
        def check(edited):
            c.revisions({dest:{"cognitivecraft_deposit_evidence":c.canonical(state)}},markers,edited)
        check(False)
        with self.assertRaises(Violation):
            check(True)
        state["revision"] += 3
        check(True)
        with self.assertRaises(Violation):
            check(False)
        for k,v in (("incarnation","new"), ("revision",0), ("marker",'{"phase":"RESULT"}')):
            previous = state[k]
            state[k] = v
            with self.assertRaises(Violation):
                check(True)
            state[k] = previous

    def test_slot_identity_and_components(self):
        case = dict(players={c.A:"alice",c.B:"bob"},actors={c.A:"ada",c.B:"bea"},item=c.PUBLIC)
        ada = dict(uuid="ada", slots=c.held(c.PUBLIC,c.A,7), inventory={c.PUBLIC:7},alive=True,noAI=False,baby=False)
        bea = dict(ada,uuid="bea",slots=[],inventory={})
        row = dict(actors=[ada,bea],players={p:dict(survival=True,slots=[]) for p in case["players"].values()},
                   containerSlots=c.containers("revoked",c.PUBLIC,c.PICKED),drops=[])
        self.assertEqual(c.participant(row,case,"revoked"),c.PICKED)
        for slots in (c.stack(c.PUBLIC,7),c.stack(c.PUBLIC,3)+c.stack(c.PUBLIC,4,2),
                      [dict(i, patch="{changed}") for i in ada["slots"]]):
            changed = copy.deepcopy(row)
            changed["actors"][0]["slots"] = slots
            with self.assertRaises(Violation):
                c.participant(changed,case,"revoked")
        ada["slots"] = c.stack(c.PUBLIC,7)
        self.assertEqual(c.participant(row,case,"revoked",True),c.PICKED)
        row["drops"] = c.stack(c.PUBLIC,1)
        with self.assertRaises(Violation):
            c.participant(row,case,"revoked",True)

    def test_kill_does_not_exempt_a_connect_child_or_clean_exit(self):
        first = {"time":2000, "pid":12}
        start = '12 1.0 execve("/opt/java/openjdk/bin/java", [], 0x1) = 0\n'
        self.assertEqual(c.killed_trace(start,first=first,fresh=False)["exit"], "SIGKILL")
        for extra in ("12 2.1 connect(3, htons(11434)) = -1", "13 2.1 execve(0) = 0",
                      "12 2.1 +++ exited with 0 +++", "12 2.1 detached", "13 1.5 execve(1) = 0"):
            with self.assertRaises(ValueError):
                c.killed_trace(start+extra+"\n",first=first,fresh=False)

    def test_partial_images_need_original_marker_and_must_exclude_a_saved_deposit(self):
        source, dest = c.SITES
        saved = {"incarnation":"s","revision":1,"marker":"{}"}
        people = {"carrier":{}, source:{"cognitivecraft_deposit_evidence":c.canonical(saved)}, dest:{}}
        markers = {source:({"incarnation":"s","revision":1},{})}
        c.pending(people,markers,"carrier",(6,3,2,0,0))
        for vector in (c.INITIAL, c.PLACED, (10,7,2,0,0)):
            with self.assertRaises(Violation):
                c.pending(people,markers,"carrier",vector)
        people[dest]["cognitivecraft_deposit_evidence"] = c.canonical(saved)
        with self.assertRaises(Violation):
            c.pending(people,markers,"carrier",(6,3,2,0,0))
