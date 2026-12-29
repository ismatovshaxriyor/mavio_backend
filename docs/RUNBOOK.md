# Runbook

One server. `dc` below means `docker compose --env-file .env.prod -f docker-compose.prod.yml`,
run in the project directory.

Tried whole on a developer's machine on 2026-12-26, **not on a server yet** (see "Proven and
not proven" at the end).

## Keys first

`FERNET_KEYS` encrypt the stored Telegram tokens and AI keys. **They are not in the database and
must never be only on the server.** Without them a restored database is missing those secrets
for good: every bot and AI provider would have to be entered again. Keep `FERNET_KEYS`,
`SECRET_KEY`, `POSTGRES_PASSWORD` and the backup passphrase in a password manager.

## Before the first real customer

Take `AUTO_VERIFY_EMAIL` out of `.env.prod` as soon as mail works, then `dc up -d`. While it is
true, new accounts need no verification: anyone can sign up with somebody else's address and see the
invitations sent to it. The monitor's line `email_verification` says `OFF` until then. Accounts
made in the meantime stay verified: look through them in the admin.

## Size

Memory of the containers of this compose file at rest (Docker on a developer's machine), and the
growth of the same process under a load of a few hundred requests (measured outside Docker):

| Service | At rest | Growth under load | Limit in compose |
|---|---|---|---|
| web (2 workers) | 471 MB | +177 MB | 768 MB |
| worker-ai | 389 MB | +237 MB | 768 MB |
| worker-publish | 388 MB | not measured | 640 MB |
| worker-default | 393 MB | +78 MB | 640 MB |
| beat | 231 MB | none | 384 MB |
| postgres | 53 MB | not measured | 768 MB |
| redis, proxy | 15 MB, 23 MB | not measured | 320 MB, 128 MB |

About 2 GB at rest and 2.5 GB under that load. The AI runs of the load failed early, so a worker
that is writing was not measured. **2 vCPU, 4 GB RAM and 40 GB disk** is the least to start with.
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
9. Set up the nightly backup and its off-server copy ("Backup and restore") before real data.

## On a server shared with another project

When another project's nginx already holds ports 80 and 443:

1. As above, but `dc` also takes the second file:
   `docker compose --env-file .env.prod -f docker-compose.prod.yml -f docker-compose.shared.yml`.
   In `.env.prod`: `OUTER_NETWORK` is the subnet of that nginx's container, `LINK_HOST` the same
   as `API_HOST`, and `TRACKING_BASE_URL=` empty until short links have a host of their own.
2. `dc up -d`. Mavio's own proxy listens on 172.17.0.1:8020 only, and keeps all its refusals.
3. Get the certificate through that nginx's own ACME directory, copy `deploy/nginx-shared.conf`
   into its configuration with the host filled in, `nginx -t`, and only then `nginx -s reload`.

To take Mavio off that nginx: remove the one file, `nginx -t`, reload.

## Update

Bring the new commit to `/srv/mavio` (by git only), then:

    cd /srv/mavio && scripts/update.sh

It backs up, builds, migrates, starts the new `web` beside the old one, removes the old one when
the new one is healthy, and replaces the proxy (a second or two) and then the workers. If anything
fails before the new `web` is healthy, the old version goes on answering and `MAVIO_VERSION` is
put back; migrations that ran stay. Run it so that a lost SSH connection does not stop it
(`nohup` or `tmux`).

A publish worker is given 4 minutes to finish a send, an AI worker 16; the site works meanwhile.
**The old code runs for a while on the new schema**: a migration may add, but what the old code
still uses is removed only in a later version.

Do not use a plain `dc up -d` for a new version: it takes everything down together, and the site
waits for the slowest worker.

## Rollback

Set `MAVIO_VERSION` back to the previous value and `dc up -d --no-build`. Migrations are not
undone. If the older code cannot work with the newer schema, restore the backup taken before
the update (into empty volumes, below); what was written since is lost.

## Backup and restore

`scripts/backup.py` and `scripts/restore.py` run on the server, not in a container. They need
Python 3.11 or newer and `openssl` 3. A backup is one file, `mavio-<UTC time>.backup`: the
database (`pg_dump -Fc`) and the uploaded files, encrypted and authenticated. **It does not hold
`.env.prod`**: without the same `FERNET_KEYS` a restored database cannot read its bot tokens and
AI keys.

### Set up

    mkdir -p /etc/mavio && openssl rand -base64 32 > /etc/mavio/backup-passphrase
    chmod 600 /etc/mavio/backup-passphrase

Copy the passphrase into the password manager: without it no backup can be opened. Then, from
root's cron, every night:

    15 2 * * * cd /srv/mavio && BACKUP_DIR=/var/backups/mavio BACKUP_PASSPHRASE_FILE=/etc/mavio/backup-passphrase python3 scripts/backup.py

`BACKUP_DIR` here is the server's directory, the same as `BACKUP_HOST_DIR` in `.env.prod`. Run
it once by hand and check `manage.py monitor` says `backup: ok`. A failure writes `last-failure`,
which the monitor reports until a later backup succeeds; so does no success within 26 hours.

It keeps the newest backup of each of the last 7 days and 4 weeks that have one (`KEEP_DAILY`,
`KEEP_WEEKLY`), and only ever deletes files with its own names in `BACKUP_DIR`. The newest one
that still checks out is never deleted. If a run is killed outright (`kill -9`, power cut), a
`.partial-*` directory can stay in `BACKUP_DIR` **with data that is not encrypted**: delete it.

The backup is taken while the application runs. The database dump is one consistent moment; the
files are read just after it.

### A copy off the server

A backup on the same disk is lost with the server. The nightly run can copy it to a Telegram chat:

1. In Telegram, make a bot with @BotFather, for this alone. Open it and press **Start**.
2. In `/admin`, "Backup to Telegram", enter the token and save. The chat is found by itself and a
   test message arrives there. If several chats wrote to the bot, it lists them: enter the id of
   the right one.

That is all: from then on `scripts/backup.py` hands each finished backup on. Without this row
nothing is sent. The file is encrypted, and neither the passphrase nor `FERNET_KEYS` is in it:
**without the passphrase the copies are worthless, so it must be in the password manager.**
Telegram keeps the copies until somebody deletes them, and whoever is in the chat can.

A backup above 19 MB arrives in parts, `NAME.01of03` and so on. To join them:

    cat mavio-20270110T020500Z.backup.*of* > mavio-20270110T020500Z.backup

`manage.py monitor` has a line `backup_copy`: it fails when a copy was refused or none was sent
for 26 hours. `TELEGRAM_SENDING` does not hold these copies back, it is for customers' posts.
`scripts/backup.py --no-copy` keeps one only here; an update does so.

From about 1.8 GB on, or for a copy that nobody in a chat can delete, let another machine
**pull** the files:

    30 3 * * * rsync -a --include='mavio-*.backup' --exclude='*' root@SERVER:/var/backups/mavio/ /srv/mavio-copies/

### Restore

Only into an empty database and an empty files directory. There is no flag to force it.

1. A server set up as in "First install" up to `dc build`, with the **same `FERNET_KEYS`**.
2. `dc up -d --wait postgres`. Do not start the rest and do not run `migrate`: it makes tables.
3. `BACKUP_PASSPHRASE_FILE=/etc/mavio/backup-passphrase python3 scripts/restore.py FILE`
4. It checks the archive first, then restores, then compares the number of rows of every table
   and a hash of every file with what was recorded at backup time. It ends with
   `Restored and compared` or says what differs.
5. `dc up -d`. Posts that came due meanwhile: look at them before sending is turned on.

On the server that lost its data, the old volumes are not empty. Keep them until the restore is
proven: rename the compose project or remove them by hand, knowing what that deletes.

If a restore stops after the database went in, the database is no longer empty: start again on
empty volumes.

### Monthly trial restore

Once a month restore the newest **off-server** copy on a machine that is not the server, with the
steps above, and write down the date, the file and the last line it printed. Then open the
application there with `TELEGRAM_SENDING=false` and look at one product. A backup that was never
restored is not known to work.

## Watching

`dc exec -T web python manage.py monitor` prints one JSON line per check and exits 1 if one
needs a person. Run it from cron every 5 minutes and let cron mail the output of a failure:

    */5 * * * * cd /srv/mavio && out=$(docker compose --env-file .env.prod -f docker-compose.prod.yml exec -T web python manage.py monitor) || echo "$out"

It checks the database, a heartbeat through beat and each queue, queue lengths, stuck runs,
uncertain and stuck publications, and the last backup. Set `ERROR_WEBHOOK_URL` to also get
errors (message and kind of exception only).

`dc ps` also shows a health state: a worker answers a ping through the broker, beat must have
written its schedule file in the last 10 minutes, the proxy's own admin address must answer
inside its container. Docker restarts a process that exits, **not one that is unhealthy**:
`dc restart <service>`. The monitor does not read these states; its heartbeats are what tells
you that a queue is not being worked.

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

## Proven and not proven

Proven on a developer's machine with this compose file: the images build; everything starts in
order from nothing; the admin, `/readyz` and the short links answer only where they should, a
listed address can open the admin; the database and Redis cannot be reached from outside, nor by
the proxy; a process killed inside its container comes back by itself; a backup of the running
system restores into an empty one with every row and file equal, and its secrets readable.

On the live server, 28 December 2026: an update takes about 2 seconds of answers; a version that
cannot start, and an update whose connection is cut, leave the old one answering; with every
Mavio container killed at once and PostgreSQL started last, the site answers as soon as the
database does, no row is missing, and the AI run that was cut off fails as `worker_lost` and can
be retried. Not tried there: a restart of the machine itself, and the Telegram copy with a real
bot.

Not proven, for only a server can show it: certificates from a public authority, the address a
reader really comes from (behind Docker's own proxying it may be the gateway: check before
trusting `ADMIN_ALLOWED_IPS`), memory with real AI work, a real update or rollback, real mail,
real Telegram sending, cron, the copy off the server, and a reboot.

`docker kill` counts as a person stopping a container: it is not started again. `dc up -d` does.
