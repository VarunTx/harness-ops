PYTHON ?= $(shell command -v python3.11 2>/dev/null || command -v python3)

.PHONY: help setup backend-setup frontend-setup dev test lint benchmark eval-repeats eval-rescore eval-leakage demo-report v2-harness label-export label-score demo-reset backup clean

help:
	@echo "HarnessOps"
	@echo ""
	@echo "  make setup      Install backend + frontend dependencies"
	@echo "  make dev        Run API and Studio (auto-selects a free backend port)"
	@echo "  make test       Run backend tests and syntax checks"
	@echo "  make lint       Run frontend lint"
	@echo "  make benchmark  Run the 14-question benchmark against a running API"
	@echo "  make eval-repeats  Run each harness tag N times in isolation (needs API key; N=5)"
	@echo "                     v2: make eval-repeats TAGS='v3-answer-fix v4-billing-policy' DATASETS='v2-dev v2-holdout'"
	@echo "  make eval-rescore  Re-score saved answers with deterministic checks (no API)"
	@echo "  make eval-leakage  Check the holdouts (v1 and v2) did not leak into dev or the harness"
	@echo "  make demo-report   Offline report from saved results -> benchmark/REPORT.md (no API key)"
	@echo "  make v2-harness    Add tag v4-billing-policy to ./harness (new branch; checkout untouched)"
	@echo "  make label-export  Export a blind sample of answers to hand-check"
	@echo "  make label-score   Score judge and checks against your labels"
	@echo "  make demo-reset Restore the clean demo state"
	@echo "  make backup     Snapshot the harness, database, and results"
	@echo "  make clean      Remove build caches"

setup: backend-setup frontend-setup

backend-setup:
	cd backend && $(PYTHON) -m venv .venv && .venv/bin/pip install --upgrade pip -q
	cd backend && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt

frontend-setup:
	cd frontend && npm install

dev:
	./scripts/dev.sh

test:
	cd backend && .venv/bin/python -m py_compile app/*.py
	cd backend && .venv/bin/python -m pytest tests -q

lint:
	cd frontend && npm run lint

benchmark:
	curl -s -X POST http://localhost:$${BACKEND_PORT:-8000}/api/evals/run | python3 -m json.tool

N ?= 5
TAGS ?= v0-baseline v3-answer-fix
DATASETS ?= dev holdout

eval-repeats:
	cd backend && .venv/bin/python ../scripts/run_repeats.py -n $(N) --tags $(TAGS) --datasets $(DATASETS)

eval-rescore:
	backend/.venv/bin/python scripts/rescore_deterministic.py

eval-leakage:
	backend/.venv/bin/python scripts/check_leakage.py

demo-report:
	backend/.venv/bin/python scripts/demo_report.py

v2-harness:
	backend/.venv/bin/python scripts/make_v2_harness.py --harness-repo harness

label-export:
	backend/.venv/bin/python scripts/judge_agreement.py export --sample 40

label-score:
	backend/.venv/bin/python scripts/judge_agreement.py score

demo-reset:
	./scripts/demo-reset.sh

backup:
	./scripts/backup.sh

clean:
	rm -rf frontend/.next frontend/out
	find backend -type d -name __pycache__ -prune -exec rm -rf {} +
	rm -rf .pytest_cache
