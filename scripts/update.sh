#!/usr/bin/env bash
# Put the checked-out version on this server while the old one keeps answering.
#   cd /srv/mavio && scripts/update.sh
# See "Update" in docs/RUNBOOK.md. DC is the compose command with its files.
set -euo pipefail
cd "$(dirname "$0")/.."
DC=${DC:-mavio-dc}
export BACKUP_DIR=${BACKUP_DIR:-/var/backups/mavio}
export BACKUP_PASSPHRASE_FILE=${BACKUP_PASSPHRASE_FILE:-/etc/mavio/backup-passphrase}

say() { echo "$(date +%T) $*"; }
health() { docker inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null || echo gone; }
set_version() {
    sed -i.old "s/^MAVIO_VERSION=.*/MAVIO_VERSION=$1/" .env.prod
    rm -f .env.prod.old
}

exec 9>.git/mavio-update.lock
flock -n 9 || { echo "Another update is running."; exit 1; }
[ -z "$(git status --porcelain --untracked-files=no)" ] || { echo "The checkout has changes."; exit 1; }

old=$(sed -n 's/^MAVIO_VERSION=//p' .env.prod)
new=$(git rev-parse --short HEAD)
[ "$old" != "$new" ] || { echo "$new is here already."; exit 0; }
say "from $old to $new"

# Every web that was not there before is taken away, also one that was only half made.
before=$($DC ps -aq web </dev/null)
back_out() {
    trap - ERR INT TERM HUP
    say "FAILED: $old goes on answering"
    for web in $($DC ps -aq web </dev/null); do
        grep -qxF "$web" <<<"$before" || docker rm -f "$web" >/dev/null 2>&1 || true
    done
    set_version "$old"
    exit 1
}
trap back_out ERR INT TERM HUP

python3 scripts/backup.py --no-copy </dev/null
set_version "$new"
$DC build --quiet </dev/null
say "built"
# The old code runs on the new schema from here on: migrations have to allow it.
$DC run --rm -T migrate </dev/null
say "migrated"

# A second web beside the first. The proxy finds whichever answers.
$DC up -d --no-deps --no-recreate --scale web=2 web </dev/null
fresh=$($DC ps -q web </dev/null | grep -vxF "$before")
for _ in $(seq "${HEALTH_TRIES:-60}"); do
    [ "$(health "$fresh")" = healthy ] && break
    sleep "${HEALTH_WAIT:-2}"
done
[ "$(health "$fresh")" = healthy ] || { $DC logs --tail 30 web </dev/null; false; }
# From here the new version answers: a later failure is for a person, not to be undone.
trap - ERR INT TERM HUP
say "the new web is healthy"
# shellcheck disable=SC2086  # a list, if an earlier update was cut off
[ -z "$before" ] || docker stop $before >/dev/null
# shellcheck disable=SC2086
[ -z "$before" ] || docker rm $before >/dev/null
$DC up -d --no-deps proxy </dev/null
say "the site is on $new"

# Last, for they finish what they hold: up to 4 minutes for a send, 16 for a model.
$DC up -d --no-deps beat worker-default worker-publish worker-ai </dev/null
$DC up -d </dev/null
say "done"
$DC ps --format '{{.Service}} {{.Image}} {{.Status}}' </dev/null
