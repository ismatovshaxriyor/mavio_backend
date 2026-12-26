# Runbook

One server. `dc` below means `docker compose --env-file .env.prod -f docker-compose.prod.yml`,
run in the project directory.

**Nothing here has run on a server yet** (see "Not proven" at the end).

## Keys first

`FERNET_KEYS` encrypt the stored Telegram tokens and AI keys. **They are not in the database and
must never be only on the server.** Without them a restored database is missing those secrets
for good: every bot and AI provider would have to be entered again. Keep `FERNET_KEYS`,
`SECRET_KEY`, `POSTGRES_PASSWORD` and the backup passphrase in a password manager.

## Size

Measured on a developer's Mac (resident memory, not Linux; 6 products, a few hundred requests):

| Process | At rest | Under load | Limit in compose |
|---|---|---|---|
| web (2 workers) | 72 MB | 249 MB | 768 MB |
| worker-ai | 81 MB | 318 MB | 768 MB |
| worker-publish | 121 MB | 121 MB | 512 MB |
| worker-default | 81 MB | 159 MB | 512 MB |
| beat | 56 MB | 56 MB | 256 MB |

The AI runs of that load failed early, so a worker that is writing was not measured, and no
post was sent. PostgreSQL, Redis and the proxy were not measured. The application peaks at
about 0.9 GB in total; **2 vCPU, 4 GB RAM and 40 GB disk** should leave room for the rest.
Watch `docker stats` in the first week and correct the limits.

## First install

1. A Linux server with Docker and the compose plugin. Open ports 80 and 443 only.
2. DNS: `API_HOST` and `LINK_HOST` point at the server. The web app must be on the same
   registrable domain as the API (`app.example.com`, `api.example.com`): cookies are `Lax`.
3. `cp .env.prod.example .env.prod`, fill it in, `chmod 600 .env.prod`.
4. `mkdir -p /var/backups/mavio && chmod 755 /var/backups/mavio`.
5. `dc build`, then `dc up -d`. `migrate` runs first; the rest waits for it.
6. `dc run --rm web python manage.py createsuperuser`. To open `/admin`, put your address in
   `ADMIN_ALLOWED_IPS` and `dc up -d proxy`.
7. In the admin add the AI credential and enable its models.
8. `dc exec web python manage.py monitor` after a few minutes.

## Update

1. Back up (below).
2. `git pull`, set a new `MAVIO_VERSION` in `.env.prod`, `dc build`.
3. `dc run --rm migrate`, then `dc up -d`.

A publish worker is given 4 minutes to finish a send, an AI worker 16. Read the CHANGELOG for
migrations: the old code runs for a moment on the new schema.

## Rollback

Set `MAVIO_VERSION` back to the previous value and `dc up -d --no-build`. Migrations are not
undone. If the older code cannot work with the newer schema, restore the backup taken before
the update; what was written since is lost.

## Backup and restore

**Not provided yet: there are no backup or restore scripts.** Do not put real data on the server
before there are, and a restore has been tried. Until then `manage.py monitor` reports
`backup: failed`. What they have to cover: an encrypted `pg_dump -Fc` of `mavio`, the
`private_files` volume, copies off the server, how many to keep, and a restore into an empty
database with counts compared. They write `last-success` or `last-failure` into
`BACKUP_HOST_DIR` for the monitor.

## Watching

`dc exec -T web python manage.py monitor` prints one JSON line per check and exits 1 if one
needs a person. Run it from cron every 5 minutes and let cron mail the output of a failure:

    */5 * * * * cd /srv/mavio && out=$(docker compose --env-file .env.prod -f docker-compose.prod.yml exec -T web python manage.py monitor) || echo "$out"

It checks the database, a heartbeat through beat and each queue, queue lengths, stuck runs,
uncertain and stuck publications, and the last backup. Set `ERROR_WEBHOOK_URL` to also get
errors (message and kind of exception only). The worker and beat containers have **no health
check**; the heartbeats of the monitor are what shows that they work. Docker restarts a process
that exits, not one that hangs: `dc restart <service>`.

An outside check of `https://API_HOST/healthz` is needed too: a dead server reports nothing.

## Key rotation

1. New key in front: `FERNET_KEYS=new,old`. `dc up -d`.
2. `dc exec web python manage.py rotate_secrets`.
3. Remove the old key, `dc up -d`. Keep the old key as long as backups made with it are kept.

`SECRET_KEY`: changing it signs everybody out. `POSTGRES_PASSWORD`: change it in the database
(`ALTER USER mavio PASSWORD ...`) and in `.env.prod` together.

## Turning sending on

Nothing is sent to Telegram until then. Set `TELEGRAM_SENDING=true`, `dc up -d`, then send one
test post from the product's Telegram page. Posts that came due while sending was off do not go
out by themselves: look at them first.

## A publication is "uncertain"

Telegram may or may not have the post. **It is never sent again by itself.** Look in the
channel. If the post is there: "mark published". If it is certainly not: "confirm not sent", and
only then send it again. Both are on the post's page (needs the right to approve).

## Restarting and logs

`dc ps`, `dc logs -f --tail=100 web`. Logs rotate at 5 files of 10 MB a service. Nothing
records the addresses of readers of short links.

## Not proven

Never run: the compose file and its images (not even `config`), the Caddyfile, certificates,
the admin address list, static files of the admin, health checks, memory limits, the stop times,
a real update or rollback, real mail, real Telegram sending, restart after a reboot.
