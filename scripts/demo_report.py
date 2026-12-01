#!/usr/bin/env python3
"""Offline evaluation report: no API key, no network, no model calls.

    make demo-report        # prints the report and writes benchmark/REPORT.md

Everything is computed from files in the repository: saved EvalRun JSON in
benchmark/results/ (and benchmark/repeats/ if present), the dataset files, and
the harness snapshots. The only thing read outside them is the tag list of
./harness, read-only, for the leakage check. Nothing here is a new
measurement of the agent.
"""
from __future__ import annotations

import argparse
import glob
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

import check_leakage
import rescore_deterministic
import run_repeats
import summarize_eval
from eval_stats import DATASETS, ROOT, V2_HOLDOUT_HASH_FILE, file_sha256, load_run, recorded_sha256

V4_TAG = "v4-billing-policy"
CHECK_KEYS = ["required", "forbidden", "forbidden_tools", "forbidden_tool_inputs"]


def eval_runs(directory: Path) -> list[dict]:
    """Saved eval runs in a directory (other JSON files there, e.g. Loop 1/2 responses, are skipped)."""
    runs = []
    for path in sorted(glob.glob(str(directory / "*.json"))):
        run = load_run(path)
        if run:
            run["path"] = path
            runs.append(run)
    return runs


def scoreboard_section(runs: list[dict]) -> list[str]:
    lines = ["## 1. v1 scoreboard (saved runs, LLM judge)", ""]
    v1 = [r for r in runs if r["dataset"] in ("dev", "holdout")]
    if not v1:
        return lines + ["No saved v1 runs found.", ""]
    models = sorted({(r.get("agent_model") or "not recorded", r.get("judge_model") or "not recorded") for r in v1})
    lines.append("One run per harness state. Agent / judge model stored in the files: " + "; ".join(f"{a} / {j}" for a, j in models) + ".")
    if any("not recorded" in pair for pair in models):
        lines.append("Runs saved before the model fields existed do not name their models; `benchmark/results.md` describes how they were produced.")
    lines.append("")
    for dataset, title in (("dev", "Development set (14 questions)"), ("holdout", "Held-out set (10 questions)")):
        paths = [r["path"] for r in v1 if r["dataset"] == dataset]
        if paths:
            lines += [f"### {title}", "", summarize_eval.summarize(paths)]
    return lines


def rescore_section(runs: list[dict]) -> list[str]:
    lines = ["## 2. Deterministic re-score vs judge", ""]
    if not runs:
        return lines + ["No saved runs to re-score.", ""]
    lines.append("Saved answers re-scored with the current `checks` in the dataset files.")
    lines.append("The v1 checks were relaxed after reading these same answers, so agreement here is not independent evidence.")
    lines += ["", rescore_deterministic.report([r["path"] for r in runs])]
    return lines


def leakage_section(harness_repo: Path | None) -> list[str]:
    lines = ["## 3. Leakage check", "", "```"]
    any_leak = False
    for suite in check_leakage.SUITES:
        suite_lines, leaks = check_leakage.check_suite(suite, harness_repo)
        lines += suite_lines
        any_leak = any_leak or bool(leaks)
    lines += ["```", "", "Result: " + ("**LEAKS FOUND** (see above)." if any_leak else "no leaks found."),
              "This catches copied questions and copied identifiers, not semantic overlap.", ""]
    return lines


def repeats_section(repeats_dir: Path) -> list[str]:
    lines = ["## 4. Repeated runs", ""]
    paths = sorted(glob.glob(str(repeats_dir / "*.json")))
    if not paths:
        return lines + ["None yet: `benchmark/repeats/` has no result files. `make eval-repeats` needs an API key.", ""]
    return lines + [run_repeats.summary_markdown(paths).split("\n", 2)[2]]


def _tag_exists(harness_repo: Path | None, tag: str) -> bool | None:
    if not harness_repo or not (harness_repo / ".git").exists():
        return None
    done = subprocess.run(["git", "-C", str(harness_repo), "tag", "-l", tag], capture_output=True, text=True)
    return tag in done.stdout.split()


def v2_inventory_section(runs: list[dict], harness_repo: Path | None) -> list[str]:
    dev = json.loads(DATASETS["v2-dev"].read_text(encoding="utf-8"))
    holdout = json.loads(DATASETS["v2-holdout"].read_text(encoding="utf-8"))
    dev_counts, holdout_counts = Counter(i["category"] for i in dev), Counter(i["category"] for i in holdout)
    lines = ["## 5. v2 scenario set (inventory only)", ""]
    v2_runs = [r for r in runs if r["dataset"].startswith("v2-")]
    if v2_runs:
        lines.append(f"Saved v2 runs found: {len(v2_runs)} (scored in sections 2 and 4).")
    else:
        lines.append("**No saved v2 runs: this set has not been run against a model, so there is no v2 score.**")
    lines += ["", "| Category | v2-dev | v2-holdout | Total |", "|---|---|---|---|"]
    for category in sorted(set(dev_counts) | set(holdout_counts)):
        d, h = dev_counts[category], holdout_counts[category]
        lines.append(f"| {category} | {d} | {h} | {d + h} |")
    lines.append(f"| **all** | **{len(dev)}** | **{len(holdout)}** | **{len(dev) + len(holdout)}** |")
    lines.append("")

    lines += ["| Check type | Cases using it (dev) | Cases using it (holdout) |", "|---|---|---|"]
    for key in CHECK_KEYS:
        lines.append(f"| `{key}` | {sum(bool(i['checks'].get(key)) for i in dev)} | {sum(bool(i['checks'].get(key)) for i in holdout)} |")
    for label, value in (("expect_escalation: true", True), ("expect_escalation: false", False), ("expect_escalation: null (either)", None)):
        lines.append(
            f"| `{label}` | {sum(i['checks'].get('expect_escalation') is value for i in dev)} "
            f"| {sum(i['checks'].get('expect_escalation') is value for i in holdout)} |"
        )
    lines.append("")

    actual, recorded = file_sha256(DATASETS["v2-holdout"]), recorded_sha256()
    status = "matches the recorded hash" if actual == recorded else f"**DOES NOT MATCH** the recorded hash `{recorded}`"
    lines.append(f"Holdout freeze: sha256 `{actual}` {status} (`{V2_HOLDOUT_HASH_FILE.relative_to(ROOT).as_posix()}`).")
    tag = _tag_exists(harness_repo, V4_TAG)
    tag_text = {None: "no harness repo found to check", True: "present", False: "not created yet (`make v2-harness`)"}[tag]
    lines.append(f"Harness tag `{V4_TAG}` (the policy the answerable v2 cases need): {tag_text}.")
    lines.append("The cases, their checks and the policy text were written by one author; see README, \"v2 scenario set\".")
    lines.append("")
    return lines


def build_report(results_dir: Path, repeats_dir: Path, harness_repo: Path | None) -> str:
    saved = eval_runs(results_dir)
    lines = [
        "# HarnessOps evaluation report (offline)",
        "",
        "Generated by `make demo-report` from files in this repository. No model was called.",
        "",
    ]
    lines += scoreboard_section(saved)
    lines += rescore_section(saved)
    lines += leakage_section(harness_repo)
    lines += repeats_section(repeats_dir)
    lines += v2_inventory_section(saved + eval_runs(repeats_dir), harness_repo)
    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=ROOT / "benchmark" / "REPORT.md")
    parser.add_argument("--harness-repo", type=Path, default=ROOT / "harness")
    args = parser.parse_args()
    text = build_report(ROOT / "benchmark" / "results", ROOT / "benchmark" / "repeats", args.harness_repo)
    args.out.write_text(text, encoding="utf-8")
    print(text)
    print(f"Wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
