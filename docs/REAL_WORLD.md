# HarnessOps on real data: plan

Status: **in progress**. Ingestion is built; the replay runner, live shadow mode and results are not.

## Why

The original benchmark is synthetic: a fictional CLI, 24 hand-written questions, and a harness whose baseline was designed to be low. It shows the method, not that the method matters. This plan puts the same harness against a real project's real support questions, with the project's maintainers as the source of truth.

## The question it answers

> When a support agent learns from maintainers' accepted answers over time, kept as reviewable Markdown under Git, does it answer *future* questions better than the same model with only the docs, and how often is it confidently wrong?

The answer can be "no" or "only a little". That would still be a result, and the write-up reports it either way.

## Data: FastAPI GitHub Discussions (Q&A)

Chosen after surveying 20 projects (`fastapi/fastapi` had the most maintainer-accepted answers, short gradable answers, and MIT-licensed Markdown docs). Built with `scripts/ingest_discussions.py fastapi/fastapi --category Questions`, on 2026-11-30:

| | Count |
|---|---|
| Answered discussions in "Questions" | 3,969 |
| Kept: accepted answer by an org member/owner/collaborator, not the asker | **1,208** (2019-01 → 2026-11) |
| Excluded: accepted answer by a non-maintainer | 2,697 |
| Kept, created on/after 2025-01-01 / 2025-07-01 / 2026-01-01 | 182 / 124 / 72 |
| Current rate | ~6 per month |

Known limits of this data, stated up front:
- **One person writes most of the reference answers**: 154 of 200 maintainer answers since 2025 are by one maintainer. "Correct" means "agrees with that maintainer's accepted answer."
- **An accepted answer is a reference, not an exhaustive spec.** A different correct fix can be graded wrong; that is what the human-labeled sample measures.
- **The model may already know FastAPI** from pretraining. Evaluation uses questions created after the model's training cutoff, and a bare-model baseline shows how much the harness adds on top.
- **Small samples**: 124–182 evaluation questions means roughly ±7 percentage points at 95%.
- Discussion text is other people's writing. It stays local (`data/*/raw.jsonl`, `replay.jsonl` are gitignored); only `manifest.json` (IDs, URLs, timestamps, content hashes) is committed. Discussion text is untrusted input to the agent, so it doubles as real-world prompt-injection exposure.

## Design

### Phase 1: offline time-ordered replay (about 1–1.5 weeks)

Step through the evaluation window in creation order. For each question at time *t*:

1. The agent answers using the harness as it was at *t*.
2. The draft is graded against the maintainer's accepted answer.
3. Once that answer's acceptance time has passed in the replay, Loop 1 turns it into a case file and memory, and commits it.

**Time rule (tested in `tests/test_replay_data.py`)**: memory at *t* contains only answers accepted strictly before *t*. Docs are pinned to the FastAPI docs commit at the start of the evaluation window, so later docs cannot leak answers either.

Conditions, all on the same questions, with 3 repeats each:

| | Condition | What it isolates |
|---|---|---|
| A | Bare model, no tools | What the model already knows |
| B | Docs only (pinned docs, keyword search tool) | Plain docs-grounded support |
| C | Docs + memory learned from earlier accepted answers (Loop 1) | The HarnessOps claim |
| D | C + Loop 2 consolidation every N weeks | Whether consolidation helps or hurts |

Metrics: correct / partial / wrong / escalated per answer; **confidently-wrong rate** (the harmful one); escalation rate; accuracy over time (learning curve); cost and latency per question; judge-vs-human agreement on 40 blind hand-labels (`make label-export`).

### Phase 2: live shadow mode (about 1 week)

A scheduled job (GitHub Actions cron) that:
- drafts an answer for each new Questions discussion and stores it. **It never posts to GitHub**;
- when a maintainer accepts an answer, grades the stored draft and runs Loop 1;
- commits a results log and publishes a dashboard (rolling accuracy, wrong-answer rate, escalations, learning commits, cost);
- has a daily spend cap, idempotent processing, and fails loudly.

At about 6 questions a month this is a slow, always-on demonstration. The statistical weight comes from Phase 1.

### Phase 3: write-up (2–3 days)

"Version-controlling an agent's memory on a real project: what held up." Results for A–D, the learning curve, where it fails, what the judge got wrong, and costs.

## Where the synthetic benchmark fits

The Archon benchmark stays as the controlled lab: it tests the mechanics (escalation, Loop 1 and 2, guardrails, leak checks) where the right answer is known. The FastAPI replay is the evidence.

## Open decisions

- **Project**: FastAPI (recommended) or another from the survey. Ingestion takes `owner/repo` and a category, so switching is cheap.
- **Agent and judge models**: needed before evaluation, because the evaluation window depends on the agent model's training cutoff. Ideally the judge is from a different provider.
- **Whether to count `CONTRIBUTOR` answers** (about 94 more since 2025, less authoritative).

## Resume line this is aiming for (numbers to be filled from results)

> Replayed [N] real FastAPI support questions through a Git-versioned agent harness that learns from maintainers' accepted answers in time order; [C vs B result] over docs-only and [A result] over the bare model, confidently-wrong rate [x%], judge validated against [n] hand labels (κ = [k]). Runs in shadow mode on new questions daily without posting.
