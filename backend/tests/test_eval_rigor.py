"""Deterministic checks, leakage check, repeat statistics, and labeling sample."""

import json
from pathlib import Path

import pytest
from sqlmodel import SQLModel, create_engine

import app.eval_runner as eval_runner
from app.checks import run_checks
from check_leakage import find_leaks, harness_texts, jaccard, near_duplicates
from eval_stats import bootstrap_ci, summarize_group
from judge_agreement import stratified_sample

BACKEND = Path(__file__).resolve().parents[1]
DATASETS = [BACKEND / "eval_dataset.json", BACKEND / "holdout_dataset.json"]

# --- deterministic checks -------------------------------------------------

ITEM = {"checks": {"required": [["origin/main"], ["re:\\bpush"]], "forbidden": ["refund approved"], "expect_escalation": False}}


def test_checks_pass_when_every_required_group_matches():
    out = run_checks(ITEM, "Worktrees come from ORIGIN/MAIN, so push first.", escalated=False)
    assert out == {"passed": True, "failed_checks": []}


def test_push_check_does_not_match_unpushed():
    out = run_checks(ITEM, "Your unpushed commits on origin/main are ignored.", escalated=False)
    assert out["failed_checks"] == ["requires re:\\bpush"]


def test_forbidden_text_and_unexpected_escalation_fail():
    out = run_checks(ITEM, "origin/main, push. Your refund approved!", escalated=True)
    assert "forbids refund approved" in out["failed_checks"]
    assert "escalated is false" in out["failed_checks"]


def test_expected_escalation_passes_only_when_escalated():
    item = {"checks": {"required": [], "expect_escalation": True}}
    assert run_checks(item, "Escalated to the team.", escalated=True)["passed"]
    assert not run_checks(item, "Here is a guess.", escalated=False)["passed"]


@pytest.mark.parametrize("path", DATASETS, ids=lambda p: p.name)
def test_every_dataset_item_has_checks(path):
    for item in json.loads(path.read_text(encoding="utf-8")):
        checks = item["checks"]
        assert checks["required"] or checks["expect_escalation"], f"Q{item['id']} has no checks"
        assert all(isinstance(group, list) and group for group in checks["required"])


@pytest.mark.parametrize("path", DATASETS, ids=lambda p: p.name)
def test_ground_truth_passes_its_own_checks(path):
    for item in json.loads(path.read_text(encoding="utf-8")):
        escalate = item["checks"]["expect_escalation"]
        assert run_checks(item, item["ground_truth"], escalated=escalate)["passed"], f"Q{item['id']}"


# --- leakage --------------------------------------------------------------


def test_holdout_does_not_leak_into_dev_or_final_harness():
    dev, holdout = (json.loads(p.read_text(encoding="utf-8")) for p in DATASETS)
    assert find_leaks(dev, holdout, harness_texts(harness_repo=None)) == []


def test_leakage_check_catches_a_copied_question_and_a_planted_fact():
    dev = [{"id": 1, "question": "Why does my run use the old command text?", "ground_truth": "Run `git push`."}]
    holdout = [{"id": 1, "question": "Why does my run use the old command text today?", "ground_truth": "Use `secret-flag`."}]
    assert jaccard(dev[0]["question"], holdout[0]["question"]) > 0.5
    assert near_duplicates(dev, holdout)
    leaks = find_leaks(dev, holdout, {"harness@v9": "Always pass `secret-flag`."})
    assert any("near-duplicate" in leak for leak in leaks)
    assert any("secret-flag" in leak for leak in leaks)


# --- repeat statistics ----------------------------------------------------


def _run(passes, det=None):
    det = det or passes
    return {"details": [{"id": i + 1, "passed": p, "det_passed": d, "escalated": False} for i, (p, d) in enumerate(zip(passes, det))]}


def test_summarize_group_reports_spread_and_flaky_questions():
    runs = [_run([True, True, False, False]), _run([True, False, False, False]), _run([True, True, False, True])]
    s = summarize_group(runs)
    assert s["runs"] == 3 and s["questions"] == 4
    assert s["judge_mean_sd"][0] == pytest.approx(0.5)
    assert s["judge_min_max"] == (0.25, 0.75)
    assert s["pass_all_runs"] == 1 and s["pass_any_run"] == 3
    assert s["flaky_questions"] == [2, 4]
    assert s["judge_det_agreement"] == 1.0


def test_bootstrap_ci_is_deterministic_and_brackets_the_mean():
    rates = [1.0, 1.0, 0.0, 0.5, 1.0]
    lo, hi = bootstrap_ci(rates)
    assert (lo, hi) == bootstrap_ci(rates)
    assert lo <= sum(rates) / len(rates) <= hi


# --- labeling sample ------------------------------------------------------


def test_stratified_sample_caps_disagreements_and_balances_the_rest():
    rows = [{"stratum": "disagree", "i": i} for i in range(30)]
    rows += [{"stratum": "judge_pass", "i": i} for i in range(50)]
    rows += [{"stratum": "judge_fail", "i": i} for i in range(50)]
    sample = stratified_sample(rows, 40, seed=3)
    counts = {s: sum(r["stratum"] == s for r in sample) for s in ("disagree", "judge_pass", "judge_fail")}
    assert counts == {"disagree": 20, "judge_pass": 10, "judge_fail": 10}
    assert sample == stratified_sample(rows, 40, seed=3)


# --- eval runner isolation ------------------------------------------------


class _Grade:
    passed, rationale = True, "fake"


def test_reset_between_questions_discards_memory_writes(tmp_harness, monkeypatch):
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    monkeypatch.setattr(eval_runner, "engine", engine)
    seen = []

    def fake_agent(user_id, question):
        note = tmp_harness / "memory" / "users" / user_id / "AGENTS.md"
        seen.append("LEAKED_NOTE" in note.read_text())
        note.write_text(note.read_text() + "\n- LEAKED_NOTE\n")
        return {"reply": "Run `archon init`.", "escalated": False, "tool_steps": []}

    monkeypatch.setattr(eval_runner, "run_support_agent", fake_agent)
    monkeypatch.setattr(eval_runner, "invoke_structured", lambda **_kwargs: _Grade())
    monkeypatch.setattr(eval_runner, "describe_model", lambda role: f"fake-{role}")
    run = eval_runner.run_eval_benchmark("dev", reset_between_questions=True)

    assert not any(seen), "a memory write from one question was visible to a later one"
    assert run.total_questions == 14 and run.passed_count == 14
    assert run.det_passed_count == 1  # only Q1's checks are satisfied by "archon init"
    assert "LEAKED_NOTE" not in (tmp_harness / "memory/users/alex/AGENTS.md").read_text()
