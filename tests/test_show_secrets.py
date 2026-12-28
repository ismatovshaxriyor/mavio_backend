"""scripts/show_secrets.py: on a terminal only, and off the screen afterwards."""

import os
import pty
import signal
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "show_secrets.py"
ENV = """# SECRET_KEY=an-old-one
API_HOST=api.example.com
POSTGRES_PASSWORD=pass-word=
SECRET_KEY='quoted#key$'
FERNET_KEYS=new-key=,old-key=
"""


@pytest.fixture
def env(tmp_path):
    (tmp_path / "env").write_text(ENV)
    (tmp_path / "passphrase").write_text("the-passphrase=\n")
    return os.environ | {
        "ENV_FILE": str(tmp_path / "env"),
        "BACKUP_PASSPHRASE_FILE": str(tmp_path / "passphrase"),
    }


def on_terminal(env, act):
    """What the terminal got before and after `act(process, terminal)`, and the exit code."""
    ours, theirs = pty.openpty()
    process = subprocess.Popen(
        [sys.executable, SCRIPT],
        env=env,
        stdin=theirs,
        stdout=theirs,
        stderr=theirs,
        preexec_fn=lambda: signal.signal(signal.SIGINT, signal.default_int_handler),
    )
    os.close(theirs)
    before = b""
    while b"press Enter" not in before:
        before += os.read(ours, 4096)
    act(process, ours)
    after = b""
    while b"\033[?1049l" not in after:
        after += os.read(ours, 4096)
    code = process.wait(10)
    os.close(ours)
    return before.decode(), after.decode(), code


@pytest.mark.parametrize(
    ("act", "code"),
    [
        (lambda process, terminal: os.write(terminal, b"\n"), 0),
        (lambda process, terminal: process.send_signal(signal.SIGINT), 0),
        (lambda process, terminal: process.send_signal(signal.SIGHUP), 1),
        (lambda process, terminal: process.send_signal(signal.SIGTERM), 1),
    ],
    ids=["enter", "ctrl-c", "closed", "killed"],
)
def test_shown_whole_on_a_screen_that_goes_away(env, act, code):
    before, after, exit_code = on_terminal(env, act)
    assert before.startswith("\033[?1049h")
    lines = before.splitlines()
    for name, value in {
        "FERNET_KEYS": "new-key=,old-key=",
        "SECRET_KEY": "quoted#key$",
        "POSTGRES_PASSWORD": "pass-word=",
        "BACKUP_PASSPHRASE": "the-passphrase=",
    }.items():
        assert any(line.endswith(name) for line in lines)
        assert value in lines
    assert "api.example.com" not in before
    assert "Traceback" not in after
    assert after.endswith("\033[?1049l")
    assert exit_code == code


def test_never_into_a_pipe(env):
    done = subprocess.run([sys.executable, SCRIPT], env=env, capture_output=True, text=True)
    assert done.returncode == 1
    assert done.stdout == ""
    assert "Only on a terminal" in done.stderr
    assert "key" not in done.stderr


@pytest.mark.parametrize("name", ["env", "passphrase"])
def test_says_what_is_missing_and_shows_nothing(env, tmp_path, name):
    (tmp_path / name).write_text("")
    ours, theirs = pty.openpty()
    done = subprocess.run([sys.executable, SCRIPT], env=env, stdin=theirs, stdout=theirs, stderr=-1)
    os.close(theirs)
    os.close(ours)
    assert done.returncode == 1
    assert b"Not set" in done.stderr
    assert b"passphrase=" not in done.stderr and b"key=" not in done.stderr
