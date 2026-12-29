"""Cut a capture into benchmark runs."""
from __future__ import annotations

from datetime import datetime, timedelta

from .reader import Frame


def to_seconds(bound: float | int | str, frames: list[Frame]) -> float:
    """A run boundary as seconds since the first row of the file.

    A number is taken as seconds already. 'HH:MM:SS' (fractions allowed) is a wall-clock time on the day of the
    capture and needs a capture with a date-time column. A time earlier than the start of the file is read as
    the next day.
    """
    if isinstance(bound, (int, float)):
        return float(bound)
    if not frames or frames[0].wall is None:
        raise ValueError(f"'{bound}' is a wall-clock time, but this capture has no date-time column; use seconds")
    file_start = frames[0].wall - timedelta(seconds=frames[0].t)
    clock = datetime.strptime(bound, "%H:%M:%S.%f" if "." in bound else "%H:%M:%S").time()
    seconds = (datetime.combine(file_start.date(), clock) - file_start).total_seconds()
    return seconds + 86400.0 if seconds < -1.0 else seconds


def window(frames: list[Frame], start: float | str, end: float | str) -> list[Frame]:
    """The frames between start and end, both included."""
    first, last = to_seconds(start, frames), to_seconds(end, frames)
    return [frame for frame in frames if first <= frame.t <= last]


def suggest_runs(frames: list[Frame], gap_s: float = 2.0, min_length_s: float = 20.0) -> list[list[Frame]]:
    """Stretches in which the process kept presenting, split wherever no frame arrived for more than gap_s seconds."""
    stretches: list[list[Frame]] = []
    current: list[Frame] = []
    for frame in frames:
        if current and frame.t - current[-1].t > gap_s:
            stretches.append(current)
            current = []
        current.append(frame)
    if current:
        stretches.append(current)
    return [stretch for stretch in stretches if stretch[-1].t - stretch[0].t >= min_length_s]
