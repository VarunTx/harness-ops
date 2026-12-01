"""Real-world replay data: answered GitHub Discussions, in time order.

A record is one Q&A discussion whose accepted answer was written by a project
maintainer (OWNER / MEMBER / COLLABORATOR) who is not the person asking. The
accepted answer is the reference for grading, and also what Loop 1 is allowed
to learn from -- but only after the moment it was accepted.

The time rule is the core guarantee of the replay: when the agent answers a
question created at time t, its memory may contain only answers accepted
strictly before t. `learnable_before` enforces it and tests cover it.

Discussion text is user content from GitHub. It is cached locally (gitignored)
and treated as untrusted input; only IDs, URLs, timestamps and content hashes
are committed (see `manifest`).
"""

from __future__ import annotations

import hashlib
from collections import Counter
from datetime import datetime, timezone
from typing import Iterable

MAINTAINER_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}
MIN_QUESTION_CHARS = 20
MAX_QUESTION_CHARS = 6000
MIN_ANSWER_CHARS = 20


def parse_time(value: str | None) -> datetime | None:
    """Parse ISO timestamps; values without a timezone (e.g. '2025-01-01') are UTC."""
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def normalize(node: dict) -> dict:
    """Flatten a GraphQL discussion node into a replay record."""
    answer = node.get("answer") or {}
    return {
        "number": node["number"],
        "url": node["url"],
        "title": node.get("title") or "",
        "body": node.get("body") or "",
        "asker": (node.get("author") or {}).get("login"),
        "created_at": node["createdAt"],
        "answer_chosen_at": node.get("answerChosenAt"),
        "answer_body": answer.get("body") or "",
        "answer_author": (answer.get("author") or {}).get("login"),
        "answer_association": answer.get("authorAssociation"),
        "answer_url": answer.get("url"),
        "labels": [label["name"] for label in ((node.get("labels") or {}).get("nodes") or [])],
    }


def exclusion_reason(rec: dict) -> str | None:
    """Why a record is unusable for replay, or None if it is kept."""
    if not rec["answer_body"] or not rec["answer_chosen_at"]:
        return "no accepted answer"
    if rec["answer_association"] not in MAINTAINER_ASSOCIATIONS:
        return "answer not by a maintainer"
    if rec["answer_author"] and rec["answer_author"] == rec["asker"]:
        return "asker answered own question"
    question_len = len(rec["title"]) + len(rec["body"])
    if question_len < MIN_QUESTION_CHARS:
        return "question too short"
    if question_len > MAX_QUESTION_CHARS:
        return "question too long"
    if len(rec["answer_body"]) < MIN_ANSWER_CHARS:
        return "answer too short"
    if parse_time(rec["answer_chosen_at"]) < parse_time(rec["created_at"]):
        return "answer accepted before question was created"
    return None


def build_replay(records: Iterable[dict]) -> tuple[list[dict], Counter]:
    """Keep usable records, sorted by question creation time; count exclusions by reason."""
    kept, excluded = [], Counter()
    seen = set()
    for rec in records:
        if rec["number"] in seen:
            excluded["duplicate"] += 1
            continue
        seen.add(rec["number"])
        reason = exclusion_reason(rec)
        if reason:
            excluded[reason] += 1
        else:
            kept.append(rec)
    kept.sort(key=lambda r: (parse_time(r["created_at"]), r["number"]))
    return kept, excluded


def learnable_before(records: Iterable[dict], when: str | datetime) -> list[dict]:
    """Records whose accepted answer existed strictly before `when` (the only ones memory may contain)."""
    cutoff = parse_time(when) if isinstance(when, str) else when
    return [r for r in records if parse_time(r["answer_chosen_at"]) < cutoff]


def split_by_date(records: list[dict], cutoff: str) -> tuple[list[dict], list[dict]]:
    """(created before cutoff, created on/after cutoff). Use the model's training cutoff to get unseen questions."""
    when = parse_time(cutoff)
    before = [r for r in records if parse_time(r["created_at"]) < when]
    after = [r for r in records if parse_time(r["created_at"]) >= when]
    return before, after


def content_hash(rec: dict) -> str:
    text = "\x1f".join([rec["title"], rec["body"], rec["answer_body"]])
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def manifest_entry(rec: dict) -> dict:
    """What gets committed: enough to re-fetch and verify, no user-written text."""
    return {
        "number": rec["number"],
        "url": rec["url"],
        "created_at": rec["created_at"],
        "answer_chosen_at": rec["answer_chosen_at"],
        "answer_association": rec["answer_association"],
        "sha256_16": content_hash(rec),
    }


def monthly_counts(records: Iterable[dict]) -> dict[str, int]:
    counts = Counter(parse_time(r["created_at"]).strftime("%Y-%m") for r in records)
    return dict(sorted(counts.items()))
