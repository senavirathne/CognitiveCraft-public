import unittest

from no_coordinate_registration import stopped


class StoppedTest(unittest.TestCase):
    def test_needs_two_positions(self):
        self.assertFalse(stopped([[11.45, 201.0, 8.5]]))

    def test_sliding_player_is_not_stopped(self):
        # j04 storage, J06 attempt 3: PlayerA was still drifting after stop-move and missed the barrel.
        self.assertFalse(stopped([[11.68, 201.0, 8.53], [11.45, 201.0, 8.50]]))

    def test_same_point_is_stopped(self):
        self.assertTrue(stopped([[11.45, 201.0, 8.5], [11.2, 201.0, 8.47], [11.2, 201.0, 8.47]]))


if __name__ == "__main__":
    unittest.main()
