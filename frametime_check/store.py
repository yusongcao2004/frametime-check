"""SQLite storage: which runs exist, where they came from and what their metrics are."""
from __future__ import annotations

import fnmatch
import hashlib
import json
import sqlite3
from collections import Counter
from pathlib import Path

from .metrics import run_metrics
from .reader import Frame, read_frames
from .runs import to_seconds, window

SCHEMA = """
CREATE TABLE IF NOT EXISTS captures (
    id       INTEGER PRIMARY KEY,
    path     TEXT NOT NULL,
    sha256   TEXT NOT NULL,
    process  TEXT NOT NULL,
    UNIQUE (path, sha256, process)
);
CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY,
    capture_id  INTEGER NOT NULL REFERENCES captures(id) ON DELETE CASCADE,
    manifest    TEXT NOT NULL,          -- full path of the manifest that describes the run
    label       TEXT NOT NULL UNIQUE,
    game        TEXT NOT NULL,
    scene       TEXT NOT NULL,
    gpu         TEXT NOT NULL,
    driver      TEXT NOT NULL,
    resolution  TEXT NOT NULL,
    settings    TEXT NOT NULL,          -- JSON object, keys sorted
    start_s     REAL NOT NULL,          -- seconds since the first row of the capture
    end_s       REAL NOT NULL,
    first_row   INTEGER NOT NULL,       -- CSV line numbers, so every number can be traced back
    last_row    INTEGER NOT NULL,
    other_frame_types INTEGER, -- frames whose FrameType is not "Application"; NULL without that column
    other_swap_chain_frames INTEGER NOT NULL  -- frames left out because they belong to a minor swap chain
);
CREATE TABLE IF NOT EXISTS metrics (
    run_id          INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    source          TEXT NOT NULL CHECK (source IN ('presented', 'displayed')),
    frames          INTEGER NOT NULL,
    duration_s      REAL NOT NULL,
    avg_fps         REAL NOT NULL,
    low_1pct_fps    REAL NOT NULL,
    low_0_1pct_fps  REAL NOT NULL,
    p50_ms          REAL NOT NULL,
    p95_ms          REAL NOT NULL,
    p99_ms          REAL NOT NULL,
    max_ms          REAL NOT NULL,
    PRIMARY KEY (run_id, source)
);
"""
CONFIG_FIELDS = ("game", "scene", "gpu", "driver", "resolution")
METRIC_FIELDS = ("frames", "duration_s", "avg_fps", "low_1pct_fps", "low_0_1pct_fps", "p50_ms", "p95_ms", "p99_ms", "max_ms")


def connect_read_only(db_path: str) -> sqlite3.Connection:
    """Open an existing database without being able to create or change it."""
    path = Path(db_path).resolve()
    if not path.is_file():
        raise ValueError(f"{db_path}: no such database; run 'ingest' first")
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def intervals_inside(part: list[Frame], source: str) -> list[float]:
    """The frame intervals that lie completely inside a window.

    Intervals that look back drop the first frame, intervals that look ahead drop the last one.
    """
    usable = [frame for frame in part if getattr(frame, source + "_ms")]
    if not usable:
        return []
    inside = usable[:-1] if getattr(usable[0], source + "_ahead") else usable[1:]
    return [getattr(frame, source + "_ms") for frame in inside]


def require(fields: tuple[str, ...], entry: dict, manifest_name: str) -> None:
    for field in fields:
        if field not in entry:
            raise ValueError(f"{manifest_name}: the field '{field}' is missing")


def ingest(conn: sqlite3.Connection, manifest_path: str) -> list[str]:
    """Read the captures named in a manifest and store their runs. Returns the run labels.

    Running it again replaces everything stored from this manifest, so runs that were renamed or removed
    disappear. If anything is wrong with the manifest, the database stays as it was.
    """
    manifest_file = Path(manifest_path)
    entries = json.loads(manifest_file.read_text(encoding="utf-8"))
    labels: list[str] = []
    with conn:  # one transaction
        conn.execute("DELETE FROM runs WHERE manifest = ?", (str(manifest_file.resolve()),))
        for entry in entries if isinstance(entries, list) else [entries]:
            require(("capture", "process", "runs", *CONFIG_FIELDS), entry, manifest_file.name)
            capture = (manifest_file.parent / entry["capture"]).resolve()
            frames = read_frames(str(capture), entry["process"])
            if not frames:
                raise ValueError(f"{capture.name}: no frames of process {entry['process']}")
            key = (capture.name, file_sha256(capture), entry["process"])
            conn.execute("INSERT OR IGNORE INTO captures (path, sha256, process) VALUES (?, ?, ?)", key)
            capture_id = conn.execute("SELECT id FROM captures WHERE path = ? AND sha256 = ? AND process = ?", key).fetchone()["id"]
            for run in entry["runs"]:
                require(("label", "start", "end"), run, manifest_file.name)
                if run["label"] in labels:
                    raise ValueError(f"run {run['label']}: the label is used twice in {manifest_file.name}")
                store_run(conn, capture_id, str(manifest_file.resolve()), entry, run, frames)
                labels.append(run["label"])
        conn.execute("DELETE FROM captures WHERE id NOT IN (SELECT capture_id FROM runs)")
    return labels


def store_run(conn: sqlite3.Connection, capture_id: int, manifest: str, entry: dict, run: dict, frames: list[Frame]) -> None:
    """Cut one run out of the frames of a capture and store it with its metrics."""
    start_s, end_s = to_seconds(run["start"], frames), to_seconds(run["end"], frames)
    if end_s > frames[-1].t + 1.0:
        raise ValueError(f"run {run['label']}: the window ends at {end_s:.1f} s, the capture at {frames[-1].t:.1f} s")
    part = window(frames, run["start"], run["end"])
    if not part:
        raise ValueError(f"run {run['label']}: no frames between {run['start']} and {run['end']}")
    # PresentMon measures intervals per swap chain. If the process presents on several, keep the busiest one.
    main_chain, kept = Counter(f.swap_chain for f in part).most_common(1)[0]
    left_out, part = len(part) - kept, [f for f in part if f.swap_chain == main_chain]
    settings = {**entry.get("settings", {}), **run.get("settings", {})}
    has_types = any(f.frame_type for f in part)
    other_types = sum(1 for f in part if f.frame_type not in ("", "Application")) if has_types else None
    owner = conn.execute("SELECT manifest FROM runs WHERE label = ?", (run["label"],)).fetchone()
    if owner:
        raise ValueError(f"run {run['label']}: the label is already used by {owner['manifest']}; choose another label or --db")
    values = (capture_id, manifest, run["label"], *(str(entry[field]) for field in CONFIG_FIELDS),
              json.dumps(settings, sort_keys=True), start_s, end_s, part[0].row, part[-1].row, other_types, left_out)
    run_id = conn.execute(
        "INSERT INTO runs (capture_id, manifest, label, game, scene, gpu, driver, resolution, settings, start_s, end_s,"
        f" first_row, last_row, other_frame_types, other_swap_chain_frames) VALUES ({', '.join('?' * len(values))})",
        values).lastrowid
    for source in ("presented", "displayed"):
        intervals = intervals_inside(part, source)
        if intervals:
            result = run_metrics(intervals)
            conn.execute(f"INSERT INTO metrics (run_id, source, {', '.join(METRIC_FIELDS)})"
                         f" VALUES (?, ?, {', '.join('?' * len(METRIC_FIELDS))})",
                         (run_id, source, *(result[field] for field in METRIC_FIELDS)))


def select_runs(conn: sqlite3.Connection, selector: str, source: str) -> list[dict]:
    """Runs whose label matches one of the comma-separated names or patterns ('fg-off-*'), with their metrics."""
    rows = conn.execute(
        "SELECT runs.*, captures.path AS capture, captures.sha256 AS sha256, metrics.*"
        " FROM runs JOIN captures ON captures.id = runs.capture_id"
        " JOIN metrics ON metrics.run_id = runs.id AND metrics.source = ? ORDER BY runs.label", (source,)).fetchall()
    chosen: list[dict] = []
    for pattern in (p.strip() for p in selector.split(",") if p.strip()):
        matched = [dict(row) for row in rows if row["label"] == pattern or fnmatch.fnmatchcase(row["label"], pattern)]
        if not matched:
            raise ValueError(f"no run with {source} metrics matches '{pattern}'")
        chosen.extend(run for run in matched if run["label"] not in {c["label"] for c in chosen})
    if not chosen:
        raise ValueError("no run label or pattern given")
    for run in chosen:
        run["settings"] = json.loads(run["settings"])
    return chosen
