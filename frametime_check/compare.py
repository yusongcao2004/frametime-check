"""Decide whether one group of runs is slower than another, or whether the difference is within run-to-run variation."""
from __future__ import annotations

import math
import statistics

from .store import CONFIG_FIELDS

MIN_RUNS = 3
JUDGED = ("avg_fps", "low_1pct_fps")  # both are "higher is better"


def configuration(run: dict) -> dict[str, str]:
    """Everything that has to match for two runs to be comparable."""
    config = {field: run[field] for field in CONFIG_FIELDS}
    config.update({f"settings.{key}": str(value) for key, value in run["settings"].items()})
    return config


def differing_fields(baseline: list[dict], candidate: list[dict], vary: list[str]) -> list[str]:
    """Reasons why the two groups are not like for like. An empty list means they can be compared."""
    problems: list[str] = []
    for name, group in (("baseline", baseline), ("candidate", candidate)):
        for run in group[1:]:
            for key in sorted(set(configuration(group[0])) | set(configuration(run))):
                if configuration(group[0]).get(key) != configuration(run).get(key):
                    problems.append(f"{name} runs {group[0]['label']} and {run['label']} differ in {key}")
        for i, run in enumerate(group):
            for other in group[i + 1:]:
                same_rows = (run["sha256"] == other["sha256"]
                             and run["first_row"] <= other["last_row"] and other["first_row"] <= run["last_row"])
                same_numbers = all(run[key] == other[key] for key in ("frames", "duration_s", "p99_ms", "max_ms"))
                if same_rows or same_numbers:  # the second catches a copy of the capture, e.g. .csv next to .csv.gz
                    problems.append(f"{name} runs {run['label']} and {other['label']} use the same part of the capture")
    a, b = configuration(baseline[0]), configuration(candidate[0])
    allowed = set(vary) | {f"settings.{key}" for key in vary}
    for key in sorted(set(a) | set(b)):
        if a.get(key) != b.get(key) and key not in allowed:
            problems.append(f"{key}: baseline has {a.get(key)!r}, candidate has {b.get(key)!r}")
    return problems


def spread_pct(values: list[float]) -> float:
    """Distance between the best and the worst run of a group, in percent of the median."""
    return (max(values) - min(values)) / statistics.median(values) * 100.0


def judge(baseline: list[float], candidate: list[float], min_effect: float) -> dict:
    """Compare one metric (higher is better) between two groups of runs.

    A difference is reported only if the groups do not overlap at all and the change of the medians is at least
    as large as the spread between repeated runs (and at least min_effect percent). Anything else is
    "inconclusive", which means "not shown", not "equal".
    """
    base, cand = statistics.median(baseline), statistics.median(candidate)
    change = (cand - base) / base * 100.0
    noise = max(spread_pct(baseline), spread_pct(candidate))
    threshold = max(min_effect, noise)
    overlap = not (max(candidate) < min(baseline) or min(candidate) > max(baseline))
    if overlap:
        verdict, reason = "inconclusive", "the two groups overlap"
    elif abs(change) < threshold:
        verdict, reason = "inconclusive", f"the change is smaller than the threshold of {threshold:.1f}%"
    else:
        verdict, reason = ("slower" if change < 0 else "faster"), "groups do not overlap and the change exceeds the threshold"
    return {"baseline_median": base, "candidate_median": cand, "change_pct": change,
            "baseline_spread_pct": spread_pct(baseline), "candidate_spread_pct": spread_pct(candidate),
            "noise_pct": noise, "threshold_pct": threshold, "groups_overlap": overlap,
            "verdict": verdict, "reason": reason}


def evidence(run: dict) -> dict:
    """Where the numbers of one run come from."""
    return {"label": run["label"], "capture": run["capture"], "sha256": run["sha256"][:12],
            "csv_rows": [run["first_row"], run["last_row"]], "frames": run["frames"],
            **{metric: round(run[metric], 3) for metric in JUDGED}}


def compare(baseline: list[dict], candidate: list[dict], vary: list[str], min_effect: float = 3.0) -> dict:
    """Full comparison. 'status' is 'ok', 'not comparable' or 'not enough runs'."""
    if not (math.isfinite(min_effect) and min_effect >= 0):
        raise ValueError(f"the smallest effect has to be 0 or more, got {min_effect}")
    known = {key for run in baseline + candidate for key in configuration(run)}
    for name in vary:
        if name not in known and f"settings.{name}" not in known:
            raise ValueError(f"'{name}' is not a field or setting of these runs; known: {', '.join(sorted(known))}")
    result = {"status": "ok", "vary": vary, "min_effect_pct": min_effect,
              "baseline": [evidence(run) for run in baseline], "candidate": [evidence(run) for run in candidate]}
    problems = differing_fields(baseline, candidate, vary)
    if problems:
        return {**result, "status": "not comparable", "problems": problems}
    if len(baseline) < MIN_RUNS or len(candidate) < MIN_RUNS:
        return {**result, "status": "not enough runs",
                "problems": [f"each group needs at least {MIN_RUNS} runs; got {len(baseline)} and {len(candidate)}"]}
    result["metrics"] = {metric: judge([run[metric] for run in baseline], [run[metric] for run in candidate], min_effect)
                         for metric in JUDGED}
    return result
