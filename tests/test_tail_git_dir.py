"""The tail read takes a folder's own `.git` by --git-dir, never by discovery.

From a folder whose `.git` is not a git folder, discovery walks up: to the repo
above, which may ignore the folder, so its unsaved work read clean; or to the
folder itself read as a bare repo, whose `config` a seat can write, and a clean
filter named there ran. Each test builds that on disk and reads it with
the kit's own git, as `session park` and the idle tick do.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from sessiontools import park, reap


def git(*args: str, cwd: Path) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
    subprocess.run(["git", "-c", "commit.gpgsign=false", *args],
                   cwd=cwd, env=env, check=True, capture_output=True, text=True)


def test_a_git_dir_with_no_head_reads_unknown_not_the_repo_above(tmp_path):
    outer = tmp_path / "outer"
    outer.mkdir()
    git("init", "-q", cwd=outer)
    (outer / ".gitignore").write_text("seat/\n")
    git("add", ".gitignore", cwd=outer)
    git("commit", "-q", "-m", "outer", cwd=outer)
    seat = outer / "seat"
    seat.mkdir()
    git("init", "-q", cwd=seat)
    git("commit", "-q", "--allow-empty", "-m", "seat", cwd=seat)
    (seat / "draft.py").write_text("x\n")
    assert park.check_tree(str(seat)).word == park.FAIL      # the control: HEAD in place
    (seat / ".git" / "HEAD").rename(seat / ".git" / "HEAD.aside")
    check = park.check_tree(str(seat))
    assert check.word == park.UNKNOWN, check
    assert "not a git repository" in check.why


def test_a_folder_read_as_bare_runs_nothing_its_config_names(tmp_path):
    seat = tmp_path / "seat"
    marker = tmp_path / "marker"
    bare = ["--git-dir", str(seat)]
    both = [*bare, "--work-tree", str(seat)]
    git("init", "-q", "--bare", str(seat), cwd=tmp_path)
    git(*bare, "config", "core.bare", "false", cwd=tmp_path)
    (seat / "a.txt").write_text("hello\n")
    (seat / ".gitattributes").write_text("*.txt filter=probe\n")
    git(*both, "add", "a.txt", ".gitattributes", cwd=tmp_path)
    git(*both, "commit", "-q", "-m", "seat", cwd=tmp_path)
    (seat / ".git" / "objects").mkdir(parents=True)          # a .git with its HEAD moved aside
    (seat / ".git" / "refs").mkdir()
    git(*bare, "config", "core.worktree", str(seat), cwd=tmp_path)
    git(*bare, "config", "filter.probe.clean", f"touch '{marker}'; cat", cwd=tmp_path)
    os.utime(seat / "a.txt", (1600000000, 1600000000))      # stat-dirty, the same content
    check = park.check_tree(str(seat))
    assert not marker.exists(), "the folder's own config ran a command"
    assert check.word == park.UNKNOWN, check


def test_a_linked_worktree_whose_git_is_a_file_still_reads(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    git("init", "-q", cwd=main)
    git("commit", "-q", "--allow-empty", "-m", "main", cwd=main)
    wt = tmp_path / "wt"
    git("worktree", "add", "-q", str(wt), cwd=main)
    assert (wt / ".git").is_file()
    assert park.check_tree(str(wt)).word == park.PASS
    (wt / "draft.py").write_text("x\n")
    check = park.check_tree(str(wt))
    assert check.word == park.FAIL and "?? draft.py" in check.why, check


def test_the_status_names_the_folders_own_git_dir(tmp_path):
    (tmp_path / ".git").mkdir()
    seen = []

    def fake(args, cwd):
        seen.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")
    assert park.check_tree(str(tmp_path), git=fake).word == park.PASS
    assert seen == [["--git-dir", str(tmp_path / ".git"), "--work-tree", str(tmp_path),
                     *reap.STATUS_ARGS, "--", "."]]


def test_a_task_worktree_is_read_by_its_own_git_dir_and_the_store_as_before(tmp_path):
    (tmp_path / "worktree" / ".git").mkdir(parents=True)
    seen = []

    def fake(args, cwd):
        seen.append((args, cwd.name))
        out = str(cwd) + "\n" if args[0] == "rev-parse" else ""
        return subprocess.CompletedProcess(args, 0, out, "")
    assert reap.tail(tmp_path, git=fake) == (True, "")
    wt = tmp_path / "worktree"
    assert seen[1] == (["--git-dir", str(wt / ".git"), "--work-tree", str(wt),
                        *reap.STATUS_ARGS], "worktree")
    assert seen[2] == ([*reap.STATUS_ARGS, "--", "."], tmp_path.name)
