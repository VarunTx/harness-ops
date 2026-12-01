"""Real-world replay data: filtering, ordering, and the no-future-knowledge time rule."""

import pytest

from app.replay_data import (
    build_replay,
    exclusion_reason,
    learnable_before,
    manifest_entry,
    normalize,
    split_by_date,
)


def rec(number=1, created="2025-03-01T10:00:00Z", chosen="2025-03-02T10:00:00Z", assoc="MEMBER",
        asker="alice", answerer="maintainer", body="How do I add a dependency to every route?",
        answer="Use `dependencies=[Depends(verify)]` on the APIRouter."):
    return {
        "number": number, "url": f"https://github.com/o/r/discussions/{number}", "title": "Global deps",
        "body": body, "asker": asker, "created_at": created, "answer_chosen_at": chosen,
        "answer_body": answer, "answer_author": answerer, "answer_association": assoc,
        "answer_url": None, "labels": [],
    }


def test_normalize_flattens_a_graphql_node():
    node = {
        "number": 7, "url": "u", "title": "t", "body": "b", "createdAt": "2025-01-01T00:00:00Z",
        "answerChosenAt": "2025-01-02T00:00:00Z", "author": {"login": "alice"},
        "labels": {"nodes": [{"name": "question"}]},
        "answer": {"body": "a", "url": "au", "authorAssociation": "MEMBER", "author": {"login": "bob"}},
    }
    out = normalize(node)
    assert (out["asker"], out["answer_author"], out["answer_association"], out["labels"]) == ("alice", "bob", "MEMBER", ["question"])


def test_normalize_handles_deleted_accounts():
    node = {"number": 1, "url": "u", "createdAt": "2025-01-01T00:00:00Z", "author": None,
            "answer": {"body": "a", "author": None, "authorAssociation": "MEMBER"}}
    assert normalize(node)["asker"] is None and normalize(node)["answer_author"] is None


@pytest.mark.parametrize(
    "overrides, reason",
    [
        ({}, None),
        ({"assoc": "OWNER"}, None),
        ({"assoc": "CONTRIBUTOR"}, "answer not by a maintainer"),
        ({"assoc": "NONE"}, "answer not by a maintainer"),
        ({"answerer": "alice"}, "asker answered own question"),
        ({"body": "?"}, "question too short"),  # 11-char title + 1-char body
        ({"answer": "Yes."}, "answer too short"),
        ({"body": "x" * 7000}, "question too long"),
        ({"chosen": None}, "no accepted answer"),
        ({"chosen": "2025-02-01T00:00:00Z"}, "answer accepted before question was created"),
    ],
)
def test_exclusion_reasons(overrides, reason):
    assert exclusion_reason(rec(**overrides)) == reason


def test_build_replay_sorts_by_creation_and_drops_duplicates_and_exclusions():
    records = [
        rec(number=3, created="2025-05-01T00:00:00Z", chosen="2025-05-02T00:00:00Z"),
        rec(number=1, created="2025-01-01T00:00:00Z", chosen="2025-01-02T00:00:00Z"),
        rec(number=1, created="2025-01-01T00:00:00Z", chosen="2025-01-02T00:00:00Z"),
        rec(number=2, assoc="NONE"),
    ]
    kept, excluded = build_replay(records)
    assert [r["number"] for r in kept] == [1, 3]
    assert excluded == {"duplicate": 1, "answer not by a maintainer": 1}


def test_memory_may_only_contain_answers_accepted_strictly_before_the_question():
    early = rec(number=1, created="2025-01-01T00:00:00Z", chosen="2025-01-05T00:00:00Z")
    same_moment = rec(number=2, created="2025-01-02T00:00:00Z", chosen="2025-01-10T12:00:00Z")
    late = rec(number=3, created="2025-01-03T00:00:00Z", chosen="2025-02-01T00:00:00Z")
    question_time = "2025-01-10T12:00:00Z"
    allowed = learnable_before([early, same_moment, late], question_time)
    assert [r["number"] for r in allowed] == [1]


def test_split_by_date_accepts_a_date_only_cutoff():
    before, after = split_by_date([rec(created="2024-12-31T23:59:59Z"), rec(number=2, created="2025-01-01T00:00:00Z")], "2025-01-01")
    assert [r["number"] for r in before] == [1] and [r["number"] for r in after] == [2]


def test_manifest_contains_no_discussion_text():
    entry = manifest_entry(rec())
    assert set(entry) == {"number", "url", "created_at", "answer_chosen_at", "answer_association", "sha256_16"}
    assert "Depends" not in str(entry) and "Global deps" not in str(entry)
    assert manifest_entry(rec()) == entry  # hash is stable
    assert manifest_entry(rec(answer="Different answer text here.")) != entry
