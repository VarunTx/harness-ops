#!/usr/bin/env python3
"""Add the v2 policy content to a harness repo as tag `v4-billing-policy`.

    backend/.venv/bin/python scripts/make_v2_harness.py --harness-repo harness

The Markdown in benchmark/v2-harness-additions/ (a refund policy skill, an
extended billing skill, three new rules in INSTRUCTIONS.md) becomes one commit
on a new branch `v4-billing-policy` that starts at tag `v3-answer-fix`, and the
commit is tagged `v4-billing-policy`.

The target repo's checked-out branch, HEAD, index and working tree are not
touched: the commit is built in a temporary clone and only the new branch and
tag are pushed back, so the only change in the target is two new refs (plus
the new objects). The script refuses to run if the branch or tag already
exists, and it compares HEAD, the checked-out ref and `git status` before and
after and fails if anything differs.

Files that already exist at the base tag may only be appended to. That keeps
the v3 text intact and makes the script fail, rather than silently overwrite,
if the base tag is not the harness this content was written for.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADDITIONS = ROOT / "benchmark" / "v2-harness-additions"
BASE_TAG = "v3-answer-fix"
NEW_REF = "v4-billing-policy"
COMMIT_MESSAGE = "v4: Add billing and refund policy, ticket-content and memory rules (v2 scenario set)"
AUTHOR = ["-c", "user.name=HarnessOps Engine", "-c", "user.email=engine@harnessops.local"]


class HarnessError(RuntimeError):
    pass


def _git(repo: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if check and done.returncode != 0:
        raise HarnessError(f"git {' '.join(args)} failed in {repo}: {done.stderr.strip()}")
    return done.stdout.rstrip("\n")


def _ref_exists(repo: Path, ref: str) -> bool:
    done = subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", ref], capture_output=True)
    return done.returncode == 0


def checkout_state(repo: Path) -> dict[str, str]:
    """What must stay the same in the target repo: HEAD, the checked-out ref, and the working tree status."""
    return {
        "head": _git(repo, "rev-parse", "HEAD"),
        "ref": _git(repo, "symbolic-ref", "--quiet", "HEAD", check=False) or "(detached)",
        "status": _git(repo, "status", "--porcelain"),
    }


def addition_files(additions: Path) -> list[Path]:
    return sorted(p for p in additions.rglob("*.md") if p.is_file())


def make_v2_harness(harness_repo: Path, additions: Path = ADDITIONS, base_tag: str = BASE_TAG, new_ref: str = NEW_REF) -> str:
    """Create branch + tag `new_ref` in `harness_repo`; returns the new commit SHA."""
    harness_repo = harness_repo.resolve()
    if not (harness_repo / ".git").exists():
        raise HarnessError(f"No Git repo at {harness_repo}")
    if not _ref_exists(harness_repo, f"refs/tags/{base_tag}"):
        raise HarnessError(f"Base tag {base_tag} not found in {harness_repo}")
    for ref in (f"refs/tags/{new_ref}", f"refs/heads/{new_ref}"):
        if _ref_exists(harness_repo, ref):
            raise HarnessError(f"{ref} already exists in {harness_repo}; nothing was changed")
    files = addition_files(additions)
    if not files:
        raise HarnessError(f"No Markdown files in {additions}")

    before = checkout_state(harness_repo)
    with tempfile.TemporaryDirectory(prefix="harnessops-v2-harness-") as work:
        clone = Path(work) / "harness"
        subprocess.run(["git", "clone", "--quiet", str(harness_repo), str(clone)], check=True, capture_output=True)
        _git(clone, "checkout", "--quiet", "-b", new_ref, f"refs/tags/{base_tag}")
        for source in files:
            target = clone / source.relative_to(additions)
            if target.exists() and not source.read_text(encoding="utf-8").startswith(target.read_text(encoding="utf-8")):
                raise HarnessError(
                    f"{source.relative_to(additions)} does not extend the version at {base_tag}; nothing was changed"
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        _git(clone, "add", "--all")
        _git(clone, *AUTHOR, "commit", "--quiet", "-m", COMMIT_MESSAGE)
        _git(clone, "tag", new_ref)
        sha = _git(clone, "rev-parse", "HEAD")
        _git(clone, "push", "--quiet", "origin", f"refs/heads/{new_ref}:refs/heads/{new_ref}", f"refs/tags/{new_ref}:refs/tags/{new_ref}")

    after = checkout_state(harness_repo)
    if after != before:
        raise HarnessError(f"Target checkout changed unexpectedly: before {before}, after {after}")
    return sha


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--harness-repo", type=Path, required=True, help="harness Git repo to add the branch and tag to")
    parser.add_argument("--additions", type=Path, default=ADDITIONS)
    parser.add_argument("--base-tag", default=BASE_TAG)
    args = parser.parse_args()
    try:
        sha = make_v2_harness(args.harness_repo, args.additions, args.base_tag)
    except HarnessError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(f"Created branch and tag {NEW_REF} at {sha[:7]} (parent: {args.base_tag}) in {args.harness_repo}.")
    print("The checked-out branch, HEAD and working tree were not changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
