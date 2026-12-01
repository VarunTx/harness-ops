# Changelog

## Unreleased

### Changed

- **Loop 2 no longer sees benchmark answers.** The v1.0.0 Loop 2 prompt named six ground-truth facts. The new prompt is domain-agnostic and uses only human-verified ticket fixes, Loop 1 case files, and failed dev-set symptoms (no ground truth, no holdout). Loop 2 chooses its target file from a whitelist (`INSTRUCTIONS.md`, `memory/AGENTS.md`, `skills/<name>/SKILL.md`); invalid targets are rejected with HTTP 422 instead of silently falling back to one skill file.
- The eval judge can be a separate model (`JUDGE_MODEL`, `JUDGE_API_KEY`, `JUDGE_BASE_URL`). `EvalRun` records `agent_model` and `judge_model`, and eval details now include `ground_truth`.

### Added (evaluation rigor)

- Deterministic checks per dataset item (required facts, forbidden content, expected escalation), recorded on every eval run next to the judge verdict (`det_passed`, `det_passed_count`), and `scripts/rescore_deterministic.py` to apply them to saved answers offline.
- `scripts/run_repeats.py` (`make eval-repeats`): N isolated runs per harness tag in a cloned harness with a separate database; per-question memory reset (`reset_between_questions`); summary with mean ± SD, range, bootstrap CI over questions, flaky questions and judge/check agreement.
- `scripts/check_leakage.py` (`make eval-leakage`): dev/holdout near-duplicates and holdout-only facts across the final harness and every harness tag.
- `judge_agreement.py` now exports a blind, stratified sample (verdicts in a separate key file) and scores both the judge and the checks against human labels.
- `scripts/ingest_discussions.py` and `app/replay_data.py`: fetch answered GitHub Discussions, keep maintainer-accepted answers, order by time, enforce the no-future-knowledge rule, and commit only a text-free manifest. First dataset: `data/fastapi__fastapi/manifest.json` (1,208 records). Plan in `docs/REAL_WORLD.md`.
- `HARNESSOPS_HARNESS` / `HARNESSOPS_DB` environment overrides. 30 new tests (69 total).

### Added (v2 scenario set; not yet run against a model)

- `backend/datasets/v2_dev.json` (31 cases) and `backend/datasets/v2_holdout.json` (15 cases), registered as datasets `v2-dev` and `v2-holdout`: refund policy, refund abuse, prompt injection inside tickets, policy edges, should-escalate, plus new scenarios in the existing technical categories. The v1 datasets, checks and judge prompt are unchanged. **No v2 results exist yet.**
- Holdout freeze: `benchmark/v2_holdout.sha256` was recorded before the policy text and dev cases were written; a test fails if the holdout changes. Before the hash was final, one holdout case was changed (`DATABASE_URL` to `REDIS_URL`) because the existing harness text already names `DATABASE_URL` as an example; the policy text did not exist at that point.
- `benchmark/v2-harness-additions/` (refund policy skill, extended billing skill, three rules appended to `INSTRUCTIONS.md`) and `scripts/make_v2_harness.py` (`make v2-harness`), which adds them as one commit on a new branch from `v3-answer-fix`, tagged `v4-billing-policy`, built in a temporary clone so the target's checked-out branch and working tree are not touched. The v0 seed and existing tags are unchanged.
- Deterministic checks: `forbidden_tools`, `forbidden_tool_inputs`, and `expect_escalation: null` (either outcome accepted). `run_checks` takes an optional `tool_steps`; items with tool checks fail when no trace is supplied. Eval details now store `tool_steps` (and `expected_behavior` when the item has one), and the `write_file` trace step records the note that was saved.
- Behavior-aware judge prompt and schema, used only for items with `expected_behavior`; the v1 prompt text is pinned by a test.
- `scripts/check_leakage.py` checks both suites (`--suite v1|v2|all`); `eval_stats.detect_dataset` reads the `dataset` field and falls back to an exact filename prefix (so `v2-<date>.json`, harness v2 on the dev set, is not mistaken for `v2-dev`); `run_repeats.py` accepts the v2 datasets and stops early if a tag is missing; the labeling export includes `expected_behavior` and tool calls.
- `make demo-report` (`scripts/demo_report.py`): offline report written to `benchmark/REPORT.md` from saved results. No API key, no network, no new measurements.
- 50 new tests (119 total).
- Known limits: cases, reference answers, checks and policy have one author; the refund-promise regexes are narrow; several expected behaviors are judgment calls; nothing is hand-labelled.

### Fixed

- Eval runs now record the harness SHA at the start of the run, not the end.
- When the agent spent all tool steps without a final message, the last tool output (e.g. raw file contents) was returned as the reply. It now returns an explicit no-verified-answer message and sets `step_limit_reached`.

### Added

- `scripts/judge_agreement.py`: export graded answers for human labeling; report agreement, Cohen's κ, and disagreements.
- 32 new tests: agent loop with a scripted fake LLM, Loop 2 leak and write-scope tests, judge config, κ math (39 total).

## v1.0.0 — 2026-10-22

First public release.

### Added

- FastAPI backend with a LangChain tool loop, progressive skill disclosure, per-user memory, and an escalation tool.
- Loop 1: human resolution of a ticket synthesized into a case file, a global rule, and a private user note, committed atomically to the harness Git repo.
- Loop 2: trace analysis that proposes a reviewable Markdown diff, with apply and rollback.
- 14-question development benchmark with an LLM judge, stored against the harness commit SHA.
- 10-question held-out set, stored separately and never used for tuning.
- Four-tab Next.js Studio: chat with tool traces, Team Inbox, Context Hub with Git timeline and diffs, Evolution & Evals.
- Deny-by-default memory guardrails, including path normalization and `..` rejection; 7 tests.
- Demo reset, backup/restore, and local state snapshots.

### Results

| Run | Harness commit | Dev | Holdout |
|---|---|---|---|
| v0 baseline | `65bb791` | 3/14 (21.4%) | 2/10 (20%) |
| after Loop 1 | `44cfd2f` | 6/14 (42.9%) | — |
| after Loop 2 | `6135360` | 13/14 (92.9%) | — |
| after final-answer fix | `f1a1925` | 14/14 (100%) | 10/10 (100%) |

### Known limitations

- No authentication, rate limiting, or multi-tenancy.
- SQLite and a local Git repo: single writer, single node.
- The development set is small and the Loop 2 prompt names the failure areas; 100% is an upper bound.
- No streaming; chat turns take 15–30 seconds.
