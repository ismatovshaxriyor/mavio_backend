"""scripts/backup.py and restore.py, with stand-ins for the database commands: what a dump holds
is read from its SQL, so a "dump" here is that SQL and LIST_CMD is `cat`. No PostgreSQL."""

import fcntl
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import backup  # noqa: E402
import backup_lib  # noqa: E402
import restore  # noqa: E402

PASSPHRASE = "a-passphrase-only-for-these-tests"
DUMP = "-- dump\nCOPY public.a (x) FROM stdin;\n1\n2\n\\.\nCOPY public.b (x) FROM stdin;\n\\.\n"
ANSWER = """import sys
from pathlib import Path
here = Path(__file__).parent
name = "counts" if "query_to_xml" in sys.argv[-1] else "tables"
print((here / name).read_text())
"""


class Server:
    def __init__(self, root: Path, monkeypatch):
        self.root, self.env = root, monkeypatch
        self.backups, self.files, self.target = root / "backups", root / "files", root / "target"
        for folder in (self.backups, self.files, self.target):
            folder.mkdir()
        (self.files / "icon.png").write_bytes(b"\x00picture")
        (root / "dump").write_text(DUMP)
        (root / "tables").write_text("0")
        (root / "counts").write_text("public.a|2\npublic.b|0")
        (root / "answer.py").write_text(ANSWER)
        for name, value in {
            "BACKUP_DIR": self.backups,
            "BACKUP_PASSPHRASE": PASSPHRASE,
            "DUMP_CMD": f"cat '{root}/dump'",
            "LIST_CMD": "cat",
            "FILES_CMD": f"tar -C '{self.files}' -cf - .",
            "QUERY_CMD": f"'{sys.executable}' '{root}/answer.py'",
            "RESTORE_CMD": f"""sh -c 'cat > "{root}/restored.sql"'""",
            "TARGET_FILES_CMD": f"tar -C '{self.target}' -cf - .",
            "FILES_RESTORE_CMD": f"tar -C '{self.target}' -xf -",
        }.items():
            monkeypatch.setenv(name, str(value))

    def archives(self) -> list[str]:
        return sorted(path.name for path in self.backups.glob("*.backup"))

    def backed_up(self) -> Path:
        assert backup.main() == 0
        [name] = self.archives()
        return self.backups / name

    def untouched(self) -> bool:
        return not (self.root / "restored.sql").exists() and not list(self.target.iterdir())


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setattr(backup_lib, "ITERATIONS", 1000)  # the real number is slow on purpose
    monkeypatch.delenv("BACKUP_PASSPHRASE_FILE", raising=False)
    for name in ("KEEP_DAILY", "KEEP_WEEKLY"):
        monkeypatch.delenv(name, raising=False)
    return Server(tmp_path, monkeypatch)


def test_a_backup_is_encrypted_and_comes_back(server, capsys):
    made = server.backed_up()

    assert made.stat().st_mode & 0o777 == 0o600
    assert (server.backups / "last-success").stat().st_mode & 0o777 == 0o644
    assert not (server.backups / "last-failure").exists()
    assert b"COPY public.a" not in made.read_bytes() and b"icon.png" not in made.read_bytes()
    assert not list(server.backups.glob(".partial-*"))

    assert restore.main([str(made)]) == 0
    assert (server.root / "restored.sql").read_text() == DUMP
    assert (server.target / "icon.png").read_bytes() == b"\x00picture"
    assert "2 tables, 2 rows, 1 files" in capsys.readouterr().out


def test_the_passphrase_is_never_on_a_command_line(server, monkeypatch):
    seen = server.root / "argv"
    wrapper = server.root / "openssl"
    wrapper.write_text(f'#!/bin/sh\necho "$@" >> "{seen}"\nexec openssl "$@"\n')
    wrapper.chmod(0o755)
    monkeypatch.setenv("OPENSSL", str(wrapper))
    file = server.root / "passphrase"
    file.write_text(PASSPHRASE + "\n")
    monkeypatch.delenv("BACKUP_PASSPHRASE")
    monkeypatch.setenv("BACKUP_PASSPHRASE_FILE", str(file))

    server.backed_up()

    assert "enc" in seen.read_text() and PASSPHRASE not in seen.read_text()


def cut(data: bytes) -> bytes:
    return data[:-100]


def changed(data: bytes) -> bytes:
    middle = len(data) // 2
    return data[:middle] + bytes([data[middle] ^ 1]) + data[middle + 1 :]


@pytest.mark.parametrize("damage", [cut, changed, lambda data: data[:20], None])
def test_a_bad_archive_or_passphrase_touches_nothing(server, monkeypatch, damage, capsys):
    made = server.backed_up()
    if damage:
        made.write_bytes(damage(made.read_bytes()))
    else:
        monkeypatch.setenv("BACKUP_PASSPHRASE", "another-passphrase-altogether")
    monkeypatch.setenv("QUERY_CMD", "false")  # the database is not even asked

    assert restore.main([str(made)]) == 1
    assert server.untouched()
    assert "damaged or cut off" in capsys.readouterr().err


def test_a_database_with_a_table_is_refused(server, capsys):
    made = server.backed_up()
    (server.root / "tables").write_text("1")

    assert restore.main([str(made)]) == 1
    assert server.untouched()
    assert "database is not empty" in capsys.readouterr().err


def test_a_files_directory_with_a_file_is_refused(server, capsys):
    made = server.backed_up()
    (server.target / "old.txt").write_text("keep me")

    assert restore.main([str(made)]) == 1
    assert not (server.root / "restored.sql").exists()
    assert [path.name for path in server.target.iterdir()] == ["old.txt"]
    assert "files directory is not empty" in capsys.readouterr().err


def test_what_did_not_come_back_is_named(server, monkeypatch, capsys):
    made = server.backed_up()
    (server.root / "counts").write_text("public.a|1\npublic.b|0")
    monkeypatch.setenv("FILES_RESTORE_CMD", "cat")  # reads the tar and writes no file

    assert restore.main([str(made)]) == 1
    said = capsys.readouterr().err
    assert "public.a: 2 recorded, 1 restored" in said
    assert "file icon.png is missing or different" in said


@pytest.mark.parametrize(
    "name, value",
    [
        ("DUMP_CMD", "false"),
        ("DUMP_CMD", "true"),  # nothing came out
        ("FILES_CMD", "false"),
        ("FILES_CMD", "true"),
        ("LIST_CMD", "true"),  # a dump without a table
        ("BACKUP_PASSPHRASE", "too short"),
        ("KEEP_DAILY", "0"),
    ],
)
def test_a_failed_backup_leaves_only_the_word_of_it(server, monkeypatch, name, value):
    (server.backups / "last-success").write_text("yesterday")
    monkeypatch.setenv(name, value)

    assert backup.main() == 1
    assert server.archives() == []
    assert (server.backups / "last-failure").exists()
    assert (server.backups / "last-success").read_text() == "yesterday"
    assert not list(server.backups.glob(".partial-*"))


def test_an_archive_that_cannot_be_read_back_is_not_kept(server, monkeypatch):
    sealed = backup_lib.seal

    def spoiled(work, secret, target):
        sealed(work, secret, target)
        target.write_bytes(changed(target.read_bytes()))

    monkeypatch.setattr(backup_lib, "seal", spoiled)

    assert backup.main() == 1
    assert server.archives() == []


def test_one_backup_at_a_time(server):
    with open(server.backups / ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)

        assert backup.main() == 1
    assert server.archives() == []


def test_a_backup_is_never_written_over(server):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    first = backup.make(server.backups, PASSPHRASE, now)
    before = first.read_bytes()

    with pytest.raises(backup_lib.Refused):
        backup.make(server.backups, PASSPHRASE, now)
    assert first.read_bytes() == before


def named(when: datetime) -> str:
    return f"mavio-{when:%Y%m%dT%H%M%SZ}.backup"


def test_old_copies_go_and_nothing_else(server):
    made = server.backed_up()
    start = datetime(2026, 3, 31, 2, tzinfo=UTC)
    # Two a day for sixty days, older than the one just made.
    old = [start - timedelta(days=day, hours=hour) for day in range(60) for hour in (0, 1)]
    for when in old:
        (server.backups / named(when)).write_bytes(b"x")
    others = ["notes.txt", "mavio-20200101T000000Z.backup.old", "other-20200101T000000Z.backup"]
    for name in others:
        (server.backups / name).write_text("x")
    (server.backups / named(datetime(2019, 1, 1))).mkdir()
    (server.backups / named(datetime(2018, 1, 1))).symlink_to(server.backups / "notes.txt")

    backup.prune(server.backups, PASSPHRASE, made, daily=7, weekly=4)

    # The one just made takes one of the days and one of the weeks: 6 more days (31 to 26
    # March) and 3 more weeks, of which only the oldest is not among those days.
    kept = {named(start - timedelta(days=day)) for day in range(6)}
    kept |= {named(datetime(2026, 3, 22, 2))}
    everything = {path.name for path in server.backups.iterdir()} - {".lock", "last-success"}
    assert everything == kept | {made.name, *others} | {
        named(datetime(2019, 1, 1)),
        named(datetime(2018, 1, 1)),
    }


def test_the_newest_good_copy_is_never_deleted(server):
    good = backup.make(server.backups, PASSPHRASE, datetime(2026, 1, 1, tzinfo=UTC))
    broken = [server.backups / named(datetime(2026, 2, day)) for day in (1, 2, 3)]
    for path in broken:
        path.write_bytes(b"not an archive")

    backup.prune(server.backups, PASSPHRASE, broken[-1], daily=1, weekly=0)

    assert server.archives() == [good.name, broken[-1].name]


def test_the_copy_just_made_stays_when_the_clock_went_back(server):
    later = backup.make(server.backups, PASSPHRASE, datetime(2026, 5, 1, tzinfo=UTC))
    made = backup.make(server.backups, PASSPHRASE, datetime(2026, 4, 1, tzinfo=UTC))

    backup.prune(server.backups, PASSPHRASE, made, daily=1, weekly=0)

    assert server.archives() == [made.name, later.name]


def test_a_command_that_writes_nothing_is_named(server, monkeypatch, capsys):
    monkeypatch.setenv("FILES_CMD", "true")

    assert backup.main() == 1
    assert "files.tar came out empty" in capsys.readouterr().err


def test_the_finished_backup_is_handed_on(server, monkeypatch, capsys):
    script = server.root / "send.py"
    script.write_text(
        "import sys; d = sys.stdin.buffer.read(); print(sys.argv[1:], len(d), d[:8].decode())"
    )
    monkeypatch.setenv("SEND_CMD", f"'{sys.executable}' '{script}'")
    monkeypatch.setattr(sys, "argv", ["backup.py"])
    assert backup.main() == 0
    [made] = server.backups.glob("mavio-*.backup")
    size = made.stat().st_size
    assert f"['{made.name}', '{size}'] {size} MAVIOBK1" in capsys.readouterr().out


@pytest.mark.parametrize("command", ["false", "/no/such/program"])
def test_a_copy_that_fails_does_not_fail_the_backup(server, monkeypatch, capsys, command):
    monkeypatch.setenv("SEND_CMD", command)
    monkeypatch.setattr(sys, "argv", ["backup.py"])
    assert backup.main() == 0
    assert "NO COPY WAS SENT" in capsys.readouterr().err
    assert (server.backups / "last-success").exists()


def test_without_a_copy_nothing_is_run(server, monkeypatch, capsys):
    monkeypatch.setenv("SEND_CMD", "/no/such/program")
    monkeypatch.setattr(sys, "argv", ["backup.py", "--no-copy"])
    assert backup.main() == 0 and "COPY" not in capsys.readouterr().err
