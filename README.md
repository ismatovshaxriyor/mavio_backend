# Mavio backend

Django 6.1, DRF, Celery, PostgreSQL, Redis, Python 3.13, managed with `uv`.

## Run

    docker compose up -d --build

API on http://127.0.0.1:8000 (`/healthz`, `/readyz`), Swagger UI on `/api/docs/` (DEBUG only).
PostgreSQL is on host port 5433 and Redis on 6380. No `.env` is needed; see `.env.example`
for overrides. Create an admin user:

    docker compose run --rm web python manage.py createsuperuser

To run code on the host instead: `docker compose up -d postgres redis`, `uv sync`,
`uv run python manage.py migrate`, `uv run python manage.py runserver`. A Celery process on the
host also needs `DJANGO_SETTINGS_MODULE=config.settings.dev`.

The compose file is for development. The image's default command runs production settings, which
need `SECRET_KEY`, `FERNET_KEYS`, `ALLOWED_HOSTS`, `DATABASE_URL`, `FRONTEND_URL`, `EMAIL_URL` and
`DEFAULT_FROM_EMAIL`. In development emails are printed to the Celery worker's log.

Production is `docker-compose.prod.yml`; installing and running it is `docs/RUNBOOK.md`.

## Test

    docker compose up -d postgres redis
    uv run ruff check . && uv run ruff format --check .
    uv run python manage.py makemigrations --check --dry-run
    uv run python manage.py spectacular --validate --fail-on-warn --file docs/api/openapi.yaml
    uv run pytest

## API docs

The frontend team reads only the `api-docs` branch, built from `docs/api/`. Commit the docs, then:

    scripts/publish_api_docs.sh          # rebuild the local branch
    scripts/publish_api_docs.sh --push   # and push it to origin
