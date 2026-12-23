"""Synthetic attacks on the native custody checks, without any live draw."""
from copy import deepcopy
import unittest

import harvest as h
from oracle import Violation, stack


def scene():
    point=[6.5,201,5.5]
    worker=dict(uuid="worker",pos=point,alive=True,baby=False,noAI=False,slots=[],inventory={},controlled=True,
                wet=False,grounded=True,effects=0,emptyHands=True)
    source=dict(block=h.PUBLIC,natural=True,speed=2,requiresTool=False,blockEntity=False)
    foreign=dict(uuid="foreign",item=h.PUBLIC,count=2,owner="b",patch="{}",pos=point)
    f=dict(gameTick=0,actors=[worker,dict(uuid="other",inventory={})],players={
        p:dict(survival=True,slots=[]) for p in ("a","b")},mobGriefing=True,blockDrops=True,
        nativeBlocks={h.TARGET:source,h.NEIGHBOR:dict(source,block=h.OAK)},drops=[foreign],containerSlots={h.DEST:[]})
    frames=[]
    for i in range(80):
        f["gameTick"]=i
        if i==60:
            source["block"]="minecraft:air"
            f["drops"].append(dict(foreign,owner="worker",uuid="owned",count=1,delayed=True))
        if i==71:
            f["drops"].pop()
            worker.update(slots=stack(h.PUBLIC,1),inventory={h.PUBLIC:1})
        if i==79:
            worker.update(pos=[9.5,201,7.5],slots=[],inventory={})
            f["containerSlots"][h.DEST]=stack(h.PUBLIC,1)
        frames.append(deepcopy(f))
    return frames


def readback(frames):
    return h.delivery(frames,{h.A:"a",h.B:"b"},"worker",h.PUBLIC,h.OAK,"lesson")


class PhysicalEvidence(unittest.TestCase):
    def setUp(self):
        self.frames=scene()
        for f in self.frames:
            f["drops"].pop(0)

    def test_complete_custody_and_wind_up(self):
        self.assertEqual(readback(self.frames)["changes"],[60,71,79])
        with self.assertRaises(Violation):
            readback(self.frames[1:])

    def test_a_single_wrong_frame_invalidates_credit(self):
        tests=[
            (5,lambda f:f["actors"][0].update(emptyHands=False)),
            (23,lambda f:f["nativeBlocks"][h.TARGET].update(requiresTool=True)),
            (32,lambda f:f.update(mobGriefing=False)),
            (47,lambda f:f["actors"][0].update(pos=[3,201,5])),
            (63,lambda f:f["drops"][0].update(uuid="swapped")),
            (68,lambda f:f["drops"][0].update(owner="b")),
            (72,lambda f:f["nativeBlocks"][h.NEIGHBOR].update(block="minecraft:air")),
            (74,lambda f:f["actors"][0].update(inventory={},slots=[])),
            (79,lambda f:f["containerSlots"].update({h.DEST:stack(h.PUBLIC,2)})),
        ]
        for i,mutate in tests:
            frames=deepcopy(self.frames)
            mutate(frames[i])
            with self.subTest(at=i),self.assertRaises(Violation):
                readback(frames)

    def test_fused_inventory_gain_cannot_pass(self):
        with self.assertRaises(Violation):
            readback(self.frames[:60]+self.frames[71:])

    def test_foreign_entity_and_owner_must_both_remain(self):
        frames=scene()
        for f in frames:
            f["containerSlots"][h.DEST]=stack(h.PUBLIC,1)
            for d in f["drops"]:
                d["item"]="test:log"
            f["nativeBlocks"][h.TARGET]["block"]="test:log" if f["gameTick"]<60 else "minecraft:air"
            if f["actors"][0]["inventory"]:
                f["actors"][0].update(inventory={"test:log":1},slots=stack("test:log",1))
        frames[-1]["containerSlots"][h.DEST]+=stack("test:log",1,1)
        def verify():
            return h.delivery(frames,{h.A:"a",h.B:"b"},"worker","test:log",h.OAK,"foreign")
        self.assertEqual(verify()["foreign"],["foreign"])
        frames[-1]["drops"][0]["owner"]="worker"
        with self.assertRaises(Violation):
            verify()

    def test_move_needs_the_original_drop_and_an_unchanged_source(self):
        for f in self.frames:
            tick=f["gameTick"]
            f["time"]=tick*50
            f["containerSlots"][h.DEST]=stack(h.PUBLIC,1)
            f["nativeBlocks"]["6,199,3"]={"state":"powered=true" if tick>=68 else "powered=false"}
            f["nativeBlocks"]["6,200,5"]={"block":"minecraft:piston_head" if tick>=68 else "minecraft:air"}
            if 63<=tick<68:
                f["drops"][0]["pos"]=[6.5,200,5.5]
            if f["gameTick"]<60:
                f["nativeBlocks"][h.TARGET]["block"]="test:log"
            for d in f["drops"]:
                d["item"]="test:log"
            if f["actors"][0]["inventory"]:
                f["actors"][0].update(inventory={"test:log":1},slots=stack("test:log",1))
        self.frames[-1]["containerSlots"][h.DEST]+=stack("test:log",1,1)

        def inspect():
            return h.delivery(self.frames,{h.A:"a",h.B:"b"},"worker","test:log",h.OAK,"moved")

        self.assertEqual(inspect()["liftTimes"],[3150,3400])
        self.frames[66]["nativeBlocks"][h.TARGET]["block"]="minecraft:piston_head"
        with self.assertRaises(Violation):
            inspect()
        self.frames[66]["nativeBlocks"][h.TARGET]["block"]="minecraft:air"
        self.frames[67]["drops"][0]["uuid"]="other"
        with self.assertRaises(Violation):
            inspect()


class ContestedOrders(unittest.TestCase):
    def setUp(self):
        usage=dict(CALLS=1,ELAPSED_TICKS=28,TRAVEL_BLOCKS=4)
        reason="RESOURCE_MISSING"
        end=dict(status="BLOCKED",committedEffects=0,reason=reason)
        attempt=dict(id="run",worker=dict(entity="w"),generation=1,usage=usage.copy(),
                     uncertain=False,credited=0,effects=0,resourceReceipts=[],terminal=end)
        state=dict(id="order",reason=reason,state="WAITING",generation=1)
        self.job=dict(state,submission="run",children=[],request=dict(principal="p"),
                      attempts=[attempt],usage=usage)
        self.ticket=dict(run="run",view=dict(responsibility=dict(state,submissionId="run"),
                         marker=dict(phase="TERMINAL",outcome="BLOCKED",reason=reason,
                                     modelCalls=0,id="run",effects=0)))

    def verify(self,lane):
        h.check_blocked(lane,self.job,self.ticket,{h.A:"p"},"w")

    def test_pre_dispatch_failure_and_closed_attempt_are_distinct(self):
        self.verify("contest")
        with self.assertRaises(Violation):
            self.verify("missing")
        self.job.update(state="FAILED",generation=0,attempts=[],usage={})
        self.ticket["view"]["responsibility"].update(state="FAILED",generation=0)
        self.verify("missing")
        with self.assertRaises(Violation):
            self.verify("contest")

    def test_charges_and_zero_credit_survive_contention(self):
        original=deepcopy(self.job)
        for key,value in (("credited",1),("effects",1),("uncertain",True),("worker",dict(entity="other")),
                          ("resourceReceipts",[{}]),("usage",dict(CALLS=1,ELAPSED_TICKS=28))):
            self.job=deepcopy(original)
            self.job["attempts"][0][key]=value
            with self.subTest(field=key),self.assertRaises(Violation):
                self.verify("contest")
        self.job=original
        self.ticket["view"]["responsibility"]["state"]="FAILED"
        with self.assertRaises(Violation):
            self.verify("contest")


class NativeEvidence(unittest.TestCase):
    def test_replaced_or_repeated_event_is_not_a_saved_harvest(self):
        from unittest.mock import patch
        prior=dict(intent=dict(key=dict(attempt="lesson",root="prior")),
                   result=dict(actor={"revision":5},receipt=dict(principal="a",drops=["old"])),
                   verification=dict(outcome="SAVED_COMPLETE"))
        intent=dict(key=dict(root="j",step="j",attempt="run",ordinal=1,generation=1,world="w"),
                    operation="break",actorBefore={"revision":5})
        receipt=dict(id="r",batch="b",operation="break",run="run",actor=dict(entity="worker"),
                     principal="a",domain="a",item="test:log",quantity=1,dropIds=["new"])
        observed=dict(receipt,drops=["new"],entity="worker",world="w",sourceBlock=[6,201,5],
                      destination=[9,201,7])
        cut=dict(intent=intent,result=dict(intent=h.sha(h.canonical(intent)),receipt=observed,
                 live="COMPLETE",failure="",actor={"revision":5}))
        job=dict(id="j",submission="run",generation=1,request=dict(principal="a"),
                 attempts=[dict(resourceReceipts=[receipt])])
        data={"harvest":[prior,cut],"pickup":[prior],"deposit":[prior]}
        def verify():
            with patch.object(h,"journal",lambda w,k:data[k]):
                return h.native_prefix(None,job,"changed",1)
        self.assertEqual(verify()["receipts"],["r"])
        data["harvest"].append(cut)
        with self.assertRaises(Violation):
            verify()
        data["harvest"].pop()
        observed["drops"]=["old"]
        with self.assertRaises(Violation):
            verify()
        observed["drops"]=["new"]
        prior["result"]["actor"]["revision"]=6
        with self.assertRaises(Violation):
            verify()
        prior["result"]["actor"]["revision"]=5
        intent["actorBefore"]["incarnation"]="replaced"
        with self.assertRaises(Violation):
            verify()
