#!/usr/bin/env python3
"""Check that the held-out set is actually held out.

    python scripts/check_leakage.py            # both suites; exit code 1 if a leak is found
    python scripts/check_leakage.py --suite v2

Suites: v1 is backend/eval_dataset.json vs backend/holdout_dataset.json; v2 is
backend/datasets/v2_dev.json vs v2_holdout.json, and also checks the harness
content written for it (benchmark/v2-harness-additions).

Three checks per suite:
1. Near-duplicate questions between dev and holdout (word-trigram Jaccard).
   Paraphrases of the same documented behavior are expected by design; a
   near-copy is not.
2. Holdout-only facts -- backticked strings that appear in holdout ground truth
   but in no dev ground truth -- appearing in the frozen final harness
   (benchmark/final-harness) or in any tagged version of ./harness.
3. Holdout question text appearing verbatim in any of those harness files.

Shared facts (e.g. `origin/main`) are allowed in the harness: the holdout
tests the same behaviors in new scenarios, which the README states.

Limit for v2: its policy numbers (refund windows, prices, limits) are shared
between v2 dev, v2 holdout and the policy text by design, and are not written
as backticked facts. This script catches copied questions and copied
identifiers; it cannot show that the holdout scenarios are independent of the
policy wording, because one author wrote both.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEV = ROOT / "backend" / "eval_dataset.json"
HOLDOUT = ROOT / "backend" / "holdout_dataset.json"
FINAL_HARNESS = ROOT / "benchmark" / "final-harness"
V2_ADDITIONS = ROOT / "benchmark" / "v2-harness-additions"
SUITES = {
    "v1": {"dev": DEV, "holdout": HOLDOUT, "extra_dirs": []},
    "v2": {
        "dev": ROOT / "backend" / "datasets" / "v2_dev.json",
        "holdout": ROOT / "backend" / "datasets" / "v2_holdout.json",
        "extra_dirs": [V2_ADDITIONS],
    },
}
NEAR_DUP_THRESHOLD = 0.5


def _items(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def _trigrams(text: str) -> set[tuple[str, ...]]:
    words = re.findall(r"[a-z0-9_./-]+", text.lower())
    return {tuple(words[i : i + 3]) for i in range(len(words) - 2)}


def jaccard(a: str, b: str) -> float:
    ta, tb = _trigrams(a), _trigrams(b)
    return len(ta & tb) / len(ta | tb) if ta and tb else 0.0


def facts(items: list[dict]) -> set[str]:
    found: set[str] = set()
    for item in items:
        found.update(re.findall(r"`([^`]+)`", item["ground_truth"]))
    return found


def near_duplicates(dev: list[dict], holdout: list[dict], threshold: float = NEAR_DUP_THRESHOLD) -> list[tuple[float, int, int]]:
    pairs = [(jaccard(d["question"], h["question"]), d["id"], h["id"]) for d in dev for h in holdout]
    return sorted((p for p in pairs if p[0] >= threshold), reverse=True)


def _dir_text(directory: Path) -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(directory.rglob("*.md")))


def harness_texts(harness_repo: Path | None, extra_dirs: list[Path] | tuple = ()) -> dict[str, str]:
    """{source label: concatenated Markdown} for the final snapshot, any extra directories, and every harness tag."""
    texts = {"benchmark/final-harness": _dir_text(FINAL_HARNESS)}
    for directory in extra_dirs:
        texts[directory.relative_to(ROOT).as_posix()] = _dir_text(directory)
    if harness_repo and (harness_repo / ".git").exists():
        git = ["git", "-C", str(harness_repo)]
        for tag in subprocess.run(git + ["tag", "-l"], capture_output=True, text=True, check=True).stdout.split():
            files = subprocess.run(git + ["ls-tree", "-r", "--name-only", tag], capture_output=True, text=True, check=True).stdout.split()
            texts[f"harness@{tag}"] = "\n".join(
                subprocess.run(git + ["show", f"{tag}:{f}"], capture_output=True, text=True, check=True).stdout
                for f in files
                if f.endswith(".md")
            )
    return texts


def find_leaks(dev: list[dict], holdout: list[dict], texts: dict[str, str]) -> list[str]:
    leaks = []
    for score, dev_id, holdout_id in near_duplicates(dev, holdout):
        leaks.append(f"near-duplicate question: dev Q{dev_id} ~ holdout Q{holdout_id} (trigram Jaccard {score:.2f})")
    holdout_only = facts(holdout) - facts(dev)
    for source, text in texts.items():
        for fact in sorted(holdout_only):
            if fact in text:
                leaks.append(f"holdout-only fact `{fact}` appears in {source}")
        for item in holdout:
            if item["question"].strip().lower() in text.lower():
                leaks.append(f"holdout Q{item['id']} question text appears in {source}")
    return leaks


def check_suite(name: str, harness_repo: Path | None) -> tuple[list[str], list[str]]:
    """(report lines, leaks) for one suite."""
    suite = SUITES[name]
    dev, holdout = _items(suite["dev"]), _items(suite["holdout"])
    texts = harness_texts(harness_repo, suite["extra_dirs"])
    top = max((jaccard(d["question"], h["question"]), d["id"], h["id"]) for d in dev for h in holdout)
    leaks = find_leaks(dev, holdout, texts)
    lines = [
        f"[{name}] Questions: {len(dev)} dev, {len(holdout)} holdout",
        f"[{name}] Most similar dev/holdout pair: dev Q{top[1]} ~ holdout Q{top[2]}, trigram Jaccard {top[0]:.2f} (threshold {NEAR_DUP_THRESHOLD})",
        f"[{name}] Holdout-only facts checked: {sorted(facts(holdout) - facts(dev))}",
        f"[{name}] Harness sources checked: {', '.join(texts)}",
    ]
    lines.extend(f"[{name}] LEAK: {leak}" for leak in leaks)
    if not leaks:
        lines.append(f"[{name}] No leaks found.")
    return lines, leaks


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--harness-repo", type=Path, default=ROOT / "harness")
    parser.add_argument("--suite", choices=[*SUITES, "all"], default="all")
    args = parser.parse_args()

    found = False
    for name in SUITES if args.suite == "all" else [args.suite]:
        lines, leaks = check_suite(name, args.harness_repo)
        print("\n".join(lines))
        found = found or bool(leaks)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
