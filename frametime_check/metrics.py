"""Per-run metrics from a list of frame intervals in milliseconds."""
from __future__ import annotations

import math


def percentile(ordered: list[float], percent: float) -> float:
    """Nearest-rank percentile of an ascending list: the smallest value with at least `percent` % of values at or below it."""
    rank = max(1, math.ceil(percent / 100.0 * len(ordered)))
    return ordered[rank - 1]


def low_fps(intervals_ms: list[float], one_in: int) -> float:
    """FPS of the slowest frames: take the slowest 1 in `one_in` frames, average their intervals, convert to FPS.

    one_in=100 is what FrameView calls "1% Low FPS", one_in=1000 is "0.1% Low FPS". With fewer than
    `one_in` frames the single slowest frame is used.
    """
    count = max(1, len(intervals_ms) // one_in)
    slowest = sorted(intervals_ms, reverse=True)[:count]
    return 1000.0 / (sum(slowest) / count)


def run_metrics(intervals_ms: list[float]) -> dict[str, float]:
    """Metrics of one run. Average FPS is frames divided by total time, not the mean of per-frame FPS values."""
    if not intervals_ms:
        raise ValueError("a run needs at least one frame interval")
    ordered = sorted(intervals_ms)
    duration_s = sum(intervals_ms) / 1000.0
    return {
        "frames": len(intervals_ms),
        "duration_s": duration_s,
        "avg_fps": len(intervals_ms) / duration_s,
        "low_1pct_fps": low_fps(intervals_ms, 100),
        "low_0_1pct_fps": low_fps(intervals_ms, 1000),
        "p50_ms": percentile(ordered, 50),
        "p95_ms": percentile(ordered, 95),
        "p99_ms": percentile(ordered, 99),
        "max_ms": ordered[-1],
    }
