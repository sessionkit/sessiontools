"""The tree check never runs a seat's planted git config.

A seat writes its own folder. A nested repo whose git dir lives elsewhere, with
`core.fsmonitor` set in that git dir's config and the repo added as a gitlink, ran
the planted command as whoever ran `reap.tail` while the status was
`--ignore-submodules=none`. Each test plants a harmless marker command and reads,
from outside, that the marker was never made.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from sessiontools import reap
from sessiontools.start import record


def git(*args: str, cwd: Path) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
    subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "protocol.file.allow=always", *args],
                   cwd=cwd, env=env, check=True, capture_output=True, text=True)


def plant(config: Path, marker: Path) -> None:
    with config.open("a") as fh:
        fh.write(f'[core]\n\tfsmonitor = "touch {marker}; false"\n')


def seat_with_nested(tmp_path: Path) -> tuple[Path, Path]:
    """A store repo holding a task dir; in it SUB, a gitlink whose git dir G
    is outside the tree, with fsmonitor planted in G/config."""
    store = tmp_path / "store"
    task = store / "task"
    task.mkdir(parents=True)
    git("init", "-q", cwd=store)
    (task / "a.txt").write_text("a\n")
    git("add", "-A", cwd=store)
    git("commit", "-qm", "base", cwd=store)
    g = tmp_path / "G"
    git("init", "-q", f"--separate-git-dir={g}", "sub", cwd=task)
    (task / "sub" / "s.txt").write_text("s\n")
    git("add", "s.txt", cwd=task / "sub")
    git("commit", "-qm", "s", cwd=task / "sub")
    git("add", "sub", cwd=task)
    git("commit", "-qm", "gitlink", cwd=store)
    marker = tmp_path / "MARKER"
    plant(g / "config", marker)   # after the nested add and commit, so setup never runs it
    # Same bytes, a new mtime: the nested index must refresh, and a refresh asks
    # fsmonitor. (A changed size reads modified without a refresh, and asks nothing.)
    s = task / "sub" / "s.txt"
    st = s.stat()
    os.utime(s, (st.st_atime + 5, st.st_mtime + 5))
    return task, marker


def test_the_tree_check_never_runs_a_nested_repos_fsmonitor(tmp_path):
    task, marker = seat_with_nested(tmp_path)
    reap.tail(task)
    assert not marker.exists(), "the nested repo's planted fsmonitor ran"


def _old_git(args, cwd):
    """reap._git as it was before this fix: no `-c core.fsmonitor=false`."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"})
    return subprocess.run(["git", "--no-optional-locks", *args], cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=30, check=False)


def _args(submodules: str) -> tuple[str, ...]:
    return tuple(f"--ignore-submodules={submodules}" if a.startswith("--ignore-submodules") else a
                 for a in reap.STATUS_ARGS)


def test_the_old_check_did_run_it(tmp_path, monkeypatch):
    """The test can fail: with the old git (no -c) and `=none`, the marker is made."""
    task, marker = seat_with_nested(tmp_path)
    monkeypatch.setattr(reap, "STATUS_ARGS", _args("none"))
    reap.tail(task, git=_old_git)
    assert marker.exists(), "the old check should run the nested fsmonitor: this test could not fail"


def test_ignore_submodules_all_alone_stops_it(tmp_path):
    """Each guard holds alone: `=all` with the old git."""
    task, marker = seat_with_nested(tmp_path)
    reap.tail(task, git=_old_git)
    assert not marker.exists()


def test_the_fsmonitor_flag_alone_stops_it(tmp_path, monkeypatch):
    """Each guard holds alone: `-c core.fsmonitor=false` with `=none`; git hands -c to the nested repo."""
    task, marker = seat_with_nested(tmp_path)
    monkeypatch.setattr(reap, "STATUS_ARGS", _args("none"))
    reap.tail(task)
    assert not marker.exists()


def test_the_tree_check_never_runs_the_seats_own_fsmonitor(tmp_path):
    task, _ = seat_with_nested(tmp_path)
    marker = tmp_path / "OUTER"
    plant(task.parent / ".git" / "config", marker)
    (task / "a.txt").write_text("changed\n")
    reap.tail(task)
    assert not marker.exists(), "the seat's own repo's planted fsmonitor ran"


def test_an_untracked_nested_repo_still_reads_dirty(tmp_path):
    """=all hides a gitlink's own dirt, by the ruling; a nested repo never added still shows."""
    store = tmp_path / "store"
    task = store / "task"
    task.mkdir(parents=True)
    git("init", "-q", cwd=store)
    (task / "a.txt").write_text("a\n")
    git("add", "-A", cwd=store)
    git("commit", "-qm", "base", cwd=store)
    git("init", "-q", "loose", cwd=task)
    (task / "loose" / "x").write_text("x\n")
    clean, detail = reap.tail(task)
    assert not clean and "loose" in detail, detail


def test_check_ignore_never_runs_a_planted_fsmonitor(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    git("init", "-q", cwd=repo)
    (repo / "a").write_text("a\n")
    git("add", "a", cwd=repo)
    git("commit", "-qm", "a", cwd=repo)
    marker = tmp_path / "CI"
    plant(repo / ".git" / "config", marker)
    record.git_ignore_state(str(repo / "zz"))
    assert not marker.exists(), "check-ignore ran the planted fsmonitor"
