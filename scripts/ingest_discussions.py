#!/usr/bin/env python3
"""Fetch answered GitHub Discussions and build a time-ordered replay dataset.

    python scripts/ingest_discussions.py fastapi/fastapi --category Questions

Uses the `gh` CLI (your existing GitHub login) for read-only GraphQL calls.

Writes, under data/<owner>__<repo>/:
  raw.jsonl       every answered discussion in the category       (gitignored)
  replay.jsonl    kept records, oldest first                       (gitignored)
  manifest.json   IDs, URLs, timestamps, content hashes and stats  (committed)

Discussion text stays local: it is other people's writing, so only the
manifest is meant to be committed. Anyone can rebuild the data with this
script and check it against the manifest hashes.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.replay_data import (  # noqa: E402
    build_replay,
    manifest_entry,
    monthly_counts,
    normalize,
    split_by_date,
)

CATEGORIES_QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    discussionCategories(first: 50) { nodes { id name isAnswerable } }
  }
}"""

PAGE_QUERY = """
query($owner: String!, $name: String!, $category: ID!, $after: String) {
  repository(owner: $owner, name: $name) {
    discussions(categoryId: $category, answered: true, first: 100, after: $after,
                orderBy: {field: CREATED_AT, direction: ASC}) {
      totalCount
      pageInfo { hasNextPage endCursor }
      nodes {
        number url title body createdAt answerChosenAt
        author { login }
        labels(first: 10) { nodes { name } }
        answer { body url authorAssociation author { login } }
      }
    }
  }
}"""

# Candidate model training cutoffs, to show how many questions each would leave as unseen.
CUTOFF_CANDIDATES = ["2024-07-01", "2025-01-01", "2025-07-01", "2026-01-01"]


def graphql(query: str, **variables: str | None) -> dict:
    args = ["gh", "api", "graphql", "-f", f"query={query}"]
    for key, value in variables.items():
        if value is not None:
            args += ["-f", f"{key}={value}"]
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"gh api graphql failed: {result.stderr.strip()[:300]}")
    payload = json.loads(result.stdout)
    if payload.get("errors"):
        raise RuntimeError(f"GraphQL errors: {payload['errors']}")
    return payload["data"]


def category_id(owner: str, name: str, category: str) -> str:
    nodes = graphql(CATEGORIES_QUERY, owner=owner, name=name)["repository"]["discussionCategories"]["nodes"]
    for node in nodes:
        if node["name"].lower() == category.lower():
            if not node["isAnswerable"]:
                raise SystemExit(f"Category '{node['name']}' does not support accepted answers.")
            return node["id"]
    names = ", ".join(n["name"] for n in nodes if n["isAnswerable"])
    raise SystemExit(f"No category '{category}'. Answerable categories: {names or 'none'}")


def fetch_all(owner: str, name: str, cat_id: str) -> list[dict]:
    nodes, after = [], None
    while True:
        page = graphql(PAGE_QUERY, owner=owner, name=name, category=cat_id, after=after)["repository"]["discussions"]
        nodes.extend(page["nodes"])
        print(f"\rfetched {len(nodes)}/{page['totalCount']}", end="", file=sys.stderr)
        if not page["pageInfo"]["hasNextPage"]:
            print(file=sys.stderr)
            return nodes
        after = page["pageInfo"]["endCursor"]


def write_jsonl(path: Path, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("repo", help="owner/name, e.g. fastapi/fastapi")
    parser.add_argument("--category", default="Questions")
    parser.add_argument("--reuse-raw", action="store_true", help="rebuild from raw.jsonl without fetching")
    args = parser.parse_args()

    owner, name = args.repo.split("/")
    out_dir = ROOT / "data" / f"{owner}__{name}"
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_path = out_dir / "raw.jsonl"

    if args.reuse_raw:
        records = [json.loads(line) for line in raw_path.read_text(encoding="utf-8").splitlines()]
    else:
        nodes = fetch_all(owner, name, category_id(owner, name, args.category))
        records = [normalize(node) for node in nodes]
        write_jsonl(raw_path, records)

    kept, excluded = build_replay(records)
    write_jsonl(out_dir / "replay.jsonl", kept)

    stats = {
        "repo": args.repo,
        "category": args.category,
        "answered_discussions": len(records),
        "kept": len(kept),
        "excluded": dict(excluded.most_common()),
        "first_question": kept[0]["created_at"] if kept else None,
        "last_question": kept[-1]["created_at"] if kept else None,
        "kept_created_on_or_after": {c: len(split_by_date(kept, c)[1]) for c in CUTOFF_CANDIDATES},
        "kept_per_month": monthly_counts(kept),
    }
    manifest = {"stats": stats, "records": [manifest_entry(r) for r in kept]}
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")

    print(json.dumps({k: v for k, v in stats.items() if k != "kept_per_month"}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
