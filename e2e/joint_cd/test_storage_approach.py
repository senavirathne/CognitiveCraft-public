import re
import unittest
from unittest.mock import Mock

import full_conversation_client as client  # puts e2e/ on sys.path
import fixtures

EYE = 1.62


def solids(setup=()):
    """Non-air blocks the shared arena commands place at player height."""
    blocks = set()
    for command in [*fixtures.commands(two=True), *setup]:
        match = re.match(r"(fill|setblock) (-?\d+) (-?\d+) (-?\d+)(?: (-?\d+) (-?\d+) (-?\d+))? minecraft:(\w+)", command)
        if not match:
            continue
        low = [int(match[i]) for i in (2, 3, 4)]
        high = [int(match[i]) for i in (5, 6, 7)] if match[5] else low
        cells = {(x, y, z) for x in range(low[0], high[0] + 1) for y in range(low[1], high[1] + 1)
                 for z in range(low[2], high[2] + 1) if 201 <= y <= 203}
        blocks = blocks - cells if match[8] == "air" else blocks | cells
    return blocks


def blocked(position, target, steps=400):
    """The first solid block on the straight eye ray to the target's centre, or None."""
    eye = (position[0], position[1] + EYE, position[2])
    centre = tuple(c + .5 for c in target)
    walls = solids() - {tuple(target)}
    for i in range(steps):
        point = [e + (c - e) * i / steps for e, c in zip(eye, centre)]
        cell = tuple(int(p // 1) for p in point)
        if cell in walls:
            return cell
    return None


class HandoffArenaTest(unittest.TestCase):
    def test_setup_keeps_the_bystander_enclosed_and_the_route_to_bob_open(self):
        # Run 50646333603: the second player's Ada walked into Bob before delivery.
        h = Mock(entities={client.A: "sender", client.B: "bystander"}, citizens={client.A: "ada"})
        h.enroll.side_effect = lambda *_: h.entities.update({client.A: "recipient"})
        h.gameplay.side_effect = StopIteration
        with self.assertRaises(StopIteration):
            client.handoff(h)
        setup = [command for call in h.console.call_args_list for command in call.args[0]]
        cells = {(x, z) for x, y, z in solids(setup) if y == 201 and -2 < x < 22 and -2 < z < 16}
        pen = {(x, z) for x in range(14, 17) for z in range(1, 5)
               if x in (14, 16) or z in (1, 4)}
        self.assertEqual(pen, cells)


class PrivateChestApproachTest(unittest.TestCase):
    def test_client_walks_past_the_pillar_before_registering_the_private_chest(self):
        # Run 50806151786. A small displacement between look and chat put the stone in the server ray.
        self.assertIsNone(blocked((11.929740644230458, 201, 8.51677642400216), client.PRIVATE))
        self.assertEqual(blocked((11.98475131848523, 201, 8.6751001626689), client.PRIVATE), (11, 202, 9))
        h = Mock(entities={client.A: "carrier", client.B: "other"}, citizens={client.A: "ada"})
        h.register_chat.side_effect = ["default", "food", StopIteration]
        with self.assertRaises(StopIteration):
            client.storage(h)
        self.assertEqual(h.register_chat.call_args.args[:2], (client.A, client.PRIVATE))
        approach = h.register_chat.call_args.kwargs.get("approach")
        self.assertIsNotNone(approach)
        self.assertNotIn(approach, solids())
        x, y, z = approach
        for dx in (0, .5, 1):
            for dz in (0, .5, 1):
                self.assertIsNone(blocked((x + dx, y, z + dz), client.PRIVATE))


class DonationApproachTest(unittest.TestCase):
    def test_west_side_is_hidden_by_the_arena_pillar(self):
        # J06 attempts 3 and 4: PlayerA stood here after the private chest and hit the stone pillar.
        self.assertEqual(blocked((11.05, 201, 8.70), client.DONATION), (11, 202, 9))

    def test_north_approach_sees_the_barrel(self):
        x, y, z = client.DONATION_APPROACH
        for dx in (.2, .5, .8):
            for dz in (.2, .5, .8):
                self.assertIsNone(blocked((x + dx, y, z + dz), client.DONATION))


if __name__ == "__main__":
    unittest.main()
