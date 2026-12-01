#!/usr/bin/env python3
"""Re-score saved eval answers with the deterministic checks (no API calls).

    python scripts/rescore_deterministic.py                       # benchmark/results/*.json
    python scripts/rescore_deterministic.py benchmark/repeats/*.json --out report.md

Prints, per run, the LLM-judge score next to the deterministic score and lists
every answer where they disagree. Disagreements are where to look first when
hand-checking the judge.

Works for every dataset in eval_stats.DATASETS (dev, holdout, v2-dev,
v2-holdout); the dataset is read from each file's `dataset` field. Tool checks
(v2) use the `tool_steps` saved with each answer and fail if it is missing.
"""
from __future__ import annotations

import argparse
import glob
import sys

from eval_stats import ROOT, load_run, rescore


def report(paths: list[str]) -> str:
    runs = [r for r in (load_run(p) for p in sorted(paths)) if r]
    lines = [
        "| Run | Dataset | Harness | Judge pass | Deterministic pass | Agree |",
        "|---|---|---|---|---|---|",
    ]
    disagreements = []
    for run in runs:
        rescore(run)
        details = run["details"]
        judge = sum(d["passed"] for d in details)
        det = sum(d["det_passed"] for d in details)
        agree = sum(d["passed"] == d["det_passed"] for d in details)
        lines.append(
            f"| {run['label']} | {run['dataset']} | `{run.get('git_commit_sha', '?')}` "
            f"| {judge}/{len(details)} | {det}/{len(details)} | {agree}/{len(details)} |"
        )
        for d in details:
            if d["passed"] != d["det_passed"]:
                verdict = "judge PASS, checks FAIL" if d["passed"] else "judge FAIL, checks PASS"
                why = "; ".join(d["det_failed_checks"]) or f"judge: {d.get('rationale', '')}"
                disagreements.append(f"- `{run['label']}` Q{d['id']}: {verdict} ({why})")
    lines.append("")
    lines.append(f"**Disagreements: {len(disagreements)}**")
    lines.extend(disagreements or ["- none"])
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("results", nargs="*")
    parser.add_argument("--out")
    args = parser.parse_args()
    text = report(args.results or glob.glob(str(ROOT / "benchmark" / "results" / "*.json")))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
