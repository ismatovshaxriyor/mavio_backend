# Mavio backend

Plan (Uzbek): `docs/PLAN.md`. UI screen texts by number: `docs/design/screens.txt`.

## Commands

    docker compose up -d postgres redis      # host ports 5433 and 6380 only
    uv run pytest
    uv run ruff check . && uv run ruff format --check .
    uv run python manage.py makemigrations --check --dry-run
    uv run python manage.py spectacular --validate --fail-on-warn --file docs/api/openapi.yaml
    scripts/publish_api_docs.sh [--push]

Ports 5432 and 6379 belong to other projects on this machine: never connect to them.

## Architecture

- `config/` settings, urls, celery; domain apps under `apps/`.
- Thin views: parse, call a service, serialize. Writes and state changes go in `services.py`,
  read queries in `selectors.py`.
- Errors are `apps.core.errors.APIError` with a stable code; messages in English.
- Models extend `TimeStampedUUIDModel`. Money is `Decimal`; datetimes are UTC and aware.
- Secrets at rest go through `apps.core.crypto`. Client addresses come from `apps.core.client_ip`.
- Celery queues: `ai`, `publish`, `default`.
- Tests run on real PostgreSQL. Never skip or loosen a test to make it pass.

## Product rules (enforced on the server, covered by tests)

1. Only the exact content version a human approved may be published. The AI agent has no tool
   that approves or publishes.
2. Products are fully isolated. An object the user may not see returns 404.
3. A publication with an uncertain outcome is never retried automatically.
4. A paused agent starts no run and no publication. Overdue posts never go out silently.
5. AI never changes a confirmed fact, active strategy or approved plan by itself.
6. At 100% of the budget only AI work stops.
7. Tokens, prompts and model reasoning never reach API responses, logs or the audit trail. No
   invented progress; an unmeasured metric is `unavailable`, not 0.

## API docs rule

A change to a request, response, error code, permission or event updates `docs/api/` in the same
task: the module's `.md`, `openapi.yaml` (generated, never hand-edited) and `CHANGELOG.md`.
Nothing internal goes in `docs/api/`. Only the publish script writes the `api-docs` branch.
