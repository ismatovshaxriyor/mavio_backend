#!/usr/bin/env python3
"""Show the keys that must also be kept away from this server, to copy into a password manager.
See "Keys first" in docs/RUNBOOK.md.

    ssh -t root@SERVER python3 /srv/mavio/scripts/show_secrets.py

Only on a terminal, never into a file or a pipe. They are shown on a screen of their own, which
is gone after Enter, so they do not stay in the terminal's history. Nothing is written or sent.

    ENV_FILE                 the settings (.env.prod beside this directory)
    BACKUP_PASSPHRASE_FILE   /etc/mavio/backup-passphrase
"""

import os
import signal
import sys
from pathlib import Path

NAMES = ("FERNET_KEYS", "SECRET_KEY", "POSTGRES_PASSWORD")
OWN_SCREEN, OLD_SCREEN = "\033[?1049h\033[2J\033[H", "\033[2J\033[H\033[?1049l"


def settings(path: Path) -> dict[str, str]:
    found = {}
    for line in path.read_text().splitlines():
        name, equals, value = line.strip().partition("=")
        if equals and not name.startswith("#"):
            value = value.strip()
            if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            found[name.strip()] = value
    return found


def collect() -> dict[str, str]:
    env_file = Path(os.environ.get("ENV_FILE") or Path(__file__).parent.parent / ".env.prod")
    passphrase = Path(os.environ.get("BACKUP_PASSPHRASE_FILE") or "/etc/mavio/backup-passphrase")
    values = settings(env_file)
    found = {name: values.get(name, "") for name in NAMES}
    found["BACKUP_PASSPHRASE"] = passphrase.read_text().strip()
    missing = [name for name, value in found.items() if not value]
    if missing:
        raise ValueError(f"Not set: {', '.join(missing)}.")
    return found


def main() -> int:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("Only on a terminal (with ssh: ssh -t).", file=sys.stderr)
        return 1
    try:
        found = collect()
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    # A closed window or a kill also takes the keys off the screen.
    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda *_: sys.exit(1))
    try:
        print(OWN_SCREEN, end="")
        for name, value in found.items():
            print(f"{name}\n{value}\n")
        print("Copy each into the password manager, then press Enter.", end="", flush=True)
        sys.stdin.readline()
    except KeyboardInterrupt:
        pass
    finally:
        print(OLD_SCREEN, end="", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
