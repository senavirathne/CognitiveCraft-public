"""Synthetic movement counterexamples. These tests cannot sample a live assignment."""
import unittest

from movement import navigation, shipment
from oracle import LOG, Violation, stack


class Navigation(unittest.TestCase):
    def setUp(self):
        def step(tick, owner, call="tick", path=11, x=0):
            issuer = {"old": "MinecraftNavigationAdapter", "new": "FollowObservationAdapter",
                      None: "MoveToTargetSink"}[owner]
            return dict(tick=tick, time=10*tick, controller=owner, occupied=bool(owner), call=call,
                        accepted=True, done=False, incarnation=1, caller=[issuer], feet=[x,0,0], cursor=1,
                        path=path, goal=[path,0,0])
        self.nav = [step(1,"old","start"), step(2,"old"), step(3,"old",x=1), step(4,"old","stop",x=1),
                    step(5,"new","start",12,1), step(6,"new",path=12,x=1), step(7,"new",path=12),
                    step(8,"new","stop",12), step(9,None,"start",13), step(10,None,path=13,x=1)]
        self.old = dict(attempt="old", mode="TRANSFER_EXISTING", allowance={"deadline":100})
        self.new = dict(attempt="new", mode="FOLLOW", allowance={"deadline":100})

    def test_two_separate_paths_required(self):
        self.assertEqual(navigation(self.nav, self.old, self.new, 65, "public"), self.nav[-2:])
        for row, change in ((7, {"controller":"old"}), (5, {"incarnation":2}), (4, {"path":11}),
                            (4, {"caller":["Other"]}), (8, {"occupied":True}), (3, {"done":True})):
            nav = list(self.nav)
            nav[row] = {**nav[row], **change}
            with self.assertRaises(Violation):
                navigation(nav, self.old, self.new, 65, "public")
        with self.assertRaises(Violation):
            navigation(self.nav, self.old, self.new, 80, "public")

    def test_cancellation_and_receipt_cannot_hide_a_stock_change(self):
        frame = {"gameTick":1, "time":50, "players":{"p":{"survival":True,"slots":[]}},
                 "actors":[{"uuid":"v", "pos":[0,0,0], "slots":[], "alive":True, "noAI":False}],
                 "drops":[], "containerSlots":{"16,201,11":stack(LOG,1), "3,201,11":[]}}
        shipment([frame], {"a":"p"}, "v", False, {})
        for late in ({"gameTick":3}, {"containerSlots":{"16,201,11":[], "3,201,11":stack(LOG,1)}},
                     {"drops":[{"item":LOG}]}):
            with self.assertRaises(Violation):
                shipment([frame, {**frame, "gameTick":2, **late}], {"a":"p"}, "v", False, {})
