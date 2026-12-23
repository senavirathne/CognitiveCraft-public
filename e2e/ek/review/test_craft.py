"""Synthetic challenges to the independent W06 checks. No real population or entropy."""
import unittest
from unittest.mock import patch

import craft
from oracle import Violation


class Review(unittest.TestCase):
    def test_legacy_neighbor_must_remain_in_the_lesson_pen(self):
        other = dict(uuid="neighbor", pos=[2.5,201.,2.5], alive=True, baby=False, noAI=False,
                     controlled=False, inventory={}, slots=[])
        frame = dict(actors=[dict(uuid="baker"), other])
        craft.legacy_neighbor(frame, "neighbor", "baker")
        for change in (dict(pos=[7.,201.,9.]), dict(pos=[2.5,201.,4.5]), dict(alive=False),
                       dict(uuid="replacement"), dict(controlled=True), dict(noAI=True),
                       dict(inventory={"sample:grain":3}), dict(slots=[{}])):
            with self.subTest(change=change), self.assertRaises(Violation):
                craft.legacy_neighbor(dict(actors=[frame["actors"][0], {**other, **change}]),
                                      "neighbor", "baker")
        with self.assertRaises(Violation):
            craft.legacy_neighbor(frame, "neighbor", "neighbor")

    def test_replay_and_reserve(self):
        pool = dict(table=[dict(output="sample:"+x) for x in "ab"],
                    inventory=[dict(output="sample:"+x,left="sample:p",right="sample:q",count=4) for x in "cd"])
        selected = craft.sample(pool,bytes(32),"a"*64)
        self.assertEqual(selected,craft.sample(pool,bytes(32),"a"*64))
        reserve = craft.sample(pool,bytes([2])*32,"a"*64,selected)
        for context in pool:
            self.assertNotEqual(reserve[context]["output"],selected[context]["output"])
        row = selected["inventory"]
        self.assertNotEqual(row["recipe"],row["output"])
        self.assertEqual(row["demand"],7)
        self.assertEqual(row["supplies"],{"sample:p":4,"sample:q":2})
        self.assertNotEqual(row["recipe"],reserve["inventory"]["recipe"])

    def test_rejects_nonempty_remainders_and_wrong_native_choice(self):
        case = dict(recipe="a:bound",grid=["a:input","","",""],output="a:product")
        result = dict(id=case["output"],count=3)
        match = dict(key=case["recipe"],output=result["id"],count=3,grid=case["grid"],remainders=[])
        native = {"grids":[match],"a:bound":{"result":result}}
        self.assertEqual(craft.loaded_grid(native,case,3),match)
        for invalid in (dict(output="a:other"),dict(count=4),dict(remainders=["a:input"]),dict(grid=case["grid"][::-1])):
            with self.assertRaises(Violation):
                craft.loaded_grid(dict(native,grids=[dict(match,**invalid)]),case,3)

    def test_cycle_order_must_come_from_the_generation(self):
        def call(name):
            return dict(op="call",kind="primitive",id=name,args={"actor":{"param":"actor"}})
        proposed = dict(status=200,preflight="observe",cycle=list("azxwuv"),choices=list("auvwxz"),outputSha256="d"*64)
        repeat = dict(op="repeat",count={"param":"batches"},body=list(map(call,proposed["cycle"])))
        ir = {"body":[call("observe"), repeat, dict(op="result",value={"param":"amount"})]}
        self.assertEqual(craft.link(ir,proposed)["cycle"],proposed["cycle"])
        repeat["body"].reverse()
        with self.assertRaises(Violation):
            craft.link(ir,proposed)

    def test_two_batches_require_both_losses_and_surplus(self):
        from pathlib import Path
        source, target = craft.FROM,craft.TO
        people = {craft.A:"a", craft.B:"b"}
        cells = ["a:ore","","",""]
        ticket = dict(case=dict(demand=5),worker="w",end=100)
        native = dict(output="a:result",grid=cells,count=3)
        def frame(t, supply, ingredient, held, output):
            slots = craft.stack("a:ore",ingredient)+craft.stack("a:result",held)
            worker = dict(uuid="w", alive=True, baby=False, noAI=False, slots=slots,
                          inventory=dict(craft.counts(slots)),pos=[9.5 if t in (3,6) else 4.5,201,7.5])
            return dict(gameTick=t,time=t,actors=[worker,{"uuid":"z","slots":[]}],drops=[],
                        players={p:dict(slots=[],survival=True) for p in people.values()},
                        containerSlots={source:craft.stack("a:ore",supply),target:craft.stack("a:result",output)})
        frames = [frame(t,*v) for t,v in enumerate([(2,0,0,0),(1,1,0,0),(1,0,3,0),(1,0,0,3),
                                                    (0,1,0,3),(0,0,3,3),(0,0,1,5)])]
        with patch("craft.window",return_value=frames), patch("craft.menus",return_value={}):
            self.assertEqual(craft.custody(Path(),ticket,people,native)["retained"],1)
            for i,invalid in ((1,frame(1,2,1,0,0)),(6,frame(6,0,0,0,5)),(5,frame(5,0,0,4,3))):
                original, frames[i] = frames[i], invalid
                with self.assertRaises(Violation):
                    craft.custody(Path(),ticket,people,native)
                frames[i] = original
