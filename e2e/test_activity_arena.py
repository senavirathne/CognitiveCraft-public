"""Record the original pre-request A09 commands without a server."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent/"parallel_a"))
try:
    from activity_connected import ActivityHarness, POINTS
finally:
    sys.path.pop(0)

from generalization_support import LOG

WALLS = (
    "fill 64 208 64 64 210 79 minecraft:stone",
    "fill 79 208 64 79 210 79 minecraft:stone",
    "fill 64 208 64 79 210 64 minecraft:stone",
    "fill 64 208 79 79 210 79 minecraft:stone",
)


class Setup(ActivityHarness):
    def __init__(self, x=67.5):
        self.env = {}
        self.entities = {"PlayerA": "worker", "PlayerB": "foreign"}
        self.batches = []
        self.x = x

    def restore(self, seed, name):
        self.actions_active = False

    def ready(self): pass
    def stock_fixture(self, *args): pass
    def quiet(self, ticks): pass
    def watch(self, points, actors): pass
    def container(self, *args): return 0
    def inventory(self): return {}
    def block(self, point): return LOG
    def wait(self, check, *args): return check()

    def snapshot(self):
        return {"actors": [{"uuid": "worker", "pos": [self.x, 208., 68.5],
                            "alive": True, "noAI": False, "controlled": False}]}

    def console(self, commands):
        assert not self.actions_active
        self.batches.append(list(commands))


class ActivityArenaTest(unittest.TestCase):
    def test_the_existing_walls_precede_the_single_placement_in_the_reset_batch(self):
        h = Setup()
        h.setup_runtime(None, "historical-credit-current-stock")
        first, *rest = h.batches
        self.assertEqual(first[:2], ["fill 63 208 63 84 212 78 minecraft:air",
                                     "fill 63 207 63 84 207 78 minecraft:stone"])
        self.assertEqual(first[2:6], list(WALLS))
        self.assertEqual(first[6], "tp worker 67.5 208 68.5")
        commands = sum(h.batches, [])
        self.assertEqual([c for c in commands if c.startswith("tp worker")], [first[6]])
        self.assertEqual([c for c in commands if c in WALLS], list(WALLS))
        self.assertEqual(rest, [["setblock " + " ".join(map(str, p)) + " " + LOG for p in POINTS]])

    def test_legacy_reset_without_walls_stays_open(self):
        h = Setup()
        h.reset({})
        self.assertEqual(h.batches[0][2], "tp worker 67.5 208 68.5")
        self.assertFalse(set(WALLS).intersection(sum(h.batches, [])))

    def test_external_start_is_a_setup_failure_without_repositioning(self):
        h = Setup(63.948668848486165)
        with self.assertRaisesRegex(AssertionError, "outside"):
            h.setup_runtime(None, "historical-credit-current-stock")
        self.assertEqual(sum(c.startswith("tp worker") for c in sum(h.batches, [])), 1)
