"""D10-MOBILITY-08 sends STOP only while the follower is still chasing on a live native path."""
import importlib.util
import sys
import unittest
from pathlib import Path

D = Path(__file__).resolve().parents[1] / "parallel_d"


def campaign():
    for name in ("common", "client_runner", "save_observer"):
        sys.modules.pop(name, None)
    sys.path.insert(0, str(D))
    try:
        spec = importlib.util.spec_from_file_location("parallel_d_client_campaign", D / "client_campaign.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(D))


def move(tick, done, feet, player):
    return {"event": "MOVE", "tick": tick, "native_navigation_done": done, "native_feet": feet,
            "detail": {"native_player": player}}


class FollowStopTest(unittest.TestCase):
    def test_a_band_edge_repath_is_not_a_live_chase(self):
        # J06 attempt 5: a one-tick path at 4.05 blocks finished before STOP arrived four ticks later.
        rows = [move(10152, False, [118.58, 201, 137.5], [122.5, 201, 138.54])]
        self.assertFalse(campaign().chasing(rows, 10151))

    def test_a_path_beyond_the_band_is_a_live_chase(self):
        rows = [move(10160, False, [118.6, 201, 137.5], [122.5, 201, 141.0])]
        self.assertTrue(campaign().chasing(rows, 10151))

    def test_only_rows_after_the_player_moved_count(self):
        rows = [move(10150, False, [118.6, 201, 137.5], [122.5, 201, 141.0])]
        self.assertFalse(campaign().chasing(rows, 10151))

    def test_a_finished_path_is_not_a_chase(self):
        rows = [move(10160, True, [118.6, 201, 137.5], [122.5, 201, 141.0])]
        self.assertFalse(campaign().chasing(rows, 10151))


if __name__ == "__main__":
    unittest.main()
