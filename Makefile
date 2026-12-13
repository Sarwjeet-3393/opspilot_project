# OpsPilot developer commands. Run `make help` for a list.
PY := .venv/bin/python
PORT ?= 8000

.PHONY: help setup run run-offline run-live test test-fast test-browser evals evals-record reset demo-video docker-up docker-down lint archive

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[1m%-14s\033[0m %s\n", $$1, $$2}'

setup: ## Create .venv, install dependencies and Chromium, create .env
	./scripts/setup.sh

run: ## Start the app (live Claude if ANTHROPIC_API_KEY is set, else offline) at http://127.0.0.1:$(PORT)
	$(PY) -m uvicorn backend.app.main:app --host 127.0.0.1 --port $(PORT)

run-offline: ## Start the app with the deterministic offline model
	OPSPILOT_LLM_MODE=scripted $(PY) -m uvicorn backend.app.main:app --host 127.0.0.1 --port $(PORT)

run-live: ## Start in live mode with offline fallback (works with or without a key or network)
	OPSPILOT_LLM_MODE=live OPSPILOT_FALLBACK=1 $(PY) -m uvicorn backend.app.main:app --host 127.0.0.1 --port $(PORT)

test: ## All tests: unit, API and Playwright browser tests
	$(PY) -m pytest

test-fast: ## Unit and API tests only (no browser)
	$(PY) -m pytest -m "not browser"

test-browser: ## Playwright browser tests only
	$(PY) -m pytest -m browser

evals: ## Run the 24-case eval suite; writes evals/reports/latest.{json,md}
	$(PY) -m evals.runner

evals-record: ## Run evals against Claude and record cassettes (needs ANTHROPIC_API_KEY)
	OPSPILOT_LLM_MODE=record $(PY) -m evals.runner --mode record

lint: ## Static checks (pyflakes)
	$(PY) -m pip install --quiet pyflakes && $(PY) -m pyflakes backend evals sandbox_app

reset: ## Delete local runtime state (event store, target repo copy, worktrees) for a fresh demo
	rm -rf .runtime
	@echo "Runtime reset. The next request rebuilds it."

demo-video: ## Record an automated walkthrough of all scenarios to docs/demo/
	$(PY) scripts/record_demo.py

docker-up: ## Build and run with Docker at http://127.0.0.1:8000
	docker compose up --build

docker-down: ## Stop the Docker container
	docker compose down

archive: ## Build the submission zip from the committed tree (../opspilot-submission.zip)
	git archive --format=zip --prefix=opspilot/ -o ../opspilot-submission.zip HEAD
	@echo "Wrote ../opspilot-submission.zip"
