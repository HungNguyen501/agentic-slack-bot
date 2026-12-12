ProjectName := Agentic Slack Bot
DOCKER_REPO := hungwnguyen
IMAGE := agentic-slack-bot
FLYWAY_IMAGE := flyway/flyway:11-alpine
FLYWAY_URL = $(shell [ -f ./.env ] && . ./.env; python3 -c "from urllib.parse import urlparse, unquote; u = urlparse('$${SUPABASE_DB_URL}'); print(f'jdbc:postgresql://{u.hostname}:{u.port or 5432}{u.path}?user={unquote(u.username)}&password={unquote(u.password)}')")

install:
	@uv sync --all-groups --active \
		&& pre-commit install

lint:
	@ruff check . && flake8 --show-source --statistics . && $(MAKE) --no-print-directory lint-imports

# The layer contracts in pyproject.toml ([tool.importlinter]); see .claude/rules/layered-architecture.md "Enforcement".
lint-imports:
	@PYTHONPATH=src lint-imports

test:
	@pytest --disable-warnings -vv --cov src --cov-report term-missing --cov-fail-under=0

# SUPABASE_DB_URL comes from the environment (CI) or, when unset, from ./.env, so SUPABASE_DB_URL=... make skills-sync targets another database.
skills-sync:
	@if [ -z "$$SUPABASE_DB_URL" ] && [ -f ./.env ]; then set -a; . ./.env; set +a; fi; \
		PYTHONPATH=src uv run python -m service.skills.sync

lint-sql:
	@sqlfluff lint src/infra/db/migrations/

build-image:
	docker buildx build -t $(IMAGE):latest .

compose-up:
	@docker compose up -d --build

compose-down:
	@docker compose down --remove-orphans

compose-down-clean:
	@docker compose down --volumes --remove-orphans

db-migrate:
	@docker run --rm -v $(PWD)/src/infra/db/migrations:/flyway/sql $(FLYWAY_IMAGE) -url="$(FLYWAY_URL)" -baselineOnMigrate=true -baselineVersion=0 migrate

db-migrate-info:
	@docker run --rm -v $(PWD)/src/infra/db/migrations:/flyway/sql $(FLYWAY_IMAGE) -url="$(FLYWAY_URL)" info

db-migrate-validate:
	@docker run --rm -v $(PWD)/src/infra/db/migrations:/flyway/sql $(FLYWAY_IMAGE) -url="$(FLYWAY_URL)" validate

db-migrate-baseline:
	@docker run --rm -v $(PWD)/src/infra/db/migrations:/flyway/sql $(FLYWAY_IMAGE) -url="$(FLYWAY_URL)" -baselineVersion=$(or $(VERSION),4) baseline

docker-login:
	@docker login -u hungwnguyen

docker-build-push:
	@if [ -z "$(TAG)" ]; then echo "TAG is required, e.g. make docker-build-push TAG=v2026.07.31.a1b2c3" >&2; exit 1; fi
	@docker buildx build --platform linux/amd64 -t $(DOCKER_REPO)/$(IMAGE):$(TAG) --push .

help:
	@echo "$(ProjectName)"
	@echo ""
	@echo "Local development:"
	@echo "  make install              Install dependencies + pre-commit hooks (make lint, make lint-sql)"
	@echo "  make lint                 Run ruff + flake8 + the layer contracts"
	@echo "  make lint-imports         Check only the layer contracts (import-linter)"
	@echo "  make lint-sql             Run sqlfluff against the migrations"
	@echo "  make test                 Run the pytest suite with coverage (threshold 0%)"
	@echo "  make build-image          Build local image, tagged latest"
	@echo "  make compose-up           docker compose up -d --build"
	@echo "  make compose-down         docker compose down --remove-orphans"
	@echo "  make compose-down-clean   docker compose down --volumes --remove-orphans"
	@echo ""
	@echo "Database migrations (Flyway, reads SUPABASE_DB_URL from .env):"
	@echo "  make db-migrate              Apply pending migrations in src/infra/db/migrations/"
	@echo "  make db-migrate-info         Show applied/pending migration status"
	@echo "  make db-migrate-validate     Validate applied migrations against local files"
	@echo "  make db-migrate-baseline     Mark schema as already at VERSION (default 4)"
	@echo "                                 without running its migration, for a DB whose"
	@echo "                                 tables predate Flyway adoption"
	@echo "                                 e.g. make db-migrate-baseline VERSION=4"
	@echo ""
	@echo "Agent skills:"
	@echo "  make skills-sync             Replace the Supabase agent_skills table with src/resources/skills/"
	@echo "                                 (SUPABASE_DB_URL from the env or .env; CI runs it on merge)"
	@echo ""
	@echo "Image publishing:"
	@echo "  make docker-login         docker login -u hungwnguyen"
	@echo "  make docker-build-push    Build (linux/amd64) and push \$$(TAG) to Docker Hub"
	@echo "                              e.g. make docker-build-push TAG=v2026.07.31.a1b2c3"
	@echo ""
	@echo "Remote deployment lives in the ansible-infra repo (make deploy ENV=<env> IMAGE_TAG=<tag>)."
