"""The replacement challenge must recover the actual broken block using a player."""
import math
import unittest
from unittest.mock import patch

import ek05


class BarrelDrop:
    # Positions at the missed pickup. The player has walked to the former block.
    def __init__(self, *, carried=False, mismatch=False):
        self.pos = [15.5, 201., 8.727248922489853]
        self.drop = [15.241438643389124, 201., 7.200686061276551]
        self.carried, self.mismatch = carried, mismatch
        self.placed = False
        self.moves = []
        self.waits = []

    def walk(self, player, target, reach):
        if target != ek05.DEST and not self.carried:
            raise AssertionError("Started return before observing pickup")

    def snapshot(self):
        return {"blocks": {ek05.key(ek05.DEST): "minecraft:barrel" if self.placed else "minecraft:air"},
                "drops": [] if self.carried else [
                    dict(uuid="seed", networkId=3, item="minecraft:wheat_seeds", count=1, pos=[16.,201.,9.]),
                    dict(uuid="drop", networkId=24, item="minecraft:barrel", count=1, pos=self.drop)]}

    def client_snapshot(self, player):
        slots = [dict(item="minecraft:barrel", count=1, playerInventory=True)] if self.carried else []
        entities = [dict(uuid="seed", networkId=3, type="minecraft:item", pos=[16.,201.,9.]),
                    dict(uuid="other" if self.mismatch else "drop", networkId=24, type="minecraft:item", pos=self.drop)]
        return dict(pos=self.pos, slots=slots, entities=entities)

    def action(self, player, kind, **args):
        if kind == "move":
            self.moves.append((player,args))
            step = args["ticks"] * .2
            angle = math.radians(args["yaw"])
            self.pos[0] -= step * math.sin(angle)
            self.pos[2] += step * math.cos(angle)
            self.carried = math.dist(self.pos,self.drop) < 1.
        if kind == "place":
            self.placed = True

    def wait(self, test, name, timeout=40):
        self.waits.append(timeout)
        for _ in range(12):
            if test():
                return
        raise TimeoutError(name)


class Replacement(unittest.TestCase):
    def challenge(self, h):
        with patch.object(ek05, "move_stack") as transfer, patch.object(ek05, "select"):
            ek05.obstruct(h, "replacement", "test:stock")
            self.assertTrue(h.placed and h.carried)
            transfer.assert_called_with(h, "test:stock", 2, True)
            self.assertEqual(h.waits, [40, 40, 40])

    def test_pickup_follows_visible_drop_after_it_skids_past_the_block(self):
        h = BarrelDrop()
        self.challenge(h)
        self.assertTrue(h.moves)
        self.assertTrue(all(player == ek05.B and 1 <= command["ticks"] <= 6 for player,command in h.moves))

    def test_no_extra_walk_if_already_collected(self):
        h = BarrelDrop(carried=True)
        self.challenge(h)
        self.assertFalse(h.moves)

    def test_reused_network_id_is_not_the_dropped_barrel(self):
        h = BarrelDrop(mismatch=True)
        with self.assertRaisesRegex(TimeoutError, "Player collected the barrel"):
            self.challenge(h)
        self.assertFalse(h.moves or h.placed)
