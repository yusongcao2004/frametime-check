"""Command line: python3 -m frametime_check <command>."""
from __future__ import annotations

import argparse
import csv
import json
import math
import sqlite3
import sys
import zlib
from contextlib import closing
from datetime import timedelta

from . import compare as compare_module
from .inject import inject
from .metrics import run_metrics
from .reader import list_processes, read_frames
from .runs import suggest_runs
from .store import connect, connect_read_only, ingest, select_runs


def bound(frame, end: bool) -> str:
    """A run boundary as it is written in a manifest: a quoted wall-clock time, or seconds as a number.

    The start is rounded down and the end is rounded up, so the printed window contains the whole stretch.
    """
    if frame.wall:
        moment = frame.wall.replace(microsecond=0) + timedelta(seconds=1 if end and frame.wall.microsecond else 0)
        return f'"{moment.strftime("%H:%M:%S")}"'
    return f"{math.ceil(frame.t * 10) / 10 if end else math.floor(frame.t * 10) / 10:.1f}"


def cmd_suggest(args) -> int:
    if not args.process:
        for name, count in sorted(list_processes(args.capture).items(), key=lambda item: -item[1]):
            print(f"{count:9d}  {name if name.isprintable() else ascii(name)}")
        print("Choose the game with --process <name>.")
        return 0
    frames = read_frames(args.capture, args.process)
    stretches = suggest_runs(frames, args.gap, args.min_length)
    print(f"{len(frames)} frames of {args.process}; {len(stretches)} stretches of at least {args.min_length:.0f} s")
    for stretch in stretches:
        intervals = [f.presented_ms for f in stretch[1:] if f.presented_ms]
        fps = run_metrics(intervals)["avg_fps"] if intervals else float("nan")
        print(f'  {{"label": "?", "start": {bound(stretch[0], False)}, "end": {bound(stretch[-1], True)}}}'
              f"   {stretch[-1].t - stretch[0].t:6.1f} s  {len(stretch):6d} frames  {fps:7.1f} fps  rows {stretch[0].row}-{stretch[-1].row}")
    return 0


def cmd_ingest(args) -> int:
    with closing(connect(args.db)) as conn:
        for manifest in args.manifest:
            print(f"{manifest}: stored runs {', '.join(ingest(conn, manifest))}")
    return 0


def cmd_list(args) -> int:
    with closing(connect_read_only(args.db)) as conn:
        rows = conn.execute(
            "SELECT runs.label, runs.settings, metrics.* FROM runs JOIN metrics ON metrics.run_id = runs.id"
            " ORDER BY runs.label, metrics.source").fetchall()
    print(f"{'run':<16}{'source':<11}{'frames':>7}{'seconds':>9}{'avg fps':>9}{'1% low':>8}{'0.1% low':>9}{'p99 ms':>8}{'max ms':>8}  settings")
    for row in rows:
        print(f"{row['label']:<16}{row['source']:<11}{row['frames']:>7}{row['duration_s']:>9.1f}{row['avg_fps']:>9.1f}"
              f"{row['low_1pct_fps']:>8.1f}{row['low_0_1pct_fps']:>9.1f}{row['p99_ms']:>8.2f}{row['max_ms']:>8.2f}  {row['settings']}")
    return 0


def cmd_compare(args) -> int:
    with closing(connect_read_only(args.db)) as conn:
        baseline = select_runs(conn, args.baseline, args.source)
        candidate = select_runs(conn, args.candidate, args.source)
    result = compare_module.compare(baseline, candidate, args.vary, args.min_effect)
    result["source"] = args.source
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"baseline : {', '.join(run['label'] for run in baseline)}")
        print(f"candidate: {', '.join(run['label'] for run in candidate)}")
        print(f"intervals: {args.source}; allowed to differ: {', '.join(args.vary) or 'nothing'}")
        if result["status"] != "ok":
            print(result["status"].upper())
            for problem in result["problems"]:
                print(f"  {problem}")
        else:
            print(f"{'metric':<14}{'baseline':>9}{'candidate':>10}{'change':>9}{'spread b/c':>15}  verdict")
            for metric, m in result["metrics"].items():
                spreads = f"{m['baseline_spread_pct']:.1f}% / {m['candidate_spread_pct']:.1f}%"
                note = "" if m["verdict"] != "inconclusive" else f" ({m['reason']})"
                print(f"{metric:<14}{m['baseline_median']:>9.1f}{m['candidate_median']:>10.1f}{m['change_pct']:>+8.1f}%"
                      f"{spreads:>15}  {m['verdict']}{note}")
    return 0 if result["status"] == "ok" else 2


def cmd_inject(args) -> int:
    print(f"wrote {inject(args.capture, args.process, args.scale, args.spike_every, args.spike_ms)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="frametime_check", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("suggest-runs", help="list processes, or find the stretches that look like benchmark runs")
    p.add_argument("capture")
    p.add_argument("--process")
    p.add_argument("--gap", type=float, default=2.0, help="seconds without a frame that end a stretch (default 2)")
    p.add_argument("--min-length", type=float, default=20.0, help="shortest stretch to report, in seconds (default 20)")
    p.set_defaults(run=cmd_suggest)

    p = sub.add_parser("ingest", help="store the runs described in manifest files")
    p.add_argument("manifest", nargs="+")
    p.set_defaults(run=cmd_ingest)

    p = sub.add_parser("list", help="show stored runs and their metrics")
    p.set_defaults(run=cmd_list)

    p = sub.add_parser("compare", help="compare two groups of runs")
    p.add_argument("--baseline", required=True, help="run labels or patterns, comma-separated, e.g. 'fg-off-*'")
    p.add_argument("--candidate", required=True)
    p.add_argument("--vary", action="append", default=[], help="field or setting that is allowed to differ; repeatable")
    p.add_argument("--source", choices=("displayed", "presented"), default="displayed")
    p.add_argument("--min-effect", type=float, default=3.0, help="smallest change in percent that counts (default 3)")
    p.add_argument("--json", action="store_true", help="print JSON with the CSV rows behind every number")
    p.set_defaults(run=cmd_compare)

    p = sub.add_parser("inject", help="write a slowed-down SYNTHETIC copy of a capture")
    p.add_argument("capture")
    p.add_argument("--process", required=True)
    p.add_argument("--scale", type=float, default=1.0, help="multiply every frame interval, e.g. 1.05")
    p.add_argument("--spike-every", type=int, default=0, help="add a spike to every n-th frame")
    p.add_argument("--spike-ms", type=float, default=0.0, help="size of the spike in milliseconds")
    p.set_defaults(run=cmd_inject)

    for name in ("ingest", "list", "compare"):
        sub.choices[name].add_argument("--db", default="frametime.db", help="SQLite file (default frametime.db)")
    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except (ValueError, OSError, EOFError, csv.Error, zlib.error, sqlite3.Error) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
