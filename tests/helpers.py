"""Small generated captures for the tests. Nothing here is measured data."""
import random
from datetime import datetime, timedelta

HEADER = "Application,ProcessID,PresentMode,FrameType,CPUStartDateTime,MsBetweenPresents,MsBetweenDisplayChange"


def write_capture(path, runs, process="game.exe", gap_s=5.0, seed=1, jitter_ms=0.05):
    """Write a PresentMon-style CSV. runs is a list of (frame count, base interval in ms). Returns run start/end seconds."""
    rng = random.Random(seed)
    start = datetime(2026, 1, 5, 10, 0, 0)
    now = start
    lines = [HEADER]
    bounds = []
    for frames, interval in runs:
        first = (now - start).total_seconds()
        for _ in range(frames):
            ms = interval + rng.uniform(-jitter_ms, jitter_ms)
            now += timedelta(milliseconds=ms)
            stamp = now.strftime("%Y-%m-%d %H:%M:%S.%f") + "000"
            lines.append(f"{process},42,Hardware: Independent Flip,Application,{stamp},{ms:.4f},{ms:.4f}")
            # another process presenting in between must be ignored
            lines.append(f"dwm.exe,7,Composed: Flip,Application,{stamp},16.6667,16.6667")
        bounds.append((first, (now - start).total_seconds()))
        now += timedelta(seconds=gap_s)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    return bounds


def manifest_entry(capture, bounds, prefix, **overrides):
    entry = {"capture": capture, "process": "game.exe", "game": "Test Game", "scene": "benchmark",
             "gpu": "Test GPU", "driver": "1.0", "resolution": "1920x1080", "settings": {"mode": "a"},
             "runs": [{"label": f"{prefix}-{i + 1}", "start": a, "end": b} for i, (a, b) in enumerate(bounds)]}
    entry.update(overrides)
    return entry
