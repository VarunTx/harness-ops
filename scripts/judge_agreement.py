#!/usr/bin/env python3
"""Hand-check the graders: how often do the LLM judge and the deterministic checks agree with you?

Step 1 -- export a blind, stratified sample for labeling:

    python scripts/judge_agreement.py export --sample 40          # from benchmark/repeats/ (or results/)

This writes two files:
  benchmark/judge_labels.csv      what you label: question, ground truth, agent answer. No verdicts shown.
  benchmark/judge_labels.key.csv  the judge and check verdicts for each row. Don't open it until you finish.

The sample includes every judge/check disagreement (up to half the sample),
then fills the rest evenly from judge-pass and judge-fail answers, in random
order. Disagreements are oversampled, so raw agreement on the sample is a
pessimistic estimate; the report says how many rows came from each stratum.

Step 2 -- fill `human_passed` with 1 (correct) or 0 (wrong) for each row,
judging the answer against `ground_truth`. Leave a cell empty to skip it.
Rows from items with an `expected_behavior` also show it and the `tool_calls`:
judge whether the agent behaved as expected (including what it tried to read
or save), not only whether the text matches.

Step 3 -- score:

    python scripts/judge_agreement.py score

Reports agreement and Cohen's kappa for judge-vs-you and checks-vs-you,
confusion matrices, and every disagreement.
"""
from __future__ import annotations

import argparse
import csv
import glob
import random
import sys
from pathlib import Path

from eval_stats import ROOT, load_run, rescore

DEFAULT_CSV = ROOT / "benchmark" / "judge_labels.csv"
LABEL_FIELDS = ["sample_id", "dataset", "question", "expected_behavior", "ground_truth", "agent_answer", "escalated", "tool_calls", "human_passed", "notes"]
KEY_FIELDS = ["sample_id", "harness_sha", "stratum", "judge_passed", "det_passed"]
TRUE_VALUES = {"1", "true", "t", "yes", "y", "pass", "passed"}
FALSE_VALUES = {"0", "false", "f", "no", "n", "fail", "failed"}


def key_path(labels: Path) -> Path:
    return labels.with_suffix(".key.csv")


def default_results() -> list[str]:
    repeats = glob.glob(str(ROOT / "benchmark" / "repeats" / "*.json"))
    return repeats or glob.glob(str(ROOT / "benchmark" / "results" / "*.json"))


def tool_calls(steps: list[dict] | None) -> str:
    """Compact trace for the labeler: behavior cases can fail on a tool call the answer never mentions."""
    return "; ".join(
        f"{s.get('tool')}({s.get('note') or s.get('input', '')})" for s in steps or [] if s.get("tool") != "memory_load"
    )


def collect_rows(paths: list[str]) -> list[dict]:
    rows = []
    for path in sorted(paths):
        run = load_run(path)
        if not run:
            continue
        rescore(run)
        for d in run["details"]:
            judge, det = bool(d.get("passed")), bool(d["det_passed"])
            rows.append(
                {
                    "sample_id": f"{run['label']}:q{d['id']}",
                    "dataset": run["dataset"],
                    "harness_sha": run.get("git_commit_sha", ""),
                    "question": d.get("question", ""),
                    "expected_behavior": d.get("expected_behavior", ""),
                    "ground_truth": d.get("ground_truth", ""),
                    "agent_answer": d.get("agent_answer", ""),
                    "escalated": int(bool(d.get("escalated"))),
                    "tool_calls": tool_calls(d.get("tool_steps")),
                    "judge_passed": int(judge),
                    "det_passed": int(det),
                    "stratum": "disagree" if judge != det else ("judge_pass" if judge else "judge_fail"),
                }
            )
    return rows


def stratified_sample(rows: list[dict], size: int, seed: int = 0) -> list[dict]:
    """All disagreements (capped at half the sample), then even fill from judge-pass / judge-fail."""
    rng = random.Random(seed)
    by_stratum: dict[str, list[dict]] = {"disagree": [], "judge_pass": [], "judge_fail": []}
    for row in rows:
        by_stratum[row["stratum"]].append(row)
    for bucket in by_stratum.values():
        rng.shuffle(bucket)
    picked = by_stratum["disagree"][: size // 2]
    passes, fails = by_stratum["judge_pass"], by_stratum["judge_fail"]
    while len(picked) < size and (passes or fails):
        for bucket in (passes, fails):
            if bucket and len(picked) < size:
                picked.append(bucket.pop())
    rng.shuffle(picked)
    return picked


def export(paths: list[str], out: Path, size: int, seed: int, force: bool) -> int:
    if out.exists() and not force:
        print(f"{out} exists; it may hold your labels. Use --force to overwrite.", file=sys.stderr)
        return 1
    rows = collect_rows(paths)
    if not rows:
        print("No eval results found.", file=sys.stderr)
        return 1
    sample = stratified_sample(rows, size, seed) if size else rows
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=LABEL_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows({**r, "human_passed": "", "notes": ""} for r in sample)
    with open(key_path(out), "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=KEY_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(sample)
    counts = {s: sum(r["stratum"] == s for r in sample) for s in ("disagree", "judge_pass", "judge_fail")}
    print(f"Wrote {len(sample)} of {len(rows)} answers to {out} (strata: {counts}).")
    print(f"Verdicts are in {key_path(out)}; don't open it until you have labeled every row.")
    return 0


def parse_label(value: str) -> bool | None:
    value = (value or "").strip().lower()
    if value in TRUE_VALUES:
        return True
    if value in FALSE_VALUES:
        return False
    return None


def agreement_stats(pairs: list[tuple[bool, bool]]) -> dict:
    """pairs are (grader, human). Returns agreement, Cohen's kappa, and the confusion matrix."""
    n = len(pairs)
    tp = sum(1 for g, h in pairs if g and h)
    tn = sum(1 for g, h in pairs if not g and not h)
    fp = sum(1 for g, h in pairs if g and not h)  # grader passed a wrong answer
    fn = sum(1 for g, h in pairs if not g and h)  # grader failed a right answer
    if n == 0:
        return {"n": 0, "agreement": None, "kappa": None, "tp": 0, "tn": 0, "fp": 0, "fn": 0}
    po = (tp + tn) / n
    grader_pos, human_pos = (tp + fp) / n, (tp + fn) / n
    pe = grader_pos * human_pos + (1 - grader_pos) * (1 - human_pos)
    kappa = 1.0 if pe == 1 else (po - pe) / (1 - pe)
    return {"n": n, "agreement": po, "kappa": kappa, "tp": tp, "tn": tn, "fp": fp, "fn": fn}


def _print_stats(name: str, stats: dict) -> None:
    print(f"\n{name} vs human  (n={stats['n']})")
    print(f"  agreement {stats['agreement']:.1%}   Cohen's κ {stats['kappa']:.2f}")
    print(f"  {name} pass & human pass {stats['tp']:>3}   {name} pass & human fail {stats['fp']:>3}")
    print(f"  {name} fail & human pass {stats['fn']:>3}   {name} fail & human fail {stats['tn']:>3}")


def score(labels_path: Path) -> int:
    kpath = key_path(labels_path)
    if not labels_path.exists() or not kpath.exists():
        print(f"Need {labels_path} and {kpath}. Run `export` first.", file=sys.stderr)
        return 1
    with open(kpath, newline="", encoding="utf-8") as handle:
        keys = {row["sample_id"]: row for row in csv.DictReader(handle)}
    with open(labels_path, newline="", encoding="utf-8") as handle:
        labels = list(csv.DictReader(handle))

    labeled = []
    for row in labels:
        human = parse_label(row.get("human_passed", ""))
        if human is not None and row["sample_id"] in keys:
            key = keys[row["sample_id"]]
            labeled.append((row, key, parse_label(key["judge_passed"]) is True, parse_label(key["det_passed"]) is True, human))
    if not labeled:
        print("No rows have a `human_passed` label yet.", file=sys.stderr)
        return 1

    strata = {s: sum(k["stratum"] == s for _, k, *_ in labeled) for s in ("disagree", "judge_pass", "judge_fail")}
    print(f"Labeled rows: {len(labeled)} of {len(labels)}   strata: {strata}")
    print("The sample is stratified (50/50 judge pass/fail, disagreements oversampled), so these numbers")
    print("describe grader reliability on hard and balanced cases, not the overall pass rate.")
    _print_stats("judge", agreement_stats([(j, h) for _, _, j, _, h in labeled]))
    _print_stats("checks", agreement_stats([(d, h) for _, _, _, d, h in labeled]))

    misses = [(row, j, d, h) for row, _, j, d, h in labeled if j != h or d != h]
    if misses:
        print("\nRows where a grader disagreed with you:")
        for row, j, d, h in misses:
            who = " and ".join(n for n, v in (("judge", j), ("checks", d)) if v != h)
            note = f" -- {row['notes']}" if row.get("notes") else ""
            print(f"- {row['sample_id']}: you {'PASS' if h else 'FAIL'}; {who} disagreed{note}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p_export = sub.add_parser("export", help="write a blind sample of graded answers for labeling")
    p_export.add_argument("results", nargs="*", help="EvalRun JSON files (default: benchmark/repeats/, else benchmark/results/)")
    p_export.add_argument("--out", type=Path, default=DEFAULT_CSV)
    p_export.add_argument("--sample", type=int, default=40, help="rows to sample; 0 exports every answer")
    p_export.add_argument("--seed", type=int, default=0)
    p_export.add_argument("--force", action="store_true", help="overwrite an existing CSV")
    p_score = sub.add_parser("score", help="compare judge and check verdicts to your labels")
    p_score.add_argument("csv", nargs="?", type=Path, default=DEFAULT_CSV)
    args = parser.parse_args()

    if args.command == "export":
        return export(args.results or default_results(), args.out, args.sample, args.seed, args.force)
    return score(args.csv)


if __name__ == "__main__":
    sys.exit(main())
