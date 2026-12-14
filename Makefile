# HeadlessSlicer developer commands. Run `make help` for the list.
#
# Requirements: uv (Python 3.12 is fetched by uv if missing), Node 24, pnpm.

BACKEND  := backend
FRONTEND := frontend

.DEFAULT_GOAL := help
.PHONY: help install install-backend install-frontend \
        lint lint-backend lint-frontend \
        format format-backend format-frontend \
        test test-backend test-frontend check

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  %-18s %s\n", $$1, $$2}'

install: install-backend install-frontend ## Install all dependencies from the lockfiles

install-backend:
	cd $(BACKEND) && uv sync --locked

install-frontend:
	cd $(FRONTEND) && pnpm install --frozen-lockfile

lint: lint-backend lint-frontend ## Lint, format-check and type-check both packages

lint-backend:
	cd $(BACKEND) && uv run --locked ruff check .
	cd $(BACKEND) && uv run --locked ruff format --check .

lint-frontend:
	cd $(FRONTEND) && pnpm lint
	cd $(FRONTEND) && pnpm check

format: format-backend format-frontend ## Auto-format and auto-fix both packages

format-backend:
	cd $(BACKEND) && uv run --locked ruff format .
	cd $(BACKEND) && uv run --locked ruff check --fix .

format-frontend:
	cd $(FRONTEND) && pnpm format

test: test-backend test-frontend ## Run both test suites

test-backend:
	cd $(BACKEND) && uv run --locked pytest

test-frontend:
	cd $(FRONTEND) && pnpm test

check: lint test ## Lint + test both packages (what CI runs)
