import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from frametime_check.cli import main
from frametime_check.compare import compare, judge
from frametime_check.inject import inject
from frametime_check.reader import read_frames
from frametime_check.runs import suggest_runs, window
from frametime_check.store import connect, ingest, select_runs
from tests.helpers import manifest_entry, write_capture


class Workspace(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.dir.name, "t.db")

    def tearDown(self):
        self.dir.cleanup()

    def path(self, name):
        return os.path.join(self.dir.name, name)

    def connect(self):
        conn = connect(self.db)
        self.addCleanup(conn.close)
        return conn

    def capture(self, name, runs, **kwargs):
        return write_capture(self.path(name), runs, **kwargs)

    def manifest(self, name, entries):
        with open(self.path(name), "w", encoding="utf-8") as handle:
            json.dump(entries, handle)
        return self.path(name)

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue() + err.getvalue()


class RunsTest(Workspace):
    def test_window_by_seconds_and_by_wall_clock(self):
        bounds = self.capture("a.csv", [(1000, 10.0), (1000, 10.0)])
        frames = read_frames(self.path("a.csv"), "game.exe")
        first = window(frames, *bounds[0])
        self.assertEqual(len(first), 1000)
        # the capture starts at 10:00:00; the second run starts after 10 s of frames and a 5 s gap
        by_clock = window(frames, "10:00:14", "10:00:26")
        self.assertEqual(len(by_clock), 1000)
        self.assertEqual(by_clock[0].row, window(frames, *bounds[1])[0].row)

    def test_suggest_runs_splits_at_the_gap(self):
        self.capture("a.csv", [(3000, 10.0), (2500, 10.0), (500, 10.0)])
        stretches = suggest_runs(read_frames(self.path("a.csv"), "game.exe"))
        self.assertEqual([len(s) for s in stretches], [3000, 2500])  # the 5 s stretch is shorter than 20 s


class StoreTest(Workspace):
    def test_ingest_twice_stores_nothing_twice(self):
        bounds = self.capture("a.csv", [(3000, 10.0)] * 3)
        manifest = self.manifest("m.json", manifest_entry("a.csv", bounds, "base"))
        conn = self.connect()
        self.assertEqual(ingest(conn, manifest), ["base-1", "base-2", "base-3"])
        ingest(conn, manifest)
        counts = [conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("captures", "runs", "metrics")]
        self.assertEqual(counts, [1, 3, 6])
        run = select_runs(conn, "base-1", "displayed")[0]
        self.assertEqual(run["frames"], 2999)                  # first frame of the window is left out
        self.assertAlmostEqual(run["avg_fps"], 100.0, delta=0.2)
        self.assertEqual(run["first_row"], 2)

    def test_frames_of_a_minor_swap_chain_are_left_out(self):
        lines = ["Application,SwapChainAddress,TimeInSeconds,MsBetweenPresents,MsBetweenDisplayChange"]
        for i in range(3000):
            lines.append(f"game.exe,0xAAA,{i * 0.010:.4f},10.0,10.0")
            if i % 100 == 0:   # an overlay that presents rarely on its own swap chain
                lines.append(f"game.exe,0xBBB,{i * 0.010 + 0.001:.4f},1000.0,1000.0")
        with open(self.path("two.csv"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
        entry = manifest_entry("two.csv", [(0.0, 29.9), (0.0, 29.9), (0.0, 29.9)], "two")
        conn = self.connect()
        ingest(conn, self.manifest("m.json", entry))
        run = select_runs(conn, "two-1", "displayed")[0]
        self.assertEqual(run["other_swap_chain_frames"], 30)
        self.assertAlmostEqual(run["avg_fps"], 100.0)
        self.assertAlmostEqual(run["max_ms"], 10.0)

    def test_unknown_label_is_an_error(self):
        with self.assertRaises(ValueError):
            select_runs(self.connect(), "nothing-*", "displayed")


class JudgeTest(unittest.TestCase):
    def test_identical_groups(self):
        self.assertEqual(judge([100.0, 101.0, 99.0], [100.0, 101.0, 99.0], 3.0)["verdict"], "inconclusive")

    def test_clear_slowdown(self):
        result = judge([100.0, 101.0, 99.0], [90.0, 91.0, 89.5], 3.0)
        self.assertEqual(result["verdict"], "slower")
        self.assertAlmostEqual(result["change_pct"], -10.0)

    def test_overlap_blocks_a_verdict(self):
        result = judge([100.0, 96.0, 99.0], [97.0, 90.0, 91.0], 3.0)
        self.assertEqual(result["verdict"], "inconclusive")
        self.assertIn("overlap", result["reason"])

    def test_change_within_the_spread_blocks_a_verdict(self):
        # no overlap, but baseline runs differ by 8% of their median while the medians differ by 6.1%
        result = judge([104.0, 98.0, 96.0], [95.0, 92.0, 91.0], 3.0)
        self.assertFalse(result["groups_overlap"])
        self.assertEqual(result["verdict"], "inconclusive")
        self.assertIn("threshold", result["reason"])

    def test_faster(self):
        self.assertEqual(judge([60.0, 61.0, 60.5], [80.0, 81.0, 79.0], 3.0)["verdict"], "faster")


class CompareTest(Workspace):
    def stored(self, entries):
        conn = self.connect()
        ingest(conn, self.manifest("m.json", entries))
        return conn

    def test_scaled_capture_is_slower_in_both_metrics(self):
        base = self.capture("base.csv", [(3000, 10.0)] * 3, seed=1)
        cand = self.capture("cand.csv", [(3000, 11.0)] * 3, seed=2)
        conn = self.stored([manifest_entry("base.csv", base, "base"),
                            manifest_entry("cand.csv", cand, "cand", settings={"mode": "b"})])
        result = compare(select_runs(conn, "base-*", "displayed"), select_runs(conn, "cand-*", "displayed"), ["mode"])
        self.assertEqual(result["status"], "ok")
        self.assertEqual({m: v["verdict"] for m, v in result["metrics"].items()},
                         {"avg_fps": "slower", "low_1pct_fps": "slower"})
        self.assertEqual(result["baseline"][0]["csv_rows"][0], 2)

    def test_spikes_show_in_one_percent_low_only(self):
        base = self.capture("base.csv", [(3000, 10.0)] * 3, seed=1)
        spiky = inject(self.path("base.csv"), "game.exe", spike_every=300, spike_ms=40.0)
        self.assertIn("SYNTHETIC", spiky.name)
        with self.assertRaises(ValueError):
            inject(str(spiky), "game.exe", scale=1.1)
        frames = read_frames(str(spiky), "game.exe")
        original = read_frames(self.path("base.csv"), "game.exe")
        self.assertEqual([f.t for f in frames], [f.t for f in original])     # the time column is untouched
        self.assertAlmostEqual(frames[299].presented_ms - original[299].presented_ms, 40.0, places=3)
        self.assertAlmostEqual(frames[298].presented_ms, original[298].presented_ms, places=3)
        conn = self.stored([manifest_entry("base.csv", base, "base"),
                            manifest_entry(spiky.name, base, "spiky", settings={"mode": "b"})])
        result = compare(select_runs(conn, "base-*", "displayed"), select_runs(conn, "spiky-*", "displayed"), ["mode"])
        self.assertEqual(result["metrics"]["avg_fps"]["verdict"], "inconclusive")
        self.assertEqual(result["metrics"]["low_1pct_fps"]["verdict"], "slower")

    def test_different_gpu_is_refused_unless_allowed(self):
        base = self.capture("base.csv", [(3000, 10.0)] * 3, seed=1)
        cand = self.capture("cand.csv", [(3000, 10.0)] * 3, seed=2)
        self.stored([manifest_entry("base.csv", base, "base"), manifest_entry("cand.csv", cand, "cand", gpu="Other GPU")])
        code, text = self.cli("compare", "--db", self.db, "--baseline", "base-*", "--candidate", "cand-*")
        self.assertEqual(code, 2)
        self.assertIn("NOT COMPARABLE", text)
        self.assertIn("gpu", text)
        code, text = self.cli("compare", "--db", self.db, "--baseline", "base-*", "--candidate", "cand-*", "--vary", "gpu")
        self.assertEqual(code, 0)
        self.assertIn("inconclusive", text)

    def test_two_runs_are_not_enough(self):
        base = self.capture("base.csv", [(3000, 10.0)] * 3, seed=1)
        self.stored(manifest_entry("base.csv", base, "base"))
        code, text = self.cli("compare", "--db", self.db, "--baseline", "base-1,base-2", "--candidate", "base-3")
        self.assertEqual(code, 2)
        self.assertIn("NOT ENOUGH RUNS", text)

    def test_mixed_configuration_inside_a_group_is_refused(self):
        base = self.capture("base.csv", [(3000, 10.0)] * 3, seed=1)
        entry = manifest_entry("base.csv", base, "base")
        entry["runs"][2]["settings"] = {"mode": "b"}
        conn = self.stored(entry)
        runs = select_runs(conn, "base-*", "displayed")
        self.assertEqual(compare(runs, runs, [])["status"], "not comparable")

    def test_cli_end_to_end(self):
        base = self.capture("base.csv", [(3000, 10.0)] * 3, seed=1)
        manifest = self.manifest("m.json", manifest_entry("base.csv", base, "base"))
        code, text = self.cli("suggest-runs", self.path("base.csv"))
        self.assertIn("game.exe", text)
        code, text = self.cli("suggest-runs", self.path("base.csv"), "--process", "game.exe")
        self.assertIn("3 stretches", text)
        self.assertEqual(self.cli("ingest", "--db", self.db, manifest)[0], 0)
        code, text = self.cli("list", "--db", self.db)
        self.assertIn("base-3", text)
        code, text = self.cli("compare", "--db", self.db, "--baseline", "base-*", "--candidate", "base-*", "--json")
        self.assertEqual(json.loads(text)["metrics"]["avg_fps"]["verdict"], "inconclusive")


def suggest_bounds(frames):
    return [(s[0].t, s[-1].t) for s in suggest_runs(frames)]


if __name__ == "__main__":
    unittest.main()
