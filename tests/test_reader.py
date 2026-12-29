import os
import tempfile
import unittest
from datetime import datetime

from frametime_check.reader import list_processes, parse_wall, read_frames


def write(text):
    handle = tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8")
    handle.write(text)
    handle.close()
    return handle.name


class ReaderTest(unittest.TestCase):
    def tearDown(self):
        for path in getattr(self, "paths", []):
            os.unlink(path)

    def capture(self, text):
        self.paths = getattr(self, "paths", []) + [write(text)]
        return self.paths[-1]

    def test_presentmon_2_columns_and_mixed_processes(self):
        path = self.capture(
            "Application,FrameType,CPUStartDateTime,MsBetweenPresents,MsBetweenDisplayChange\n"
            "game.exe,Application,2026-01-05 10:00:00.000000000,0,0\n"
            "dwm.exe,Application,2026-01-05 10:00:00.005000000,16.7,16.7\n"
            "Game.exe,Application,2026-01-05 10:00:00.010000000,10.0,NA\n"
            "game.exe,Generated,2026-01-05 10:00:00.020500000,10.5,9.5\n")
        self.assertEqual(list_processes(path), {"game.exe": 2, "dwm.exe": 1, "Game.exe": 1})
        frames = read_frames(path, "GAME.EXE")
        self.assertEqual([f.row for f in frames], [2, 4, 5])
        self.assertAlmostEqual(frames[2].t, 0.0205)
        self.assertEqual(frames[1].presented_ms, 10.0)
        self.assertIsNone(frames[1].displayed_ms)            # NA: the frame was not displayed
        self.assertIsNone(frames[0].displayed_ms)            # 0 is treated the same way
        self.assertEqual(frames[2].displayed_ms, 9.5)
        self.assertEqual(frames[2].frame_type, "Generated")

    def test_frametime_column_and_seconds(self):
        path = self.capture("ProcessName,TimeInSeconds,FrameTime,DisplayedTime\nx.exe,3.5,8.0,8.1\nx.exe,3.508,8.0,7.9\n")
        frames = read_frames(path, "x.exe")
        self.assertIsNone(frames[0].wall)
        self.assertAlmostEqual(frames[1].t, 0.008)
        self.assertEqual(frames[1].presented_ms, 8.0)
        self.assertEqual(frames[1].displayed_ms, 7.9)

    def test_presentmon_date_time_and_millisecond_columns(self):
        # PresentMon --date_time writes local time without leading zeros in the date and the hour.
        path = self.capture("Application,TimeInDateTime,MsBetweenPresents,MsBetweenDisplayChange,CPUStartDateTime\n"
                            "x.exe,2026-1-5 9:05:01.000000000,7.0,7.0,2026-1-5 9:05:00.990000000\n"
                            "x.exe,2026-1-5 9:05:01.007000000,7.0,7.0,2026-1-5 9:05:00.997000000\n")
        frames = read_frames(path, "x.exe")
        self.assertEqual(frames[0].wall, datetime(2026, 1, 5, 9, 5, 1))
        self.assertAlmostEqual(frames[1].t, 0.007)
        path = self.capture("Application,TimeInMs,MsBetweenPresents\nx.exe,1500.0,7.0\nx.exe,1507.0,7.0\n")
        self.assertAlmostEqual(read_frames(path, "x.exe")[1].t, 0.007)

    def test_gzip_capture(self):
        import gzip
        path = self.capture("")
        with gzip.open(path + ".gz", "wt", encoding="utf-8") as handle:
            handle.write("Application,TimeInMs,MsBetweenPresents\nx.exe,0.0,7.0\nx.exe,7.0,7.0\n")
        self.paths.append(path + ".gz")
        self.assertEqual(len(read_frames(path + ".gz", "x.exe")), 2)

    def test_raw_counter_ticks_are_refused(self):
        path = self.capture("Application,TimeInQPC,MsBetweenPresents\nx.exe,2076674276,7.0\n")
        with self.assertRaises(ValueError):
            read_frames(path, "x.exe")

    def test_cpu_busy_plus_wait_fallback(self):
        path = self.capture("Application,CPUStartTime,CPUBusy,CPUWait\nx.exe,0.0,6.0,2.5\n")
        self.assertEqual(read_frames(path, "x.exe")[0].presented_ms, 8.5)

    def test_unusable_file_names_its_columns(self):
        path = self.capture("Application,Foo,Bar\nx.exe,1,2\n")
        with self.assertRaises(ValueError) as caught:
            read_frames(path, "x.exe")
        self.assertIn("Foo, Bar", str(caught.exception))

    def test_parse_wall_variants(self):
        expected = datetime(2026, 1, 5, 10, 14, 5, 123456)
        for text in ("2026-01-05 10:14:05.123456789", "2026-01-05T10:14:05.123456Z", "2026-01-05 10:14:05.123456+00:00"):
            self.assertEqual(parse_wall(text), expected)
        self.assertEqual(parse_wall("2026-01-05 9:05:01"), datetime(2026, 1, 5, 9, 5, 1))


if __name__ == "__main__":
    unittest.main()
