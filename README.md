# frametime-check

frametime-check answers one question about game performance captures: is configuration B really slower than configuration A, or is the difference inside the normal variation between runs?

It reads frame-time captures recorded with [PresentMon](https://github.com/GameTechDev/PresentMon) (NVIDIA FrameView writes the same kind of file), computes per-run metrics, stores them in SQLite, and compares two groups of repeated runs. It refuses to compare runs whose declared configuration differs in more than the setting under test. An optional MCP server gives an LLM agent read-only access to the same results.

## What I measured

In December 2026 I recorded the built-in benchmark of Cyberpunk 2077 with PresentMon 2.6.1 on a desktop PC: GeForce RTX 5070 (driver 610.62), Ryzen 7 9800X3D, 32 GB RAM, 2560x1440. It is not my own machine; I had access to it for one session only. Settings: preset "Ray Tracing: Low" (local shadows on; reflections, sun shadows and lighting off), texture quality High, DLSS Super Resolution "Auto", ray reconstruction off, frame generation off, V-Sync off, no frame-rate limit, borderless window. Because DLSS was on Auto, I do not know the internal render resolution.

I ran the benchmark four times in a row. For every run I use the same 60-second window. It starts 3 seconds after the scene has loaded: each run begins with two long frames about 2 seconds apart, and I count from the second one (the published files start just after the first, so only the second is visible there).

| run | average FPS | 1% Low, displayed | 1% Low, presented | slowest frame | game's result screen |
|---|---|---|---|---|---|
| warm-up | 137.0 | 21.5 | 21.0 | 2975 ms | 137.97 |
| run-1 | 144.5 | 102.7 | 90.8 | 14.0 ms | 146.14 |
| run-2 | 144.1 | 102.4 | 92.1 | 13.3 ms | 145.48 |
| run-3 | 144.5 | 102.2 | 92.8 | 13.7 ms | 145.95 |

What I take from it:

- **Run-to-run variation.** The three measured runs differ by 0.3 % in average FPS and, in 1% Low, by 0.5 % from displayed intervals and 2.2 % from Present-call intervals. That is what I observed; three runs are too few to call it a detection limit.
- **The first run is different.** The capture shows a gap of 2.98 seconds between two displayed frames near the end of that run. It does not say what the machine was doing in that time. In the average the gap shows up as a drop of 5 %; in 1% Low it is a drop from about 102 to 21.5 FPS. This one interval causes nearly all of the difference: without it the run would show 144.1 FPS and a 1% Low of 97.0. I treat the first run as warm-up and leave it out.
- **The interval column matters for 1% Low.** Over the same capture window, 1% Low is about 102 FPS from displayed intervals and about 92 FPS from Present-call intervals: the Present calls are less evenly spaced than the frames on screen. The averages match here because no frame in these windows was dropped (every row has a display interval) and frame generation was off in the game, so both columns cover the same frames over the same time. The captures have no `FrameType` column that could confirm the second point.
- **Cross-check with the game.** The result screen showed 146.14, 145.48 and 145.95 FPS for the three measured runs. Over the whole benchmark stretch of about 71 seconds (from the second long opening frame to the long frame that ends the benchmark, both left out) my capture gives 145.05, 144.53 and 145.01, which is 0.6 to 0.7 % lower, in the same order. I do not know which window the game averages over. The numbers from the result screen were transcribed from the screen; they are not in the data files.

### What went wrong

I had planned a second configuration with frame generation switched on. The setting only takes effect after the game is restarted. I noticed that on the result screen after one run ("frame generation: no"); after the restart the settings page showed it as off again and no longer offered the DLSS options, and my time on the machine ran out before I had a valid run.

That one run is in the data as `stray-1`. It is 8 % slower than the measured runs (132.2 against a median of 144.5 FPS). The game's own result screen also showed a lower value, 133.48 FPS. The capture shows that the GPU was the limit in both cases (`MsGPUBusy` adds up to 99 % of the frame time) and needed about 9 % more time per frame in this run (mean 7.53 against 6.88 ms). It does not show whether that is extra work or a lower clock, and I do not know the cause. The result screen said that frame generation was not active, but I cannot rule out that switching it on in the menu changed something else.

Either way, 0.3 % is the spread of three runs recorded back to back. It says nothing about how much results can shift between two recordings, and the rule below cannot detect such a shift either.

The tool refuses to judge the single run:

```
$ python3 -m frametime_check compare --baseline 'run-?' --candidate stray-1
baseline : run-1, run-2, run-3
candidate: stray-1
intervals: displayed; allowed to differ: nothing
NOT COMPARABLE
  settings.frame_generation: baseline has 'off', candidate has 'switched on in the menu, not active without a restart'

$ python3 -m frametime_check compare --baseline 'run-?' --candidate stray-1 --vary frame_generation
baseline : run-1, run-2, run-3
candidate: stray-1
intervals: displayed; allowed to differ: frame_generation
NOT ENOUGH RUNS
  each group needs at least 3 runs; got 3 and 1
```

So the real data here covers one configuration. It shows the variation I observed across three runs and how the first run differed, not a comparison of two settings.

### Checks with modified copies

To see whether the rule reacts the way I expect, I slowed down copies of the real capture with `inject` (these copies are synthetic and not in the repository):

```
every interval multiplied by 1.05
metric         baseline candidate   change     spread b/c  verdict
avg_fps           144.5     137.6    -4.8%    0.3% / 0.3%  slower
low_1pct_fps      102.4      97.6    -4.8%    0.5% / 0.5%  slower

30 ms added to every 500th frame
metric         baseline candidate   change     spread b/c  verdict
avg_fps           144.5     143.2    -0.8%    0.3% / 0.3%  inconclusive (the change is smaller than the threshold of 3.0%)
low_1pct_fps      102.4      65.5   -36.1%    0.5% / 0.4%  slower
```

Comparing the three measured runs with themselves gives "inconclusive (the two groups overlap)".

### The files

- `data/cyberpunk2077_fg_off.csv.gz`: the four runs, cut out of a 960-second capture with 451,950 frames. Each run is included with about 2 seconds before the start of the measured scene and 1 to 4 seconds after its end (what follows runs at about 300 FPS); the rest of the time between the runs is not included. SHA-256 of the full capture: `5d5cc1c1cf2b32ab9c82a5fd4c47b32e77ac855a05e1af8dab70ead73d9ad738`.
- `data/cyberpunk2077_stray_run.csv.gz`: the stray run, cut out of a 304-second capture. SHA-256 of the full capture: `952c836db36c6b1eb636cbc92d434f6df3878abeba6115851e45ec8bdeaa2c43`.
- `data/manifest.json`: the run windows and the configuration. `python3 -m frametime_check ingest data/manifest.json` followed by `list` reproduces the table above, except for the last column, which comes from the game's result screen.

## Metrics

All metrics are computed per run from frame intervals in milliseconds.

- **Average FPS** is the number of valid intervals divided by the sum of those intervals in seconds. It is not the mean of the per-frame FPS values.
- **1% Low FPS** is my reading of the definition in NVIDIA's FrameView user guide: "Takes the slowest 1% frames and averages them." I take the `floor(n / 100)` slowest frames (at least one), average their intervals and convert the result to FPS. That equals the harmonic mean of the per-frame FPS values of those frames. The guide does not say whether the average is taken over intervals or over FPS values, and I have not compared my numbers with FrameView's own output. Note that this is the slowest 1% of the frames, which under heavy stutter is more than 1% of the time. **0.1% Low FPS** is the same with `floor(n / 1000)`.
- **p50, p95, p99** are frame-interval percentiles (nearest rank). A percentile is a different thing from 1% Low: a run with a few very long frames can have a normal p99 and a bad 1% Low. One of the tests shows that case with small numbers that are easy to check.

Each metric is computed from two interval columns when the capture has both:

- `displayed`: `MsBetweenDisplayChange`, the time between two frames reaching the screen. The FrameView guide calls this Displayed FPS and says it "should be used to chart displayed FPS". A frame with `NA` or `0` in this column was not displayed and is skipped.
- `presented`: `MsBetweenPresents`, the time between two Present calls. The guide calls this Rendered FPS.

The comparison uses the displayed intervals unless `--source presented` is given.

What goes into a run:

- The run windows come from the manifest. They are declared there, not detected: `suggest-runs` only proposes stretches without a pause, and in these captures the game kept presenting in the menus. A window that ends after the capture is refused, and so is a label that another manifest already uses.
- Intervals that reach out of the window are left out: the first one for columns that measure back to the previous frame (`MsBetweenPresents`, `MsBetweenDisplayChange`), the last one for columns that measure ahead to the next frame (`FrameTime`, `DisplayedTime`).
- PresentMon measures intervals per swap chain. If the process presents on more than one, only the busiest swap chain of the run is used and the number of frames left out is stored.
- Frames whose `FrameType` is not `Application` are counted per run but not treated differently. Without a `FrameType` column the count is empty, which means unknown.

## The verdict rule

The verdict is a screening heuristic for deciding which differences deserve another measurement. It has no calibrated false-positive rate.

First the tool checks that the two groups can be compared at all: the same game, scene, GPU, driver, resolution and settings, except for whatever is named with `--vary`. Each group needs at least three runs, and they must not use the same part of a capture. If a check fails it prints the reason and exits with code 2. This only compares what the manifest declares. It cannot know whether the recording conditions really were the same.

Then, for average FPS and for 1% Low FPS:

1. The value of a group is the median of its runs.
2. The change is (candidate median - baseline median) / baseline median.
3. The spread of a group is (best run - worst run) / median. The noise is the larger of the two spreads.
4. The tool says "slower" or "faster" only if the two groups do not overlap at all and the absolute change is at least as large as the noise and at least 3 % (`--min-effect`).
5. Otherwise it says "inconclusive" and names the condition that failed. Inconclusive means "not shown", not "equal". One noisy run is enough to hide a real difference.

Two things about this rule that I know are weak:

- With three runs per group, two identical configurations end up completely separated by chance in 1 of 10 comparisons (2 of the 20 ways to split six runs), assuming the six runs are exchangeable and there are no ties. The threshold lowers that, but I do not know by how much. The tool also judges two metrics without any correction, and runs recorded one after another are not really exchangeable, for example when the machine warms up.
- The 3 % floor is an arbitrary choice so that tiny differences between very steady runs are not reported. A consistent drop of 1 or 2 % in average FPS can be real, and 1% Low varies more from run to run than average FPS does. The floor can be set per call.

## Usage

Python 3.11 or later. The core needs nothing outside the standard library. Captures may be gzip-compressed (`.csv.gz`). The time column has to be in seconds, milliseconds or date-time; raw performance-counter ticks (`--qpc_time`) are refused.

```sh
# 1. Which processes are in the capture, and where could the runs be?
python3 -m frametime_check suggest-runs capture.csv
python3 -m frametime_check suggest-runs capture.csv --process game.exe

# 2. Describe the runs in a manifest (see examples/manifest.example.json) and store them
python3 -m frametime_check ingest data/manifest.json
python3 -m frametime_check list

# 3. Compare
python3 -m frametime_check compare --baseline 'old-driver-*' --candidate 'new-driver-*' --vary driver
python3 -m frametime_check compare --baseline 'old-driver-*' --candidate 'new-driver-*' --vary driver --json
```

`--json` adds, for every run, the capture file, its SHA-256 prefix and the CSV rows of its window (line numbers, the header is line 1; the first row of the window is not used in the metrics for columns that measure back).

`inject` writes a slowed-down copy of a capture for demonstrations, for example `--scale 1.05` or `--spike-every 300 --spike-ms 40`. The copy is named `*.SYNTHETIC.csv` and the tool will not modify a synthetic file again.

### MCP server (optional)

```sh
pip install -r requirements-mcp.txt
python3 -m frametime_check.mcp_server --db frametime.db
```

It exposes two read-only tools over stdio, `list_runs` and `compare_runs`. They return the same numbers and CSV row references as the command line, so an agent can quote where a finding comes from. It is a thin layer; the comparison itself is plain Python.

A real call on the data above (shortened):

```
compare_runs(baseline="run-?", candidate="stray-1", vary=["frame_generation"])

{
  "status": "not enough runs",
  "baseline": [
    {"label": "run-1", "capture": "cyberpunk2077_fg_off.csv.gz", "sha256": "c8333f743556",
     "csv_rows": [11333, 19999], "frames": 8666, "avg_fps": 144.456, "low_1pct_fps": 102.691},
    ...
  ],
  "candidate": [
    {"label": "stray-1", "capture": "cyberpunk2077_stray_run.csv.gz", "sha256": "c8877adeaf1f",
     "csv_rows": [600, 8533], "frames": 7933, "avg_fps": 132.235, "low_1pct_fps": 96.942}
  ],
  "problems": ["each group needs at least 3 runs; got 3 and 1"]
}
```

## Tests

```sh
python3 -m unittest discover -s tests -t .
```

The tests generate small captures themselves. The comments in the metric tests show the arithmetic behind the expected values. The MCP test is skipped when the `mcp` package is not installed.

## Limits

- Three runs per configuration is few. See the two weak points of the rule above.
- The tool cannot see shader compilation in a first run, thermal state or background load. Those have to be controlled when recording: warm up first, and alternate the configurations (A, B, A, B) instead of recording one after the other.
- It does not interpret generated frames and it does not look at input latency.
- My own captures are one machine, one scene, one session and three measured runs of a single configuration. The background load on that machine was not controlled.

## License

MIT
