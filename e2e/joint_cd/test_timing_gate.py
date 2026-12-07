"""Timing gates judge server-thread CPU time; wall time keeps a stall bound (J06 failure analysis, class 1)."""
import importlib.util
import sys
import unittest
from pathlib import Path

A = Path(__file__).resolve().parents[1] / "parallel_a"
LIMITS = {"tickP95Ms": 20, "tickP99Ms": 40, "captureP99Ms": 2}


def timing_gate():
    sys.path.insert(0, str(A))
    sys.path.insert(0, str(A.parent))
    try:
        spec = importlib.util.spec_from_file_location("parallel_a_timing_gate", A / "timing_gate.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(A))
        sys.path.remove(str(A.parent))


def ticks(cpu_ms, wall_ms, count=100):
    return [{"nanos": int(wall_ms * 1e6), "cpuNanos": int(cpu_ms * 1e6)} for _ in range(count)]


class TimingGateTest(unittest.TestCase):
    def setUp(self):
        self.gate = timing_gate()

    def test_a_preempted_tick_within_its_cpu_limit_passes(self):
        cost = self.gate.tick_cost(ticks(8, 8, 95) + ticks(9, 24, 5))
        self.assertTrue(self.gate.tick_passes(cost, LIMITS), cost)

    def test_a_tick_over_its_cpu_limit_fails(self):
        cost = self.gate.tick_cost(ticks(8, 8, 90) + ticks(21, 21, 10))
        self.assertFalse(self.gate.tick_passes(cost, LIMITS))

    def test_a_blocking_stall_fails_on_wall_time(self):
        cost = self.gate.tick_cost(ticks(5, 5, 90) + ticks(5, 60, 10))
        self.assertFalse(self.gate.tick_passes(cost, LIMITS))

    def test_a_tick_without_cpu_time_is_refused(self):
        with self.assertRaises(ValueError):
            self.gate.tick_cost([{"nanos": 1}])

    def test_a_preempted_capture_within_its_cpu_limit_passes(self):
        cost = self.gate.capture_cost([1_000_000, 5_300_000], [1_000_000, 1_300_000])
        self.assertTrue(self.gate.capture_passes(cost, LIMITS), cost)

    def test_a_capture_over_its_cpu_limit_fails(self):
        cost = self.gate.capture_cost([2_500_000], [2_100_000])
        self.assertFalse(self.gate.capture_passes(cost, LIMITS))

    def test_a_capture_cpu_series_must_match_its_wall_series(self):
        with self.assertRaises(ValueError):
            self.gate.capture_cost([1_000_000, 1_000_000], [1_000_000])


if __name__ == "__main__":
    unittest.main()
