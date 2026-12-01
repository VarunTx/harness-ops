"""Shared helpers for reading EvalRun JSON files and summarizing them.

Used by rescore_deterministic.py, run_repeats.py and judge_agreement.py.
Standard library only, so the stats are easy to audit.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import statistics
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

DATASETS = {
    "dev": ROOT / "backend" / "eval_dataset.json",
    "holdout": ROOT / "backend" / "holdout_dataset.json",
    "v2-dev": ROOT / "backend" / "datasets" / "v2_dev.json",
    "v2-holdout": ROOT / "backend" / "datasets" / "v2_holdout.json",
}


def detect_dataset(run: dict, label: str) -> str:
    """Dataset of a saved run: its `dataset` field, else the filename prefix, else dev.

    Files saved before the field existed are named `holdout-<tag>-...` or
    `<tag>-...`. Prefixes must be followed by `-` and longer names are tried
    first, so `v2-20261021-112611.json` (harness v2 on the dev set) stays `dev`
    and is not mistaken for the `v2-dev` dataset.
    """
    recorded = run.get("dataset")
    if recorded:
        if recorded not in DATASETS:
            raise ValueError(f"{label}: unknown dataset '{recorded}'. Known: {', '.join(DATASETS)}")
        return recorded
    for name in sorted(DATASETS, key=len, reverse=True):
        if label.startswith(name + "-"):
            return name
    return "dev"


def load_dataset(name: str) -> dict[int, dict]:
    return {item["id"]: item for item in json.loads(DATASETS[name].read_text(encoding="utf-8"))}


def load_run(path: str | Path) -> dict | None:
    """Load an EvalRun JSON file; returns None for files that are not eval runs."""
    with open(path, encoding="utf-8") as handle:
        run = json.load(handle)
    if "details_json" not in run:
        return None
    details = run["details_json"]
    run["details"] = json.loads(details) if isinstance(details, str) else details
    label = os.path.splitext(os.path.basename(str(path)))[0]
    run["label"] = label
    run["dataset"] = detect_dataset(run, label)
    return run


def rescore(run: dict) -> dict:
    """Add det_passed / det_failed_checks to every item using the current dataset checks."""
    from app.checks import run_checks

    items = load_dataset(run["dataset"])
    for detail in run["details"]:
        # tool_steps is absent from runs saved before it was recorded; only items with tool checks need it.
        result = run_checks(
            items[detail["id"]], detail.get("agent_answer", ""), detail.get("escalated", False), detail.get("tool_steps")
        )
        detail["det_passed"] = result["passed"]
        detail["det_failed_checks"] = result["failed_checks"]
    return run


def mean_sd(values: list[float]) -> tuple[float, float]:
    if not values:
        return float("nan"), float("nan")
    return statistics.fmean(values), (statistics.stdev(values) if len(values) > 1 else 0.0)


def bootstrap_ci(per_item: list[float], iterations: int = 2000, seed: int = 0) -> tuple[float, float]:
    """95% percentile CI for the mean, resampling *questions* (the small, fixed test set)."""
    if not per_item:
        return float("nan"), float("nan")
    rng = random.Random(seed)
    n = len(per_item)
    means = sorted(statistics.fmean(rng.choices(per_item, k=n)) for _ in range(iterations))
    return means[int(0.025 * iterations)], means[int(0.975 * iterations) - 1]


def summarize_group(runs: list[dict]) -> dict:
    """Statistics for repeated runs of one dataset at one harness commit."""
    judge_acc = [sum(d["passed"] for d in r["details"]) / len(r["details"]) for r in runs]
    det_acc = [sum(d["det_passed"] for d in r["details"]) / len(r["details"]) for r in runs]
    per_q_judge: dict[int, list[bool]] = defaultdict(list)
    per_q_det: dict[int, list[bool]] = defaultdict(list)
    pairs = []
    for r in runs:
        for d in r["details"]:
            per_q_judge[d["id"]].append(bool(d["passed"]))
            per_q_det[d["id"]].append(bool(d["det_passed"]))
            pairs.append((bool(d["passed"]), bool(d["det_passed"])))
    rates = {qid: statistics.fmean(v) for qid, v in per_q_judge.items()}
    flaky = sorted(qid for qid, rate in rates.items() if 0 < rate < 1)
    return {
        "runs": len(runs),
        "questions": len(per_q_judge),
        "judge_mean_sd": mean_sd(judge_acc),
        "judge_min_max": (min(judge_acc), max(judge_acc)),
        "judge_ci": bootstrap_ci(list(rates.values())),
        "det_mean_sd": mean_sd(det_acc),
        "pass_all_runs": sum(all(v) for v in per_q_judge.values()),
        "pass_any_run": sum(any(v) for v in per_q_judge.values()),
        "flaky_questions": flaky,
        "judge_det_agreement": statistics.fmean(j == d for j, d in pairs),
        "judge_only_pass": sum(j and not d for j, d in pairs),
        "det_only_pass": sum(d and not j for j, d in pairs),
        "escalation_mean": statistics.fmean(
            sum(bool(d.get("escalated")) for d in r["details"]) for r in runs
        ),
    }


def pct(x: float) -> str:
    return f"{100 * x:.1f}%"


V2_HOLDOUT_HASH_FILE = ROOT / "benchmark" / "v2_holdout.sha256"


def file_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def recorded_sha256(hash_file: Path = V2_HOLDOUT_HASH_FILE) -> str:
    """The hash on the first non-comment line of a `sha256sum`-style file."""
    for line in Path(hash_file).read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            return line.split()[0]
    raise ValueError(f"No hash recorded in {hash_file}")
