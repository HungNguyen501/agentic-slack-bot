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

# Runs, with coverage, the test files that depend on what differs from CHANGED_SINCE (RFC-014). Coverage of a partial run counts
# only what those tests reach. Everything runs when CHANGED_SINCE is empty, or when the diff holds a deleted or renamed file, a
# test setting, the lockfile or a BUILD file, which change detection does not tie to particular tests.
# The python_test filter is needed: the group `tests:tests` is a dependent too, and testing it would run every test.
CHANGED_SINCE ?= origin/master
test-incremental: pants-lock-check
	@base="$(CHANGED_SINCE)"; [ -z "$$base" ] || base=$$(git merge-base "$$base" HEAD); \
	changed=$$([ -z "$$base" ] || { git diff --no-renames --name-status "$$base"; git ls-files --others --exclude-standard | sed 's/^/A /'; }); \
	if [ -z "$$base" ] || echo "$$changed" | grep -qE '^D|[[:space:]/](pyproject\.toml|pants\.toml|BUILD)$$|[[:space:]]3rdparty/'; then \
		pants test --use-coverage ::; \
	else \
		pants --changed-since="$$base" --changed-dependents=transitive --filter-target-type=python_test test --use-coverage; \
	fi

# Pants takes third-party versions from uv.lock: run this after changing a dependency.
UV_EXPORT = uv export --all-groups --no-hashes --no-annotate --no-header --no-emit-project

pants-lock:
	@$(UV_EXPORT) --frozen -o 3rdparty/python/requirements.txt >/dev/null
	@pants generate-lockfiles

pants-lock-check:
	@$(UV_EXPORT) --locked | diff -u 3rdparty/python/requirements.txt - \
		|| { echo "3rdparty/python/requirements.txt is out of step with uv.lock: run make pants-lock" >&2; exit 1; }

# SUPABASE_DB_URL comes from the environment (CI) or, when unset, from ./.env, so SUPABASE_DB_URL=... make skills-sync targets another database.
skills-sync:
	@if [ -z "$$SUPABASE_DB_URL" ] && [ -f ./.env ]; then set -a; . ./.env; set +a; fi; \
		PYTHONPATH=src uv run python -m service.skills.sync

# MCP credentials (RFC-012). The secret is asked for on a hidden prompt (or piped on stdin), never passed as a make variable.
# The MCP_* variables reach the recipe through the environment, so they are not expanded into the shell text. The prefix keeps an
# unrelated exported variable (CLIENT_ID, YES, ...) from being taken as one.
MCP_SECRET = if [ -z "$$SUPABASE_DB_URL" ] && [ -f ./.env ]; then set -a; . ./.env; set +a; fi; PYTHONPATH=src uv run python -m worker.mcp_secrets

mcp-secret-push:
	@$(MCP_SECRET) push --name="$$MCP_NAME" --type="$${MCP_TYPE:-api_key}" --client-id="$$MCP_CLIENT_ID" --scopes="$$MCP_SCOPES"

mcp-secret-update:
	@$(MCP_SECRET) update --name="$$MCP_NAME"

mcp-secret-delete:
	@$(MCP_SECRET) delete --name="$$MCP_NAME" --yes="$$MCP_YES"

mcp-secret-list:
	@$(MCP_SECRET) list

mcp-grant:
	@$(MCP_SECRET) grant --name="$$MCP_NAME" --bot="$$MCP_BOT" --channels="$$MCP_CHANNELS" --write="$$MCP_WRITE"

mcp-revoke:
	@$(MCP_SECRET) revoke --name="$$MCP_NAME" --bot="$$MCP_BOT"

# Bots and the skills they may use. BOT_ID and BOT_SKILLS reach the recipe through the environment, as the MCP_* variables do.
BOT_ADMIN = if [ -z "$$SUPABASE_DB_URL" ] && [ -f ./.env ]; then set -a; . ./.env; set +a; fi; PYTHONPATH=src uv run python -m worker.bot_admin

bot-list:
	@$(BOT_ADMIN) bots

skill-list:
	@$(BOT_ADMIN) skills

bot-skill-add:
	@$(BOT_ADMIN) add-skills --bot="$$BOT_ID" --skills="$$BOT_SKILLS"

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
	@echo "  make test-incremental     Tests affected since origin/master, with coverage (CHANGED_SINCE=<ref>, empty = all)"
	@echo "  make pants-lock           Re-export uv.lock and regenerate the Pants lockfile"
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
	@echo "Bots and skills (SUPABASE_DB_URL from the env or .env):"
	@echo "  make bot-list                              List bots with their admins and skills"
	@echo "  make skill-list                            List the skills in the agent_skills table"
	@echo "  make bot-skill-add BOT_ID=<bot id> BOT_SKILLS=a,b  Let a bot use more skills"
	@echo ""
	@echo "MCP credentials (stored in Supabase Vault; SUPABASE_DB_URL from the env or .env):"
	@echo "  make mcp-secret-push   MCP_NAME=<name> [MCP_TYPE=client_credentials MCP_CLIENT_ID=<id> MCP_SCOPES=read,write]"
	@echo "  make mcp-secret-update MCP_NAME=<name>         Replace the secret (same Linear workspace)"
	@echo "  make mcp-secret-delete MCP_NAME=<name> [MCP_YES=1] Delete the connection and its secret"
	@echo "  make mcp-secret-list                       List connections and their grants (no secrets)"
	@echo "  make mcp-grant  MCP_NAME=<name> MCP_BOT=<bot id> [MCP_CHANNELS=C1,C2] [MCP_WRITE=1]  Read only unless MCP_WRITE=1"
	@echo "  make mcp-revoke MCP_NAME=<name> MCP_BOT=<bot id>"
	@echo ""
	@echo "Image publishing:"
	@echo "  make docker-login         docker login -u hungwnguyen"
	@echo "  make docker-build-push    Build (linux/amd64) and push \$$(TAG) to Docker Hub"
	@echo "                              e.g. make docker-build-push TAG=v2026.07.31.a1b2c3"
	@echo ""
	@echo "Remote deployment lives in the ansible-infra repo (make deploy ENV=<env> IMAGE_TAG=<tag>)."
