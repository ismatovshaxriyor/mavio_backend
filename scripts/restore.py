#!/usr/bin/env python3
"""Restore a backup into an EMPTY database and an empty files directory. See docs/RUNBOOK.md.
There is no way to force it over what is there.

    scripts/restore.py /var/backups/mavio/mavio-....backup

    BACKUP_PASSPHRASE[_FILE] see backup_lib.py (required)
    QUERY_CMD                runs the SQL given as its last argument, rows as `a|b`
    RESTORE_CMD              reads a pg_dump -Fc from stdin into the database
    LIST_CMD                 as for backup.py
    TARGET_FILES_CMD         writes a tar of the target's files to stdout
    FILES_RESTORE_CMD        reads a tar from stdin into them
"""

import sys
import tarfile
import tempfile
from pathlib import Path

import backup_lib as lib

_OWN_SCHEMAS = "schemaname not in ('pg_catalog', 'information_schema')"
TABLES = f"select count(*) from pg_tables where {_OWN_SCHEMAS}"  # noqa: S608 - constants
# Every table with its exact number of rows, in one query.
COUNTS = (
    "select schemaname || '.' || tablename, (xpath('/row/c/text()', query_to_xml("  # noqa: S608 - constants
    "format('select count(*) as c from %I.%I', schemaname, tablename), false, true, '')))[1] "
    f"from pg_tables where {_OWN_SCHEMAS}"
)


def restore(path: Path) -> str:
    query = lib.command("QUERY_CMD", "exec -T postgres psql -U mavio -d mavio -tA -c")
    into_database = lib.command(
        "RESTORE_CMD",
        "exec -T postgres pg_restore -U mavio -d mavio --no-owner --exit-on-error "
        "--single-transaction",
    )
    list_cmd = lib.command("LIST_CMD", "exec -T postgres pg_restore -f -")
    once = "run --rm -T --no-deps web tar -C /app/var/private"
    read_files = lib.command("TARGET_FILES_CMD", f"{once} -cf - .")
    write_files = lib.command("FILES_RESTORE_CMD", f"{once} -xf -")
    secret = lib.passphrase()

    def ask(sql):
        return lib.run([*query, sql]).decode().split()

    def target_files(work):
        with open(work / "target.tar", "wb") as out:
            lib.run(read_files, stdout=out)
        return lib.file_hashes(work / "target.tar")

    with tempfile.TemporaryDirectory(prefix="mavio-restore-") as temporary:
        work = Path(temporary)
        # The archive first: nothing is touched, or even asked, for one that is not good.
        manifest = lib.unseal(path, secret, work)
        if lib.rows_in_dump(work / "db.dump", list_cmd, work) != manifest["tables"]:
            raise lib.Refused("The dump does not hold the rows that were recorded.")
        if (tables := ask(TABLES)) != ["0"]:
            raise lib.Refused(f"The database is not empty (tables: {' '.join(tables)}).")
        if found := target_files(work):
            raise lib.Refused(f"The files directory is not empty (files: {len(found)}).")

        with open(work / "db.dump", "rb") as source:
            lib.run(into_database, stdin=source)
        with open(work / "files.tar", "rb") as source:
            lib.run(write_files, stdin=source)

        counted = {row.split("|")[0]: int(row.split("|")[1]) for row in ask(COUNTS)}
        # A table without rows has no data in a dump of some versions: both say 0.
        expected = manifest["tables"]
        wrong = [
            f"{name}: {expected.get(name, 0)} recorded, {counted.get(name)} restored"
            for name in sorted(expected.keys() | counted.keys())
            if counted.get(name) != expected.get(name, 0)
        ]
        files = target_files(work)
        wrong += [
            f"file {name} is missing or different"
            for name, value in manifest["files"].items()
            if files.get(name) != value
        ]
        if wrong:
            raise lib.Refused("RESTORED, BUT IT DOES NOT MATCH:\n  " + "\n  ".join(wrong))
    return (
        f"Restored and compared: {len(expected)} tables, {sum(expected.values())} rows, "
        f"{len(manifest['files'])} files. The stored secrets need the same FERNET_KEYS."
    )


def main(args: list[str]) -> int:
    if len(args) != 1:
        print("usage: restore.py BACKUP_FILE", file=sys.stderr)
        return 2
    try:
        print(restore(Path(args[0])))
    except (lib.Refused, OSError, ValueError, tarfile.TarError) as error:
        print(f"RESTORE FAILED: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
