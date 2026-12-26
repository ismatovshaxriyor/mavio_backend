"""The publish script, run in throwaway repositories."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/publish_api_docs.sh"
ENV = {
    "PATH": os.environ["PATH"],
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


def run(cwd, *command, check=True):
    return subprocess.run(command, cwd=cwd, env=ENV, capture_output=True, text=True, check=check)


def git(cwd, *args):
    return run(cwd, "git", *args).stdout.strip()


def publish(cwd, *args):
    return run(cwd, "bash", "scripts/publish_api_docs.sh", *args, check=False)


def commit(repo, name, content):
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(content)
    git(repo, "add", "-A")
    git(repo, "commit", "-m", f"change {name}")


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    (repo / "scripts").mkdir()
    shutil.copy(SCRIPT, repo / "scripts")
    commit(repo, "secret.py", "internal")
    commit(repo, "docs/PLAN.md", "internal")
    commit(repo, "docs/api/README.md", "v1")
    return repo


@pytest.fixture
def remote(repo, tmp_path):
    bare = tmp_path / "remote.git"
    git(tmp_path, "init", "--bare", str(bare))
    git(repo, "remote", "add", "origin", str(bare))
    return bare


def test_publishes_only_docs_api_as_an_orphan_branch(repo, remote):
    result = publish(repo)
    assert result.returncode == 0, result.stderr
    assert git(repo, "ls-tree", "-r", "--name-only", "api-docs") == "README.md"
    assert git(repo, "rev-list", "--count", "api-docs") == "1"
    assert git(repo, "symbolic-ref", "--short", "HEAD") == "main"
    assert git(repo, "status", "--porcelain") == ""
    assert git(remote, "branch", "--list") == "", "nothing is pushed without --push"


def test_unchanged_docs_make_no_commit_and_changes_stack(repo):
    publish(repo)
    first = git(repo, "rev-parse", "api-docs")
    commit(repo, "secret.py", "more")
    assert "up to date" in publish(repo).stdout
    assert git(repo, "rev-parse", "api-docs") == first
    commit(repo, "docs/api/README.md", "v2")
    publish(repo)
    assert git(repo, "rev-parse", "api-docs^") == first
    assert git(repo, "show", "api-docs:README.md") == "v2"


@pytest.mark.parametrize("name", ["docs/api/README.md", "docs/api/new.md"])
def test_refuses_uncommitted_docs(repo, name):
    (repo / name).write_text("dirty")
    result = publish(repo)
    assert result.returncode == 1
    assert "uncommitted" in result.stderr
    assert git(repo, "branch", "--list", "api-docs") == ""


def test_refuses_while_the_branch_is_checked_out(repo, tmp_path):
    publish(repo)
    git(repo, "worktree", "add", str(tmp_path / "docs-tree"), "api-docs")
    assert publish(repo).returncode == 1


def test_unknown_argument(repo):
    assert publish(repo, "--force").returncode == 1


def test_push_and_continue_from_the_remote_in_a_fresh_clone(repo, remote, tmp_path):
    assert publish(repo, "--push").returncode == 0
    first = git(remote, "rev-parse", "api-docs")
    git(repo, "push", "origin", "main")

    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-b", "main", str(remote), str(clone))
    commit(clone, "docs/api/README.md", "v2")
    result = publish(clone, "--push")
    assert result.returncode == 0, result.stderr
    assert git(remote, "rev-parse", "api-docs^") == first
