.PHONY: install lint test check eval eval-gaps eval-cases eval-retrieval catalog chat help

-include .env
export

VENV := .venv/bin
PY := $(VENV)/python

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

install: ## Create .venv and install with dev tools (uv)
	uv sync --extra dev --extra openai --extra ollama

lint: ## Run ruff and mypy
	$(PY) -m ruff check src/ tests/ evals/
	$(PY) -m mypy src/triage/catalog src/triage/cli src/triage/diagnosis src/triage/evidence src/triage/logs src/triage/mcp/server.py src/triage/cases evals/

test: ## Run the test suite
	$(PY) -m pytest tests/ -q

check: lint test ## The gate

eval: ## Question -> LogQuery eval: real LLM calls (needs the LLM in .env)
	TRIAGE_EVAL=1 $(PY) -m pytest evals/test_logquery.py -v -s

eval-gaps: ## Phase 2 Gap eval: live read-only searches (needs a fresh Dashboards cookie)
	TRIAGE_EVAL_LIVE=1 $(PY) -m pytest evals/test_gaps.py -q -s

eval-cases: ## Phase 3 eval: the 10 cases through the graph (records missing bundles live; needs the LLM)
	TRIAGE_EVAL_CASES=1 $(PY) -m pytest evals/test_cases.py -q -s

eval-retrieval: ## Tier-3 eval: does a Case find the right past Reports? (offline: Case bundles only)
	TRIAGE_EVAL_RETRIEVAL=1 $(PY) -m pytest evals/test_retrieval.py -q -s

catalog: ## Rebuild the operation catalog from workspace.yaml
	$(VENV)/triage catalog build

chat: ## Ask for logs in plain words (needs an LLM key and a fresh Dashboards cookie)
	$(VENV)/triage chat
