# HeadlessSlicer developer commands. Run `make help` for the list.
#
# Requirements: uv (Python 3.12 is fetched by uv if missing), Node 24, pnpm.

BACKEND  := backend
FRONTEND := frontend

.DEFAULT_GOAL := help
.PHONY: help install install-backend install-frontend \
        lint lint-backend lint-frontend \
        format format-backend format-frontend \
        test test-backend test-slicer test-frontend check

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

test: test-backend test-slicer test-frontend ## Run both test suites

test-backend:
	cd $(BACKEND) && uv run --locked pytest

test-slicer: ## Slicer worker unit tests (fake orca-slicer; no Docker)
	cd $(BACKEND) && uv run --locked pytest ../slicer/tests

test-frontend:
	cd $(FRONTEND) && pnpm test

check: lint test ## Lint + test both packages (what CI runs)

# --- Docker Compose stack (docker-compose.yml; settings in .env, see .env.example) ---
COMPOSE ?= docker compose

.PHONY: certs up dev-up down logs images

HS_CERTS_DIR ?= certs

certs: ## Create the local CA and the HTTPS certificate (CERT_ARGS="--host print.lan --ip 192.168.1.20")
	scripts/gen-certs.sh $(CERT_ARGS)

up: ## Start the stack with HTTPS and wait until it is healthy (needs `make certs`)
	@test -f $(HS_CERTS_DIR)/server/server.crt && test -f $(HS_CERTS_DIR)/server/server.key || { \
		echo "No HTTPS certificate in $(HS_CERTS_DIR)/server. Run 'make certs' first (docs/setup/https.md)," >&2; \
		echo "or use 'make dev-up' for plain HTTP without certificates." >&2; exit 1; }
	$(COMPOSE) up -d --wait

dev-up: ## Start the stack on plain HTTP (localhost:8080), no certificates needed
	$(COMPOSE) -f docker-compose.yml -f docker-compose.dev.yml up -d --wait

down: ## Stop and remove the containers (volumes are kept)
	$(COMPOSE) down

logs: ## Follow the logs of all services
	$(COMPOSE) logs -f --tail=100

images: ## Build the api, web and slicer images and show their sizes
	$(COMPOSE) build
	@docker image ls --filter 'reference=headlessslicer/api' \
		--filter 'reference=headlessslicer/web' --filter 'reference=headlessslicer/slicer' \
		--format 'table {{.Repository}}:{{.Tag}}\t{{.Size}}\t{{.CreatedSince}}'
