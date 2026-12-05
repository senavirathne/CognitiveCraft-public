import re
import unittest

import full_conversation_client as client  # puts e2e/ on sys.path
import fixtures

EYE = 1.62


def solids():
    """Non-air blocks the shared arena commands place at player height."""
    blocks = set()
    for command in fixtures.commands(two=True):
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
