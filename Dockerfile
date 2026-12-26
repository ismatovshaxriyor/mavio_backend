# syntax=docker/dockerfile:1
FROM python:3.13-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

FROM python:3.13-slim AS app
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DJANGO_SETTINGS_MODULE=config.settings.prod
RUN groupadd --system --gid 10001 mavio \
    && useradd --system --uid 10001 --gid mavio --no-create-home mavio
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY manage.py ./
COPY config ./config
COPY apps ./apps
RUN DJANGO_SETTINGS_MODULE=config.settings.dev python manage.py collectstatic --noinput
RUN mkdir -p var/private && chown mavio:mavio var/private
USER mavio
EXPOSE 8000
# --no-proxy-headers: only TRUSTED_PROXIES decides whether X-Forwarded-For is believed.
CMD ["uvicorn", "config.asgi:application", "--host=0.0.0.0", "--port=8000", "--workers=2", \
     "--lifespan=off", "--no-proxy-headers", "--no-access-log"]

# The TLS reverse proxy of docker-compose.prod.yml, with the admin's static files.
FROM caddy:2-alpine AS proxy
COPY deploy/Caddyfile deploy/Caddyfile.shared deploy/api.caddy /etc/caddy/
COPY --from=app /app/staticfiles /srv/static

# What a plain `docker build` makes.
FROM app
