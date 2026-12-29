"""Read per-frame CSV captures written by PresentMon. FrameView writes the same kind of file."""
from __future__ import annotations

import csv
import gzip
import re
import statistics
from dataclasses import dataclass
from datetime import datetime

# Column names differ between PresentMon versions and FrameView, so every field has a list of accepted names.
ALIASES = {
    "process": ("Application", "ProcessName"),
    "time": ("TimeInDateTime", "CPUStartDateTime", "TimeInSeconds", "TimeInMs", "CPUStartTime", "CPUStartQPCTime"),
    "presented_ms": ("MsBetweenPresents", "FrameTime"),
    "displayed_ms": ("MsBetweenDisplayChange", "DisplayedTime"),
    "cpu_busy_ms": ("MsCPUBusy", "CPUBusy"),
    "cpu_wait_ms": ("MsCPUWait", "CPUWait"),
    "frame_type": ("FrameType",),
    "swap_chain": ("SwapChainAddress",),
}


@dataclass
class Frame:
    row: int                    # line number in the CSV file; the header is line 1
    t: float                    # seconds since the first row of the file
    wall: datetime | None       # wall-clock time, if the capture has a date-time column
    presented_ms: float | None  # interval between two Present() calls
    displayed_ms: float | None  # interval between two frames on screen; None if this frame was not displayed
    frame_type: str             # "Application", a generated-frame type, or "" if the column is missing
    swap_chain: str = ""        # address of the swap chain, or "" if the column is missing
    # Ms... columns measure back to the previous frame, FrameTime and DisplayedTime measure ahead to the next one.
    presented_ahead: bool = False
    displayed_ahead: bool = False


def find_columns(header: list[str]) -> dict[str, str | None]:
    """Map each field in ALIASES to the column name used in this file, or None."""
    by_lower = {name.strip().lower(): name for name in header}
    return {field: next((by_lower[alias.lower()] for alias in aliases if alias.lower() in by_lower), None)
            for field, aliases in ALIASES.items()}


def parse_wall(text: str) -> datetime:
    """Parse PresentMon's local date-time, e.g. '2026-1-5 9:05:01.123456789'. Digits past microseconds are cut.

    'T' as separator, a trailing 'Z' and a UTC offset are accepted and ignored.
    """
    text = re.sub(r"\s*(Z|[+-]\d{2}:?\d{2})$", "", text.strip().replace("T", " "))
    base, _, fraction = text.partition(".")
    micro = int((fraction + "000000")[:6]) if fraction.isdigit() else 0
    return datetime.strptime(base, "%Y-%m-%d %H:%M:%S").replace(microsecond=micro)


def time_unit(column: str) -> str:
    """'wall' for a date-time column (PresentMon --date_time), 'ms' for milliseconds, otherwise 's' for seconds.

    Raw performance-counter ticks (TimeInQPC, CPUStartQPC) are not accepted, because the tick rate is not in the file.
    """
    name = column.lower()
    if name.endswith("datetime"):
        return "wall"
    return "ms" if name in ("timeinms", "cpustarttime", "cpustartqpctime") else "s"


def number(text: str | None) -> float | None:
    """A CSV cell as float, or None for an empty cell, 'NA' or anything that is not a number."""
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if value == value else None  # NaN is not equal to itself


def open_capture(path: str):
    """Return (file handle, DictReader, columns) after checking that the file can be used."""
    opener = gzip.open if str(path).endswith(".gz") else open   # captures are large, so .csv.gz is accepted too
    handle = opener(path, "rt", newline="", encoding="utf-8-sig")
    reader = csv.DictReader(handle)
    header = reader.fieldnames or []
    cols = find_columns(header)
    has_interval = cols["presented_ms"] or cols["displayed_ms"] or (cols["cpu_busy_ms"] and cols["cpu_wait_ms"])
    if not (cols["process"] and cols["time"] and has_interval):
        handle.close()
        raise ValueError(f"{path}: no usable process, time or frame interval column. Columns found: {', '.join(header)}")
    return handle, reader, cols


def list_processes(path: str) -> dict[str, int]:
    """Number of rows per process name in the capture."""
    handle, reader, cols = open_capture(path)
    counts: dict[str, int] = {}
    with handle:
        for row in reader:
            counts[row[cols["process"]]] = counts.get(row[cols["process"]], 0) + 1
    return counts


def read_frames(path: str, process: str) -> list[Frame]:
    """All frames of one process, in file order. The process name is matched without regard to case."""
    handle, reader, cols = open_capture(path)
    frames: list[Frame] = []
    first_wall = first_seconds = None
    unit = time_unit(cols["time"])
    presented_ahead = (cols["presented_ms"] or "FrameTime").strip().lower() == "frametime"
    displayed_ahead = (cols["displayed_ms"] or "").strip().lower() == "displayedtime"
    with handle:
        for row_number, row in enumerate(reader, start=2):
            if row[cols["process"]] is None or row[cols["time"]] is None:
                raise ValueError(f"{path}: line {row_number} is incomplete; the capture may have been cut off")
            if unit == "wall":
                wall = parse_wall(row[cols["time"]])
                first_wall = first_wall or wall
                t = (wall - first_wall).total_seconds()
            else:
                wall = None
                seconds = float(row[cols["time"]]) / (1000.0 if unit == "ms" else 1.0)
                first_seconds = seconds if first_seconds is None else first_seconds
                t = seconds - first_seconds
            if row[cols["process"]].lower() != process.lower():
                continue
            presented = number(row.get(cols["presented_ms"])) if cols["presented_ms"] else None
            if presented is None and cols["cpu_busy_ms"] and cols["cpu_wait_ms"]:
                busy, wait = number(row[cols["cpu_busy_ms"]]), number(row[cols["cpu_wait_ms"]])
                presented = busy + wait if busy is not None and wait is not None else None
            displayed = number(row.get(cols["displayed_ms"])) if cols["displayed_ms"] else None
            frames.append(Frame(row=row_number, t=t, wall=wall, presented_ms=presented,
                                displayed_ms=displayed if displayed else None,  # 0 means "not displayed"
                                frame_type=row.get(cols["frame_type"], "") if cols["frame_type"] else "",
                                swap_chain=row.get(cols["swap_chain"], "") if cols["swap_chain"] else "",
                                presented_ahead=presented_ahead, displayed_ahead=displayed_ahead))
    check_time_unit(path, frames)
    return frames


def check_time_unit(path: str, frames: list[Frame]) -> None:
    """Refuse a capture whose time column and frame intervals disagree by a factor of 100, i.e. a wrong time unit."""
    steps: list[float] = []
    last: dict[str, float] = {}
    for frame in frames:  # per swap chain; generated frames repeat the time of their Present call, so 0 is skipped
        if frame.t > last.get(frame.swap_chain, frame.t):
            steps.append(frame.t - last[frame.swap_chain])
        last[frame.swap_chain] = frame.t
    intervals = [f.presented_ms / 1000.0 for f in frames if f.presented_ms]
    if len(frames) < 21 or not intervals:
        return
    step, interval = statistics.median(steps or [0.0]), statistics.median(intervals)
    if not interval / 100 < step < interval * 100:
        raise ValueError(f"{path}: the time column advances {step:.6f} s per frame, but the frame interval is "
                         f"{interval:.6f} s; the unit of the time column was not recognised")
