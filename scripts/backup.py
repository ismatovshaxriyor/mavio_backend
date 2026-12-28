#!/usr/bin/env python3
"""An encrypted backup of the database and the uploaded files. See docs/RUNBOOK.md.

NOT in the backup: .env.prod, and so FERNET_KEYS. Without them the stored Telegram tokens and
AI keys of a restored database cannot be read.

    BACKUP_DIR               where backups go (required)
    BACKUP_PASSPHRASE[_FILE] see backup_lib.py (required)
    KEEP_DAILY, KEEP_WEEKLY  how many days and weeks to keep one for (7 and 4)
    DUMP_CMD                 writes a `pg_dump -Fc` to stdout
    LIST_CMD                 reads it from stdin and writes its SQL (`pg_restore -f -`)
    FILES_CMD                writes a tar of the uploaded files to stdout
    SEND_CMD                 gets the name, the size and, on stdin, the finished backup

With `--no-copy` the backup is only kept here. Otherwise it is handed to the application, which
sends it to Telegram if that is set up in the admin. A copy that fails does not fail the backup:
`manage.py monitor` tells of it.
"""

import fcntl
import json
import os
import re
import signal
import sys
import tarfile
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import backup_lib as lib

# The only names this ever deletes.
OWN = re.compile(r"mavio-(\d{8}T\d{6}Z)\.backup")
STAMP = "%Y%m%dT%H%M%SZ"


def make(folder: Path, secret: str, now: datetime) -> Path:
    target = folder / f"mavio-{now.strftime(STAMP)}.backup"
    if target.exists():
        raise lib.Refused(f"{target.name} is there already.")
    dump_cmd = lib.command("DUMP_CMD", "exec -T postgres pg_dump -U mavio -Fc mavio")
    list_cmd = lib.command("LIST_CMD", "exec -T postgres pg_restore -f -")
    files_cmd = lib.command("FILES_CMD", "exec -T web tar -C /app/var/private -cf - .")
    # Removed with all in it on the way out: it holds what is not encrypted yet.
    with tempfile.TemporaryDirectory(prefix=".partial-", dir=folder) as temporary:
        work = Path(temporary)
        for name, args in (("db.dump", dump_cmd), ("files.tar", files_cmd)):
            with open(work / name, "wb") as out:
                lib.run(args, stdout=out)
            if not (work / name).stat().st_size:
                raise lib.Refused(f"{name} came out empty.")
        tables = lib.rows_in_dump(work / "db.dump", list_cmd, work)
        if not tables:
            raise lib.Refused("The dump holds no table.")
        manifest = {
            "made": now.isoformat(),
            "dump_sha256": lib.digest(work / "db.dump"),
            "tables": tables,
            "files": lib.file_hashes(work / "files.tar"),
        }
        (work / "manifest.json").write_text(json.dumps(manifest))
        sealed = work / "archive"
        lib.seal(work, secret, sealed)
        # Read back before it counts as a backup.
        check = work / "check"
        check.mkdir()
        lib.unseal(sealed, secret, check)
        os.chmod(sealed, 0o600)
        os.link(sealed, target)  # fails rather than replaces
    return target


def prune(folder: Path, secret: str, made: Path, daily: int, weekly: int) -> list[str]:
    """Keep the newest of each of the last `daily` days and `weekly` weeks that have one. The
    one just made and the newest that still checks out are never deleted."""
    found = sorted(
        (
            path
            for path in folder.iterdir()
            if OWN.fullmatch(path.name) and path.is_file() and not path.is_symlink()
        ),
        key=lambda path: path.name,
        reverse=True,
    )
    keep = {made.name}
    for path in found:
        try:
            lib.check_code(path, secret)
        except lib.Refused:
            continue
        keep.add(path.name)
        break
    days, weeks = [], []
    for path in found:
        when = datetime.strptime(OWN.fullmatch(path.name)[1], STAMP)
        for seen, period, limit in (
            (days, when.date(), daily),
            (weeks, when.isocalendar()[:2], weekly),
        ):
            if period not in seen and len(seen) < limit:
                seen.append(period)
                keep.add(path.name)
    removed = [path.name for path in found if path.name not in keep]
    for name in removed:
        (folder / name).unlink()
    return removed


def send(made: Path) -> None:
    args = lib.command("SEND_CMD", "exec -T web python manage.py send_backup")
    try:
        with open(made, "rb") as content:
            said = lib.run([*args, made.name, str(made.stat().st_size)], stdin=content)
    except (lib.Refused, OSError) as error:
        print(f"NO COPY WAS SENT: {error}", file=sys.stderr)
    else:
        print(said.decode(errors="replace").strip())


def status(folder: Path, name: str, text: str) -> None:
    """The files `manage.py monitor` reads."""
    path = folder / name
    path.write_text(text + "\n")
    os.chmod(path, 0o644)


def main() -> int:
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # so that the parts are removed
    where = os.environ.get("BACKUP_DIR")
    if not where:
        print("Set BACKUP_DIR.", file=sys.stderr)
        return 2
    folder = Path(where)
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o755)  # noqa: S103 - the monitor reads the two status files
    with open(folder / ".lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("A backup is running already.", file=sys.stderr)
            return 1
        ok = False
        try:
            secret = lib.passphrase()
            daily = int(os.environ.get("KEEP_DAILY") or 7)
            weekly = int(os.environ.get("KEEP_WEEKLY") or 4)
            if daily < 1 or weekly < 0:
                raise lib.Refused("KEEP_DAILY must be 1 or more, KEEP_WEEKLY 0 or more.")
            made = make(folder, secret, datetime.now(UTC))
            print(f"Made {made}")
            for name in prune(folder, secret, made, daily, weekly):
                print(f"Removed {name}")
            status(folder, "last-success", datetime.now(UTC).isoformat())
            (folder / "last-failure").unlink(missing_ok=True)
            ok = True
            if "--no-copy" not in sys.argv[1:]:
                send(made)
        except (lib.Refused, OSError, ValueError, tarfile.TarError) as error:
            print(f"BACKUP FAILED: {error}", file=sys.stderr)
        finally:
            if not ok:
                status(folder, "last-failure", datetime.now(UTC).isoformat())
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
