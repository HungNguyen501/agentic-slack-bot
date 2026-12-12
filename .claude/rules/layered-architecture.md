# Layered Architecture

How code inside this repo is organised: which layer a piece of logic belongs to and which way imports may point. This is separate from the service boundaries in [architecture.md](architecture.md) (receiver / worker / scheduler are *tiers* — separate processes; layers are about the code inside them). Generic method and review checklist: the `layered-architecture` skill in `.claude/skills/` (hub-managed, do not edit). The layout is the skill's **layer-first** one; this file says how it is applied here, and **wins over the skill's defaults** where they differ (the `domain` layer, the entry points, no shared error kinds; each is explained below).

Applies to **all code**. A feature is a name that appears inside each layer (`api/characters.py`, `service/characters.py`, `domain/characters/`, `infra/db/characters.py`), never a top-level folder.

## Layers

```
src/
  api/                  agent-tool handlers (one module per feature), the tool dispatcher, the Slack modal view
  service/              use cases: orchestration, permission checks, the unit of work (one module or package per feature)
  domain/               pure: models, errors, ports (Protocols), rules, each feature's configs class (`domain/<feature>/`)
  infra/
    db/                 Supabase / Postgres: connection, row dataclasses, queries (one module per table or aggregate)
    clients/            external systems: Slack, GitHub, Databricks, OpenAI, and the adapters built on them
    cache/              Redis: the shared client, keys written by the app
    files/              reading files: Slack attachments (PDF, Excel, HTML, CSV) and the character seed files
  shared/               env-backed settings (`configs.py`), cron and crypto helpers; no rules
  resources/            data shipped in the image, not code: `skills/` (agent skill files) and `characters/` (seed files)
  receiver/ worker/ scheduler/    service entry points: transport glue + that service's composition root (`wiring.py`)
  databricks/metric_views/  migrations/    SQL (unchanged)
tests/                  mirrors src
```

| Layer | Owns | Must not |
|---|---|---|
| `api/` | Parse and validate the *shape* of tool arguments, call **one** service method, turn the result or a domain error into the reply text. The dispatcher (`api/dispatch.py`) routes a tool call and checks the admin / channel category gate | Run queries, call Slack / GitHub / Databricks / Redis, decide business rules, import `infra` |
| `service/` | Use cases: orchestration, permission decisions, the transaction or lock span, calls to `infra` (stores, clients) and to ports | Import `api`, web or Slack payload types, parse tool arguments, read env vars |
| `domain/` | Frozen dataclasses, errors, ports, pure rules (limits, status buckets, wording, validation, counting), the feature's `<Feature>Configs` | Import `openai`, `redis`, `psycopg`, `httpx`, `slack_sdk`, `infra`, `service`, `api`; do I/O; read env vars |
| `infra/` | All SQL, all HTTP / SDK calls, all Redis keys, file parsing; translating driver errors to domain errors and rows / payloads to domain types | Make business decisions, import `service` or `api`, call another feature's use case |
| `shared/` | Settings read from the environment, cron / crypto helpers | Hold a feature's rule, limit or wording; import any other layer |

Entry points (`receiver/app.py`, `worker/tasks.py`, `scheduler/app.py`, `worker/seed_characters.py`) sit at the rank of `api/`: verify, decode, enqueue or call a handler or service. `wiring.py` in each is that service's **composition root** (the skill's `main`): the only place that constructs an `infra` class and passes it to a service.

Layers are **closed**: `api → service → infra`, `api` never reaches `infra`. `domain` is the pure core every layer may import; it imports only `shared`. Where a service needs a store or client that a test fakes, it takes a **port** (declared in `domain/<feature>/ports.py`, implemented by an `infra` class). Where nothing fakes it, a service calls the `infra` module directly. Do not add a port for symmetry.

Why a `domain` layer: the skill's default is `api / service / infra`, and allows a pure `domain` layer when many rules need testing without a database. This bot is that case (reminder limits and wording, status buckets, extraction counting, character validation, form validation), and `domain` is also where the models and errors live that both `service` and `infra` need, so `infra` never imports `service`.

Plain CRUD with no rule of its own (`schedules`): an `api` handler may call a `domain` port directly, with the adapter injected by the wiring. Add a use case when orchestration, a rule or a permission check appears.

## Dependency rule

- `shared` imports nothing. `domain` imports `shared` and other features' `domain`. `infra` imports `domain` and `shared`. `service` imports `domain`, `infra`, `shared` and other services (acyclic). `api` imports `service`, `domain` and `shared`. Nothing imports upward. No cycles.
- Wire dependencies in a `wiring.py` through explicit constructor parameters, as `@functools.cache` factory functions (`bot_repository()`), never import-time instances, so importing a service builds nothing. No service locator, no "context" bag; a service with more than about seven dependencies does too many jobs, split it. `ToolServices` is the one bundle, and only because the dispatcher routes by tool name.
- Read config once and pass values down. A service or `domain` module does not read an environment variable; an env-backed value stays in `shared/configs.py` and reaches the code as a parameter or through an adapter.
- `infra/` is organised by technology (`db`, `clients`, `cache`, `files`), never by feature; a feature's adapter sits in the technology folder it uses (`infra/db/characters.py`, `infra/clients/slack_history.py`).
- The tool schemas (`AgentConfigs.TOOLS`) stay in `shared/configs.py`; they are the contract with the model and are read by `api/dispatch.py` and `service/agent/`.

## Crossing a boundary

- **Data.** `domain` types are plain frozen dataclasses (`frozen=True` unless something mutates them). `infra` has its own persistence / payload models (a table row, a Slack message dict, a GraphQL response) and maps them to domain types before returning; a service never receives a raw row, an API dict or a driver object. When a row maps one-to-one onto the domain type, the adapter builds the domain type straight from it. `api` does not hand a domain entity to Slack or the model; it formats it.
- **Errors.** Each feature's errors are in `domain/<feature>/errors.py` and carry the text that is safe to show. (The skill's shared error kinds are not used: this bot has no status codes, and the mapping to a reply is each handler's.) `infra` catches only the boundary errors that can occur (`psycopg.Error`, `httpx.HTTPError`, `SlackApiError`) and re-raises a domain error where a use case can act on it; anything unexpected propagates to RQ ([code-style.md](code-style.md) "Error Handling"). A driver exception type does not appear in `domain` or in an `api` `except`. Log an error once, where it is turned into a reply.
- **Transactions and locks.** The use case decides what is atomic and never holds a connection. One port method is one transaction (`add_reminder_if_absent`, `replace_snapshot`), or the port declares a context manager for a span (`dataset_lock` style) that the adapter implements with advisory locks. Adapters do not commit across several calls on their own.
- **Validation.** Shape in `api/` (and the receiver's pure view-submission validation, allowed there because Slack needs the answer synchronously); business rules in `domain/` and `service/`; permission (admin / channel / reviewer) in the service or, for the admin gate that applies to a whole tool category, in `api/dispatch.py`. A handler passes the caller's identity (`user_id`, `bot`, `channel`) on; it does not look up eligibility itself.

## Where does this go?

| You are adding… | It goes in |
|---|---|
| A new agent tool | `api/<feature>.py` handler → a use case in `service/<feature>`. Schema and `dispatch` branch follow architecture.md "Adding Tools to the Agent" |
| A rule: limits, status bucketing, cron checks, message wording, validation | `domain/<feature>/`, pure, no I/O |
| A Supabase table | Row dataclass + queries in `infra/db/<table>.py` (the adapter for a port in `domain/<feature>/ports.py` when a service fakes it). Migration and `CLAUDE.md` Data Models entry as in database.md |
| A call to Slack / GitHub / Databricks / OpenAI | A generic call in `infra/clients/<vendor>.py` only if it is task-agnostic; the feature's use of it is an adapter in `infra/clients/` behind a port, or a service calling the client |
| A new scheduled job or RQ task | Use case in `service/<feature>`; thin task in `worker/tasks.py` (job path string stays stable) that calls the wired handler or service |
| A new env var | `shared/configs.py`; passed down as a parameter, never read in `service/` or `domain/` |
| A new constant: limit, timeout, retry cap, regex, format marker, message wording, set of tool names | An attribute of the owning module's configs class (`<Feature>Configs` in `domain/<feature>/configs.py`) |
| A new feature | A name in each layer it needs. Create a layer's module only when it holds real code |

## Configs

Every big module (a feature, a client, a service) has **its own configs class**. `shared/configs.py` is for what several modules share; it never holds one feature's limits or wording.

- **`shared/configs.py`** — settings read from the environment (hosts, tokens, model names, switches) and tunables more than one module uses. It imports no layer.
- **A feature's class** — `<Feature>Configs` in `domain/<feature>/configs.py` (`ChannelAnalysisConfigs`, `DatasetSyncConfigs`, `CharactersConfigs`, `AccessControlConfigs`, `PrRemindersConfigs`). It holds what is the feature's own and not env-backed: size limits, timeouts, retry caps, formats it writes or parses, regexes, wording, sets of tool names. Several small classes by concern are fine when one would grow past a screen (`ToolPolicy`, `ReadGuardMessages`).
- **A client's or entry point's class** — at the top of its own module (`SlackConfigs` in `infra/clients/slack.py`); nothing outside imports a client's internals, only the class's attributes where a test needs them.
- **Shape** — `UPPER_CASE` attributes on a class that is never instantiated, no methods, a short comment where the reason is not obvious. A feature module has no other module-level constants: its logger and private helper functions are the exceptions.
- **Tests** change a value with `monkeypatch.setattr(ChannelAnalysisConfigs, "MAX_RETRY_AFTER_SECONDS", 5)`, never by editing module state.

## Testing per layer

Tests mirror `src/` (`src/service/characters.py` → `tests/service/test_characters.py`; a feature with several modules has a folder: `tests/domain/channel_analysis/`). See [code-style.md](code-style.md) "Testing".

- `domain/`: plain unit tests, no patching.
- `service/`: plain unit tests with hand-written in-memory fakes of the ports (in the folder's `conftest.py`, exposed as fixtures; helpers shared across features go in `tests/support/`). No `patch` or `autospec` of a vendor client: if a service test needs a mock of a client, either the service should take a port or the test belongs to `infra`. A service that calls an `infra` module directly (no port) is tested by patching that module where the service looks it up, `autospec=True`.
- `infra/`: patch the client / `connect` where the adapter looks it up, `autospec=True`, assert SQL fragments, params and the domain type returned (the database.md rules).
- `api/`: stub the service; assert argument parsing and reply formatting.

## Enforcement

`make lint-imports` runs import-linter with the contracts in `pyproject.toml` (`[tool.importlinter]`), and CI runs it with `make lint`. They encode the dependency rule above. Violations that existed when the contracts were written are listed under `ignore_imports` with a reason each; they block nothing new, and each line goes when the code behind it is fixed. Apply the skill's "Reviewing for violations" checklist to any diff on top of that.

## Existing code

The tree was migrated from the earlier feature-first layout (`src/<feature>/{presentation,core,infra}`) and the task-first `agent/` and `connectors/` packages, with no behaviour change. Keep stable through any further move: RQ job paths (`worker.tasks.<fn>`), Redis key patterns, the `access_form_options` / button `value` contract, migrations, and the child-process entry `python -m infra.files.file_text`.

Known deviations, each frozen in `pyproject.toml` and a candidate for its own change:

- `receiver/app.py` calls `infra/clients/slack.py` (the receiver's documented `views.open` exception) and `worker/tasks.py` calls `infra/clients/slack.py` (the Slack UX of a reply) and `infra/cache/chat_history.py` directly; they should go through a service. These three imports are the `ignore_imports` of the entry-point contract.
- Services that call an `infra` module directly instead of through a port: `service/pr_reminders.py` (it holds a module-level `SupabaseScheduleRepository`), `service/access_control/*`, `service/agent/*`, `service/skills/*`, `service/service_principal_secrets.py`, `service/access_control/request_form.py` (Slack and Redis). The skill allows it; add a port when a test needs a fake, and move the module-level repository to the wiring then.
- `shared/configs.py` still holds the agent tool schemas (`AgentConfigs.TOOLS`) and a PR reminder's `ReminderConfig` / `ReminderMessages`; they belong with the agent and `domain/pr_reminders/` and move there in their own change.
- Logger names are the old dotted module names in places (`bots.tools`, `agent`); they are operational identifiers, not imports.
