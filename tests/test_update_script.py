"""scripts/update.sh with stand-ins for Docker: whatever fails before the new version answers,
the old one stays, alone, and the version written down is its own."""

import os
import signal
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/update.sh"
# A list of web containers in a file; FAIL names the step that goes wrong.
COMPOSE = """#!/usr/bin/env bash
echo "dc $*" >> "$ROOT/log"
step=other
case "$1" in
  ps) [ "$2" = --format ] || cat "$ROOT/webs"; exit 0 ;;
  build) step=build ;;
  run) step=migrate ;;
  up) case "$*" in *web=2*) step=start ;; *" proxy"*) step=proxy ;; *beat*) step=workers ;; esac ;;
  *) exit 0 ;;
esac
[ "$step" = start ] && [ "$FAIL" != nothing ] && echo new >> "$ROOT/webs"
[ "$HANG" = "$step" ] && { touch "$ROOT/hanging"; sleep 3; }
[ "$FAIL" != "$step" ]
"""
DOCKER = """#!/usr/bin/env bash
echo "docker $*" >> "$ROOT/log"
case "$1" in
  inspect) [ "$FAIL" = health ] && echo unhealthy || echo healthy ;;
  rm) for last; do :; done; grep -vxF "$last" "$ROOT/webs" > "$ROOT/w"; mv "$ROOT/w" "$ROOT/webs" ;;
esac
exit 0
"""


class Server:
    def __init__(self, root: Path):
        self.root, self.repo, tools = root, root / "repo", root / "bin"
        (self.repo / "scripts").mkdir(parents=True)
        tools.mkdir()
        (self.repo / "scripts/update.sh").write_bytes(SCRIPT.read_bytes())
        (self.repo / "scripts/backup.py").write_text(
            "import os, sys; sys.exit(os.environ['FAIL'] == 'backup')"
        )
        lock = '#!/bin/sh\n[ ! -e "$ROOT/locked" ]\n'
        for name, text in (("dc", COMPOSE), ("docker", DOCKER), ("flock", lock)):
            (tools / name).write_text(text)
            (tools / name).chmod(0o755)
        (root / "webs").write_text("old\n")
        self.env = {
            "PATH": f"{tools}:{os.environ['PATH']}",
            "ROOT": str(root),
            "DC": "dc",
            "FAIL": "",
            "HANG": "",
            "HEALTH_TRIES": "2",
            "HEALTH_WAIT": "0",
            "GIT_CONFIG_GLOBAL": os.devnull,
        }
        author = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        for command in (["init", "-q"], ["add", "-A"], [*author, "commit", "-qm", "x"]):
            subprocess.run(["git", *command], cwd=self.repo, env=self.env, check=True)
        self.settings = self.repo / ".env.prod"
        self.settings.write_text("A=1\nMAVIO_VERSION=oldone\nSECRET=x\n")
        self.settings.chmod(0o600)

    def start(self, **env):
        return subprocess.Popen(
            ["bash", "scripts/update.sh"],
            cwd=self.repo,
            env=self.env | env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
            # Tests that run in the background are started with it ignored.
            preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
        )

    def run(self, **env):
        process = self.start(**env)
        said, _ = process.communicate(timeout=30)
        return process.returncode, said

    @property
    def webs(self):
        return (self.root / "webs").read_text().split()

    def untouched(self):
        assert self.webs == ["old"]
        assert self.settings.read_text() == "A=1\nMAVIO_VERSION=oldone\nSECRET=x\n"
        assert self.settings.stat().st_mode & 0o777 == 0o600
        assert not list(self.repo.glob(".env.prod?*"))


@pytest.fixture
def server(tmp_path):
    return Server(tmp_path)


def test_the_new_version_takes_over(server):
    code, said = server.run()
    assert code == 0, said
    assert server.webs == ["new"] and "MAVIO_VERSION=oldone" not in server.settings.read_text()
    log = (server.root / "log").read_text()
    assert log.index("web=2") < log.index("docker stop old") < log.index("up -d --no-deps beat")


@pytest.mark.parametrize("step", ["backup", "build", "migrate", "start", "nothing", "health"])
def test_a_failure_before_it_answers_leaves_the_old_one(server, step):
    code, said = server.run(FAIL=step)
    assert code != 0 and "oldone goes on answering" in said
    server.untouched()
    # And the way is free for the next try.
    code, said = server.run()
    assert code == 0 and server.webs == ["new"], said


@pytest.mark.parametrize("name", ["SIGHUP", "SIGTERM", "SIGINT"])
@pytest.mark.parametrize("step", ["build", "start"])
def test_a_cut_connection_or_a_stop_leaves_the_old_one(server, name, step):
    process = server.start(HANG=step)
    for _ in range(200):
        if (server.root / "hanging").exists():
            break
        time.sleep(0.05)
    # Ctrl-C reaches everything in the terminal, the others the script alone.
    (os.killpg if name == "SIGINT" else os.kill)(process.pid, getattr(signal, name))
    process.communicate(timeout=30)
    assert process.returncode != 0
    server.untouched()


def test_a_late_failure_does_not_take_the_new_version_away(server):
    code, _ = server.run(FAIL="workers")
    assert code != 0 and server.webs == ["new"]
    assert "MAVIO_VERSION=oldone" not in server.settings.read_text()


def test_with_no_web_running_it_still_starts_one(server):
    (server.root / "webs").write_text("")
    code, said = server.run()
    assert code == 0 and server.webs == ["new"], said


def test_it_does_not_start_beside_another_or_on_a_changed_checkout(server):
    (server.root / "locked").touch()
    assert server.run()[0] != 0
    (server.root / "locked").unlink()
    (server.repo / "scripts/backup.py").write_text("changed")
    code, said = server.run()
    assert code != 0 and "has changes" in said
    server.untouched()
