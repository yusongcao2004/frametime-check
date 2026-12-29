"""Cases that once gave a wrong or misleading result."""
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

from frametime_check.cli import main
from frametime_check.compare import compare
from frametime_check.inject import inject
from frametime_check.reader import read_frames
from frametime_check.store import connect, connect_read_only, ingest, select_runs
from tests.helpers import manifest_entry, write_capture


class EdgeCases(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.conn = connect(self.path("t.db"))
        self.addCleanup(self.conn.close)

    def path(self, name):
        return os.path.join(self.folder, name)

    def write(self, name, lines):
        with open(self.path(name), "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")

    def manifest(self, entries, name="m.json"):
        with open(self.path(name), "w", encoding="utf-8") as handle:
            json.dump(entries, handle)
        return self.path(name)

    def cli(self, *args):
        out = StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            code = main(list(args))
        return code, out.getvalue()

    def test_cpu_start_time_is_in_milliseconds(self):
        self.write("ms.csv", ["Application,CPUStartTime,FrameTime"] + [f"game.exe,{i * 10}.0,10.0" for i in range(100)])
        self.assertAlmostEqual(read_frames(self.path("ms.csv"), "game.exe")[-1].t, 0.99)

    def test_wrong_time_unit_is_noticed(self):
        # a column that claims seconds but advances by 10 per 10 ms frame
        self.write("bad.csv", ["Application,TimeInSeconds,MsBetweenPresents"] + [f"game.exe,{i * 10}.0,10.0" for i in range(100)])
        with self.assertRaisesRegex(ValueError, "unit of the time column"):
            read_frames(self.path("bad.csv"), "game.exe")

    def test_generated_frames_and_two_swap_chains_are_no_unit_error(self):
        # PresentMon --track_frame_type writes one row per displayed frame; all rows of a Present call share its time
        rows = [f"game.exe,{i * 20}.0,20.0,10.0,{kind},0xA" for i in range(200) for kind in ("Application", "Generated")]
        rows += [f"game.exe,{i * 20}.05,20.0,10.0,Application,0xB" for i in range(200)]
        rows.sort(key=lambda row: float(row.split(",")[1]))
        self.write("gen.csv", ["Application,TimeInMs,MsBetweenPresents,MsBetweenDisplayChange,FrameType,SwapChainAddress"] + rows)
        self.assertEqual(len(read_frames(self.path("gen.csv"), "game.exe")), 600)

    def test_label_of_another_manifest_is_not_taken_over(self):
        bounds = write_capture(self.path("a.csv"), [(1000, 10.0)] * 2)
        ingest(self.conn, self.manifest(manifest_entry("a.csv", bounds, "x")))
        with self.assertRaisesRegex(ValueError, "already used"):
            ingest(self.conn, self.manifest(manifest_entry("a.csv", bounds, "x", gpu="Other GPU"), "other.json"))
        self.assertEqual(select_runs(self.conn, "x-1", "displayed")[0]["gpu"], "Test GPU")

    def test_renamed_run_does_not_stay_in_the_database(self):
        bounds = write_capture(self.path("a.csv"), [(1000, 10.0)] * 2)
        entry = manifest_entry("a.csv", bounds, "x")
        ingest(self.conn, self.manifest(entry))
        entry["runs"][1]["label"] = "x-two"
        ingest(self.conn, self.manifest(entry))
        self.assertEqual([r["label"] for r in select_runs(self.conn, "x-*", "displayed")], ["x-1", "x-two"])

    def test_failed_ingest_changes_nothing(self):
        bounds = write_capture(self.path("a.csv"), [(1000, 10.0)] * 2)
        entry = manifest_entry("a.csv", bounds, "x")
        ingest(self.conn, self.manifest(entry))
        entry["runs"][1]["label"] = "x-1"
        with self.assertRaisesRegex(ValueError, "used twice"):
            ingest(self.conn, self.manifest(entry))
        self.assertEqual(len(select_runs(self.conn, "x-*", "displayed")), 2)

    def test_intervals_that_reach_out_of_the_window_are_left_out(self):
        # looking back: a 2 s pause before the window, and the first frame inside was not displayed
        rows = [("0.000", "10.0", "10.0"), ("2.000", "2000.0", "NA"), ("2.010", "10.0", "2010.0")]
        rows += [(f"{2.010 + i * 0.010:.3f}", "10.0", "10.0") for i in range(1, 500)]
        self.write("back.csv", ["Application,TimeInSeconds,MsBetweenPresents,MsBetweenDisplayChange"]
                   + ["game.exe," + ",".join(row) for row in rows])
        # looking ahead: the last frame of the window lasts until the next one, 2 s later
        ahead = [(f"{i * 10}.0", "10.0", "10.0") for i in range(500)] + [("5000.0", "2000.0", "2000.0"), ("7000.0", "10.0", "10.0")]
        self.write("ahead.csv", ["Application,CPUStartTime,FrameTime,DisplayedTime"] + ["game.exe," + ",".join(row) for row in ahead])
        ingest(self.conn, self.manifest([manifest_entry("back.csv", [(1.9, 6.9)], "back"),
                                         manifest_entry("ahead.csv", [(0.0, 5.5)], "ahead")]))
        for label in ("back-1", "ahead-1"):
            for source in ("presented", "displayed"):
                self.assertAlmostEqual(select_runs(self.conn, label, source)[0]["max_ms"], 10.0, msg=f"{label} {source}")

    def test_window_past_the_end_is_refused(self):
        write_capture(self.path("a.csv"), [(1000, 10.0)])
        with self.assertRaisesRegex(ValueError, "window ends"):
            ingest(self.conn, self.manifest(manifest_entry("a.csv", [(0.0, 60.0)], "x")))

    def test_same_stretch_three_times_is_not_three_runs(self):
        write_capture(self.path("a.csv"), [(3000, 10.0)])
        ingest(self.conn, self.manifest(manifest_entry("a.csv", [(0.0, 28.0), (0.0, 28.5), (0.0, 29.0)], "x")))
        runs = select_runs(self.conn, "x-*", "displayed")
        self.assertEqual(compare(runs, runs, [])["status"], "not comparable")

    def test_copy_of_a_capture_is_not_another_run(self):
        write_capture(self.path("a.csv"), [(3000, 10.0)])
        with open(self.path("a.csv"), encoding="utf-8") as handle:
            self.write("copy.csv", handle.read().split("\n"))  # one more empty line, so another SHA-256
        ingest(self.conn, self.manifest([manifest_entry("a.csv", [(0.0, 28.0)], "a"), manifest_entry("copy.csv", [(0.0, 28.0)], "b")]))
        runs = select_runs(self.conn, "*", "displayed")
        self.assertIn("same part", compare(runs, runs, [])["problems"][0])

    def test_label_with_brackets_and_bad_options(self):
        bounds = write_capture(self.path("a.csv"), [(1000, 10.0)] * 3)
        entry = manifest_entry("a.csv", bounds, "x")
        entry["runs"][0]["label"] = "run[1]"
        ingest(self.conn, self.manifest(entry))
        self.assertEqual(select_runs(self.conn, "run[1]", "displayed")[0]["label"], "run[1]")
        runs = select_runs(self.conn, "*", "displayed")
        with self.assertRaisesRegex(ValueError, "not a field"):
            compare(runs, runs, ["drivr"])
        with self.assertRaises(ValueError):
            compare(runs, runs, [], float("nan"))
        with self.assertRaisesRegex(ValueError, "no run label"):
            select_runs(self.conn, " , ", "displayed")

    def test_reading_never_creates_a_database(self):
        with self.assertRaisesRegex(ValueError, "no such database"):
            connect_read_only(self.path("typo.db"))
        self.assertEqual(self.cli("list", "--db", self.path("typo.db"))[0], 1)
        self.assertFalse(os.path.exists(self.path("typo.db")))
        reader = connect_read_only(self.path("t.db"))
        self.addCleanup(reader.close)
        with self.assertRaises(sqlite3.OperationalError):
            reader.execute("DELETE FROM runs")

    def test_damaged_input_gives_one_line(self):
        self.write("cut.csv", ["Application,TimeInMs,MsBetweenPresents", "game.exe,0.0,7.0", "ga"])
        self.write("text.db", ["this is not a database, only a text file with some length"])
        for args in (("suggest-runs", self.path("cut.csv"), "--process", "game.exe"), ("list", "--db", self.path("text.db")),
                     ("ingest", "--db", self.path("t.db"), self.manifest({"capture": "cut.csv"}))):
            code, text = self.cli(*args)
            self.assertEqual(code, 1)
            self.assertTrue(text.startswith("error: "), text)

    def test_inject_with_wrong_process_leaves_no_file(self):
        write_capture(self.path("a.csv"), [(100, 10.0)])
        with self.assertRaisesRegex(ValueError, "no interval"):
            inject(self.path("a.csv"), "wrong.exe", scale=1.05)
        self.assertEqual([name for name in os.listdir(self.folder) if "SYNTHETIC" in name], [])
        good = inject(self.path("a.csv"), "game.exe", scale=1.05)
        with self.assertRaises(ValueError):
            inject(self.path("a.csv"), "wrong.exe", scale=1.05)
        self.assertTrue(good.is_file())  # an earlier copy survives a failed call


if __name__ == "__main__":
    unittest.main()
