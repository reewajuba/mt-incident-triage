.PHONY: install lint test check catalog help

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
	$(PY) -m mypy src/investigator/catalog src/investigator/cli

test: ## Run the test suite
	$(PY) -m pytest tests/ -q

check: lint test ## The gate

catalog: ## Rebuild the operation catalog from workspace.yaml
	$(VENV)/investigator catalog build
