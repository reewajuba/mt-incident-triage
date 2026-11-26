.PHONY: install lint test check catalog chat help

-include .env
export

VENV := .venv/bin
PY := $(VENV)/python

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

install: ## Create .venv and install with dev tools (uv)
	uv sync --extra dev --extra openai --extra ollama

lint: ## Run ruff and mypy
	$(PY) -m ruff check src/ tests/
	$(PY) -m mypy src/triage/catalog src/triage/cli src/triage/logs src/triage/mcp/server.py

test: ## Run the test suite
	$(PY) -m pytest tests/ -q

check: lint test ## The gate

catalog: ## Rebuild the operation catalog from workspace.yaml
	$(VENV)/triage catalog build

chat: ## Ask for logs in plain words (needs an LLM key and a fresh Dashboards cookie)
	$(VENV)/triage chat
