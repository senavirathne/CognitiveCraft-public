"""Timing gates judge server-thread CPU time against the frozen limits.

Wall time on shared runners includes time the server thread was not running: in J06 the same code
gave an A06 tick p95 of 11.1 and 23.7 ms, and a capture using 1.3 ms of CPU took 5.3 ms. Wall time
stays bounded at levels runner noise has not reached, so a blocking stall still fails.
"""
import math

WALL_BOUNDS = {"tickP95Ms": 50, "tickP99Ms": 100, "captureP99Ms": 20}


def percentiles(values):
    if not values:
        raise ValueError("Nonempty actual measurements required")
    values = sorted(values)
    return {**{f"p{p}": values[max(0, math.ceil(len(values) * p / 100) - 1)] / 1e6 for p in (50, 95, 99)},
            "max": values[-1] / 1e6, "samples": len(values), "unit": "milliseconds"}


def tick_cost(samples):
    """Server-thread CPU and wall time per tick; every sample carries both."""
    if any(not isinstance(s.get("cpuNanos"), int) or s["cpuNanos"] < 0 for s in samples):
        raise ValueError("Every tick sample needs its server-thread CPU time")
    return {"cpu": percentiles([s["cpuNanos"] for s in samples]), "wall": percentiles([s["nanos"] for s in samples])}


def tick_passes(cost, limits):
    return (cost["cpu"]["p95"] <= limits["tickP95Ms"] and cost["cpu"]["p99"] <= limits["tickP99Ms"]
            and cost["wall"]["p95"] <= WALL_BOUNDS["tickP95Ms"] and cost["wall"]["p99"] <= WALL_BOUNDS["tickP99Ms"])


def capture_cost(wall_nanos, cpu_nanos):
    """One CPU time per capture, in the same order as its wall times."""
    if len(wall_nanos) != len(cpu_nanos) or any(n < 0 for n in cpu_nanos):
        raise ValueError("Every capture needs its server-thread CPU time")
    return {"cpu": percentiles(cpu_nanos), "wall": percentiles(wall_nanos)}


def capture_passes(cost, limits):
    return cost["cpu"]["p99"] <= limits["captureP99Ms"] and cost["wall"]["p99"] <= WALL_BOUNDS["captureP99Ms"]
