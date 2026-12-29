import unittest

from frametime_check.metrics import low_fps, percentile, run_metrics


class MetricsTest(unittest.TestCase):
    def test_small_run_with_known_values(self):
        # 99 frames of 10 ms and one of 110 ms: total 990 + 110 = 1100 ms = 1.1 s.
        m = run_metrics([10.0] * 99 + [110.0])
        self.assertEqual(m["frames"], 100)
        self.assertAlmostEqual(m["duration_s"], 1.1)
        self.assertAlmostEqual(m["avg_fps"], 100 / 1.1)          # 90.909..., not the mean of per-frame FPS (99.09)
        self.assertAlmostEqual(m["low_1pct_fps"], 1000 / 110)    # slowest 1 of 100 frames is the 110 ms frame: 9.09 fps
        self.assertEqual(m["p99_ms"], 10.0)                      # 99th of 100 sorted values: the spike is invisible here
        self.assertEqual(m["max_ms"], 110.0)

    def test_one_percent_low_averages_the_slowest_frames(self):
        # 1000 frames: the slowest 10 are five of 50 ms and five of 30 ms, mean 40 ms, so 25 fps.
        intervals = [10.0] * 990 + [50.0] * 5 + [30.0] * 5
        self.assertAlmostEqual(low_fps(intervals, 100), 25.0)
        self.assertAlmostEqual(low_fps(intervals, 1000), 20.0)   # slowest 1 of 1000: one 50 ms frame

    def test_short_run_uses_the_single_slowest_frame(self):
        self.assertAlmostEqual(low_fps([10.0, 20.0, 40.0], 100), 25.0)

    def test_percentile_nearest_rank(self):
        values = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]
        self.assertEqual(percentile(values, 50), 5.0)
        self.assertEqual(percentile(values, 95), 10.0)
        self.assertEqual(percentile(values, 10), 1.0)

    def test_empty_run_is_an_error(self):
        with self.assertRaises(ValueError):
            run_metrics([])


if __name__ == "__main__":
    unittest.main()
