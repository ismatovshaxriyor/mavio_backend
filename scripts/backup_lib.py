"""What backup.py and restore.py share. Standard library, and the `openssl` command for the
encryption; run on the server, outside the containers.

An archive is `MAVIOBK1`, a salt, the encrypted tar of `db.dump`, `files.tar` and
`manifest.json`, and an authentication code over everything before it (encrypt, then MAC).
The passphrase is BACKUP_PASSPHRASE or the file named by BACKUP_PASSPHRASE_FILE; it is never
put on a command line.

The commands that reach the database and the files can be replaced by environment variables,
which is how this is tried outside the server.
"""

import hashlib
import hmac
import json
import os
import shlex
import shutil
import subprocess
import tarfile
from pathlib import Path

MAGIC = b"MAVIOBK1"
SALT_BYTES, CODE_BYTES = 16, 32
ITERATIONS = 600_000
PARTS = ("db.dump", "files.tar", "manifest.json")
COMPOSE = "docker compose --env-file .env.prod -f docker-compose.prod.yml"


class Refused(Exception):
    """Something this will not go on from; the message is for the operator."""


def command(name: str, default: str) -> list[str]:
    return shlex.split(os.environ.get(name) or f"{COMPOSE} {default}")


def run(args: list[str], *, stdin=None, stdout=subprocess.PIPE, env=None) -> bytes:
    # The operator's own commands, never a shell and never words from the application.
    done = subprocess.run(  # noqa: S603
        args, stdin=stdin, stdout=stdout, stderr=subprocess.PIPE, env=env
    )
    if done.returncode:
        said = done.stderr.decode(errors="replace").strip()[-600:]
        raise Refused(f"`{args[0]}` failed ({done.returncode}): {said}")
    return done.stdout or b""


def passphrase() -> str:
    found = os.environ.get("BACKUP_PASSPHRASE", "")
    if not found and (path := os.environ.get("BACKUP_PASSPHRASE_FILE")):
        found = Path(path).read_text().strip()
    if len(found) < 20:
        raise Refused("Set BACKUP_PASSPHRASE or BACKUP_PASSPHRASE_FILE: 20 characters or more.")
    return found


def _openssl(secret: str, source, target: Path, *, decrypt: bool) -> None:
    args = [os.environ.get("OPENSSL", "openssl"), "enc", "-aes-256-cbc", "-pbkdf2"]
    args += ["-iter", str(ITERATIONS), "-pass", "env:MAVIO_ARCHIVE_PASSPHRASE"]
    args += ["-d"] if decrypt else ["-salt"]
    env = {**os.environ, "MAVIO_ARCHIVE_PASSPHRASE": secret}
    with open(target, "wb") as out:
        run(args, stdin=source, stdout=out, env=env)


def _mac(secret: str, salt: bytes):
    # A key of its own, so that the code says nothing about the key that encrypts.
    key = hashlib.pbkdf2_hmac("sha256", secret.encode(), b"mavio-mac" + salt, ITERATIONS)
    return hmac.new(key, MAGIC + salt, hashlib.sha256)


def seal(work: Path, secret: str, target: Path) -> None:
    """Put the parts in `work` into one archive at `target`."""
    plain, hidden = work / "parts.tar", work / "parts.enc"
    with tarfile.open(plain, "w") as archive:
        for name in PARTS:
            archive.add(work / name, arcname=name)
    with open(plain, "rb") as source:
        _openssl(secret, source, hidden, decrypt=False)
    plain.unlink()
    salt = os.urandom(SALT_BYTES)
    mac = _mac(secret, salt)
    with open(hidden, "rb") as source, open(target, "xb") as out:
        out.write(MAGIC + salt)
        for block in iter(lambda: source.read(1 << 20), b""):
            mac.update(block)
            out.write(block)
        out.write(mac.digest())
    hidden.unlink()


def check_code(path: Path, secret: str, into: Path | None = None) -> None:
    """Refused unless the archive is whole and was made with this passphrase. With `into`, the
    encrypted part is written there."""
    body = path.stat().st_size - len(MAGIC) - SALT_BYTES - CODE_BYTES
    wrong = Refused(f"{path.name} is damaged or cut off, or the passphrase is not its own.")
    with open(path, "rb") as source:
        if body <= 0 or source.read(len(MAGIC)) != MAGIC:
            raise wrong
        mac = _mac(secret, source.read(SALT_BYTES))
        out = open(into, "wb") if into else None
        try:
            while body:
                block = source.read(min(body, 1 << 20))
                if not block:
                    raise wrong
                body -= len(block)
                mac.update(block)
                if out:
                    out.write(block)
        finally:
            if out:
                out.close()
        if not hmac.compare_digest(mac.digest(), source.read(CODE_BYTES)):
            raise wrong


def unseal(path: Path, secret: str, work: Path) -> dict:
    """Check the archive, then lay its parts in `work` and return the manifest."""
    hidden, plain = work / "parts.enc", work / "parts.tar"
    check_code(path, secret, into=hidden)
    with open(hidden, "rb") as source:
        _openssl(secret, source, plain, decrypt=True)
    with tarfile.open(plain) as archive:
        if sorted(archive.getnames()) != sorted(PARTS):
            raise Refused(f"{path.name} does not hold what a backup holds.")
        for name in PARTS:
            with archive.extractfile(name) as source, open(work / name, "wb") as out:
                shutil.copyfileobj(source, out)
    hidden.unlink()
    plain.unlink()
    manifest = json.loads((work / "manifest.json").read_text())
    if digest(work / "db.dump") != manifest["dump_sha256"]:
        raise Refused("The database dump is not the one that was recorded.")
    if file_hashes(work / "files.tar") != manifest["files"]:
        raise Refused("The files are not those that were recorded.")
    return manifest


def digest(path: Path) -> str:
    with open(path, "rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def file_hashes(tar: Path) -> dict:
    """{path: sha256} of the regular files of a tar."""
    found = {}
    with tarfile.open(tar) as archive:
        for member in archive:
            if member.isfile():
                with archive.extractfile(member) as source:
                    name = member.name.removeprefix("./")
                    found[name] = hashlib.file_digest(source, "sha256").hexdigest()
    return found


def rows_in_dump(dump: Path, list_cmd: list[str], work: Path) -> dict:
    """{schema.table: rows} the dump holds, read from the dump itself: it agrees with what a
    restore must give, even while the application was writing."""
    script = work / "dump.sql"
    with open(dump, "rb") as source, open(script, "wb") as out:
        run(list_cmd, stdin=source, stdout=out)
    counts, table = {}, None
    with open(script, "rb") as lines:
        for line in lines:
            if table is None:
                if line.startswith(b"COPY ") and line.rstrip().endswith(b"FROM stdin;"):
                    table = line.split()[1].decode().replace('"', "")
                    counts[table] = 0
            elif line.rstrip(b"\r\n") == b"\\.":
                table = None
            else:
                counts[table] += 1
    script.unlink()
    return counts
