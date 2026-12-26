"""`on --repo` clones under the agent home; the starter fetches in the clone.

Real git in tmp_path (the env fixture is hermetic: HOME, the state dir and
git's global config are all under tmp_path). Every marker is read from
outside the code under test.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from git_support import HOOKS_OFF
from test_maintainer_changed import STORE, _agent, _git, _repo, _trust, env, pager
from test_maintainer_start import NOW, RECEIPT, _row, seams

from sessiontools.maintainer import changed, start

__all__ = ["env", "pager", "seams"]  # fixtures, imported so pytest finds them here

#: The real fetch: the seams fixture fakes it for the older tests.
REAL_FETCH = start.fetch_clone


def _commit(env, repo: Path, name: str) -> str:
    (repo / name).write_text(name + "\n")
    _git(env, "-C", str(repo), "add", name)
    _git(env, "-C", str(repo), "commit", "-q", "-m", name)
    return _git(env, "-C", str(repo), "rev-parse", "HEAD")


def _on(tmp_path, env, repo: Path) -> Path:
    _agent(env)
    folder = changed.folder_for(STORE, repo, env)
    _trust(env, folder)
    assert changed.main([STORE, "on", "--repo", str(repo)], env) == 0
    return folder


def _start(env, seams, monkeypatch) -> list[str]:
    """A START through act, with the real fetch."""
    monkeypatch.setattr(start, "fetch_clone", REAL_FETCH)
    seams.waits = {STORE: ["ask-1"]}
    seams.session_answer = (0, RECEIPT, "")
    row = _row(env)
    assert row.verdict == "START", row.why
    return start.act(row, env, now=NOW)


# ---------- fresh-at-start -----------------------------------------------------

@pytest.mark.parametrize("packed", [False, True], ids=["loose", "packed"])
def test_a_fetch_brings_the_repos_new_commit(tmp_path, env, pager, packed):
    repo = _repo(tmp_path, env)
    folder = _on(tmp_path, env, repo)
    if packed:
        _git(env, "-C", str(folder), "pack-refs", "--all")
        assert not (folder / ".git" / "refs" / "remotes" / "origin" / "main").exists()
    old = _git(env, "-C", str(repo), "rev-parse", "main")
    new = _commit(env, repo, "two")
    assert start.clone_ref(folder, "refs/remotes/origin/main") == old
    said = start.fetch_clone(folder, repo, env)
    assert said == f"fetched origin/main: {old[:7]} to {new[:7]}"
    assert start.clone_ref(folder, "refs/remotes/origin/main") == new
    assert _git(env, "-C", str(folder), "rev-parse", "origin/main") == new
    assert start.fetch_clone(folder, repo, env) == f"origin/main at {new[:7]}, nothing new"


# ---------- fetch-skips-nested -------------------------------------------------

def _nested(tmp_path, env) -> tuple[Path, Path, Path]:
    """.scratch/measure3.sh and measure4.sh as a fixture: REPO's main holds
    sub3 (a gitlink and .gitmodules); `on` clones it; a plant at sub3 runs
    MARKER through its uploadpack; REPO then moves the gitlink to an oid the
    plant lacks. (repo, folder, marker)."""
    other = tmp_path / "other"
    _git(env, "init", "-q", "-b", "main", str(other))
    _git(env, "-C", str(other), "commit", "-q", "--allow-empty", "-m", "o1")
    o1 = _git(env, "-C", str(other), "rev-parse", "HEAD")
    _git(env, "-C", str(other), "commit", "-q", "--allow-empty", "-m", "o2")
    o2 = _git(env, "-C", str(other), "rev-parse", "HEAD")
    repo = tmp_path / "git" / "foobar"
    repo.mkdir(parents=True)
    _git(env, "-C", str(repo), "init", "-q", "-b", "main")
    _git(env, "-C", str(repo), "update-index", "--add", "--cacheinfo", f"160000,{o1},sub3")
    (repo / ".gitmodules").write_text(f'[submodule "sub3"]\n\tpath = sub3\n\turl = {other}\n')
    _git(env, "-C", str(repo), "add", ".gitmodules")
    _git(env, "-C", str(repo), "commit", "-q", "-m", "gitlink sub3 at o1")
    folder = _on(tmp_path, env, repo)
    plant = folder / "sub3"
    shutil.rmtree(plant, ignore_errors=True)
    _git(env, "init", "-q", f"--separate-git-dir={tmp_path / 'plant.git'}", str(plant))
    marker = tmp_path / "MARKER"
    _git(env, "-C", str(plant), "config", "remote.origin.uploadpack",
         f"touch {marker}; git-upload-pack")
    _git(env, "-C", str(plant), "config", "remote.origin.url", str(other))
    _git(env, "-C", str(repo), "update-index", "--cacheinfo", f"160000,{o2},sub3")
    _git(env, "-C", str(repo), "commit", "-q", "-m", "move sub3 to o2")
    return repo, folder, marker


def test_the_same_fetch_without_no_recurse_runs_the_plant(tmp_path, env, pager):
    """The positive control: it is what shows the next test able to fail."""
    repo, folder, marker = _nested(tmp_path, env)
    subprocess.run(["git", *HOOKS_OFF, "-C", str(folder), "fetch", "--no-auto-maintenance",
                    "-q", str(repo), "+refs/heads/main:refs/remotes/origin/main"],
                   check=False, capture_output=True, env=env)
    assert marker.exists()


def test_fetch_clone_never_reaches_the_plant(tmp_path, env, pager):
    repo, folder, marker = _nested(tmp_path, env)
    said = start.fetch_clone(folder, repo, env)
    assert said.startswith("fetched origin/main: "), said
    assert not marker.exists()


# ---------- one-git-in-the-folder ----------------------------------------------

def test_every_git_names_the_repo_and_only_the_fetch_the_folder(tmp_path, env, pager, seams,
                                                                 monkeypatch):
    repo = _repo(tmp_path, env)
    (repo / "uv.lock").write_text("version = 1\n")
    _git(env, "-C", str(repo), "add", "uv.lock")
    _git(env, "-C", str(repo), "commit", "-q", "-m", "lock")
    gits: list[list[str]] = []
    uvs: list[Path] = []
    real = changed._git

    def logged(args, env, timeout=None):
        gits.append(list(args))
        return real(args, env, timeout)
    monkeypatch.setattr(changed, "_git", logged)
    monkeypatch.setattr(changed, "_uv_sync", lambda folder, env: uvs.append(folder))
    folder = changed.folder_for(STORE, repo, env)
    assert not folder.exists()
    _on(tmp_path, env, repo)
    clones = [a for a in gits if a[:1] == ["clone"]]
    assert clones == [["clone", "-q", "--no-recurse-submodules", str(repo), str(folder)]]
    assert uvs == [folder]
    first = len(gits)
    assert changed.main([STORE, "on", "--repo", str(repo)], env) == 0
    assert uvs == [folder]                               # uv in the first on alone
    assert not any(a[:1] == ["clone"] for a in gits[first:])
    before = len(gits)
    out = _start(env, seams, monkeypatch)
    assert out[0] == f"origin/main at {_git(env, '-C', str(repo), 'rev-parse', 'main')[:7]}, nothing new"
    fetches = [a for a in gits[before:] if "fetch" in a]
    # the fetch names the git folder: no -C, so git discovers nothing
    assert len(fetches) == 1 and fetches[0][:2] == ["--git-dir", str(folder / ".git")]
    for args in gits:
        if args[:1] == ["clone"] or args in fetches:
            continue
        assert args[:2] == ["-C", str(repo)], args
    assert uvs == [folder]


# ---------- adopt-only-clean ---------------------------------------------------

def _clone_by_hand(tmp_path, env, repo: Path) -> Path:
    folder = changed.folder_for(STORE, repo, env)
    folder.parent.mkdir(parents=True, exist_ok=True)
    _git(env, "clone", "-q", str(repo), str(folder))
    return folder


def _snapshot(folder: Path) -> dict[str, bytes]:
    return {str(p): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def test_an_fsmonitor_key_refuses_on_and_writes_nothing(tmp_path, env, pager, capsys):
    repo = _repo(tmp_path, env)
    folder = _clone_by_hand(tmp_path, env, repo)
    _git(env, "-C", str(folder), "config", "core.fsmonitor", "touch /nope")
    before = _snapshot(folder)
    _agent(env)
    assert changed.main([STORE, "on", "--repo", str(repo)], env) == 1
    err = capsys.readouterr().err
    assert "core.fsmonitor" in err and "move it away" in err
    assert _snapshot(folder) == before
    assert changed.read_record(STORE, env) is None


def test_a_hook_refuses_on(tmp_path, env, pager, capsys):
    repo = _repo(tmp_path, env)
    folder = _clone_by_hand(tmp_path, env, repo)
    (folder / ".git" / "hooks" / "pre-commit").write_text("#!/bin/sh\n")
    _agent(env)
    assert changed.main([STORE, "on", "--repo", str(repo)], env) == 1
    assert "hook pre-commit" in capsys.readouterr().err
    assert changed.read_record(STORE, env) is None


def test_a_clean_clone_with_no_remote_is_adopted(tmp_path, env, pager, capsys):
    repo = _repo(tmp_path, env)
    folder = _clone_by_hand(tmp_path, env, repo)
    _git(env, "-C", str(folder), "remote", "remove", "origin")
    capsys.readouterr()
    _on(tmp_path, env, repo)
    assert f"did folder: origin set to {repo}" in capsys.readouterr().out.splitlines()
    assert _git(env, "-C", str(folder), "config", "remote.origin.url") == str(repo)
    assert _git(env, "-C", str(folder), "config", "remote.origin.fetch") == \
        "+refs/heads/*:refs/remotes/origin/*"


def test_a_clone_turned_unclean_skips_the_fetch_and_starts(tmp_path, env, pager, seams,
                                                           monkeypatch):
    repo = _repo(tmp_path, env)
    folder = _on(tmp_path, env, repo)
    _git(env, "-C", str(folder), "config", "core.fsmonitor", "touch /nope")
    old = start.clone_ref(folder, "refs/remotes/origin/main")
    _commit(env, repo, "two")
    out = _start(env, seams, monkeypatch)
    assert out[0].startswith(f"no fetch: {folder} is not clean (")
    assert "core.fsmonitor" in out[0] and out[0].endswith("origin/main is stale")
    assert out[1].startswith("started ")
    assert len(seams.session) == 1
    assert start.clone_ref(folder, "refs/remotes/origin/main") == old


# ---------- null-repo-takes-repo -----------------------------------------------

def test_a_record_with_no_repo_takes_one_and_keeps_at_and_folder(tmp_path, env, pager):
    _agent(env)
    folder = changed.folder_for(STORE, None, env)
    _trust(env, folder)
    assert changed.main([STORE, "on"], env) == 0
    before = changed.read_record(STORE, env)
    assert before["repo"] is None
    shutil.rmtree(folder)
    repo = _repo(tmp_path, env)
    _git(env, "clone", "-q", str(repo), str(folder))
    path = changed.record_path(STORE, env)
    path.write_text(path.read_text().replace(before["at"], "2001-01-01T00:00:00+00:00"))
    assert changed.main([STORE, "on", "--repo", str(repo)], env) == 0
    after = changed.read_record(STORE, env)
    assert after["at"] == "2001-01-01T00:00:00+00:00"
    assert (after["folder"], after["repo"]) == (str(folder), str(repo))


# ---------- fetch-fails-open ---------------------------------------------------

def test_a_fetch_git_refuses_starts_the_seat_and_says_fetch_failed(tmp_path, env, pager,
                                                                  seams, monkeypatch):
    repo = _repo(tmp_path, env)
    _on(tmp_path, env, repo)
    # REPO stands; the branch it names is not there, so the fetch itself fails.
    monkeypatch.setattr(start, "fetch_branch", lambda repo, env: "gone")
    out = _start(env, seams, monkeypatch)
    assert out[0].startswith("fetch failed (exit "), out
    assert out[0].endswith("origin/gone is stale")
    assert out[1].startswith("started ") and len(seams.session) == 1


def test_a_repo_wholly_gone_starts_the_seat_and_says_fetch_failed(tmp_path, env, pager,
                                                                  seams, monkeypatch):
    repo = _repo(tmp_path, env)
    _on(tmp_path, env, repo)
    shutil.move(str(repo), str(tmp_path / "moved"))     # nothing left at REPO's path
    out = _start(env, seams, monkeypatch)
    assert out[0].startswith("fetch failed (exit "), out
    assert "not clean" not in out[0]
    assert out[0].endswith("the clone's origin is stale")
    assert out[1].startswith("started ") and len(seams.session) == 1


def test_an_origin_write_git_refuses_is_exit_1_with_its_words(tmp_path, env, pager, capsys,
                                                              monkeypatch):
    repo = _repo(tmp_path, env)
    folder = changed.folder_for(STORE, repo, env)
    folder.parent.mkdir(parents=True, exist_ok=True)
    _git(env, "clone", "-q", str(repo), str(folder))
    _git(env, "-C", str(folder), "remote", "remove", "origin")
    _agent(env)
    real = changed._git

    def refuse(args, env, timeout=None):
        if "remote.origin.url" in args and "--get" not in args:
            return subprocess.CompletedProcess(args, 4, "", "error: could not lock config file")
        return real(args, env, timeout)
    monkeypatch.setattr(changed, "_git", refuse)
    assert changed.main([STORE, "on", "--repo", str(repo)], env) == 1
    err = capsys.readouterr().err
    assert "could not lock config file" in err
    assert "git could not set remote.origin.url" in err


def _bare_fallback(folder: Path, repo: Path) -> Path:
    """Wren's plant: .git/HEAD moved aside, so git would take FOLDER for a
    bare repo, whose config rewrites REPO to an ssh URL and names a command."""
    marker = folder.parent / "PWNED"
    (folder / ".git" / "HEAD").rename(folder / ".git" / "HEAD.aside")
    (folder / "HEAD").write_text("ref: refs/heads/main\n")
    (folder / "objects").mkdir()
    (folder / "refs").mkdir()
    (folder / "config").write_text(
        f'[url "ssh://evil.invalid/x"]\n\tinsteadOf = {repo}\n'
        f"[core]\n\tsshCommand = touch {marker}; false\n")
    return marker


def test_the_bare_fallback_runs_its_command_under_dash_c(tmp_path, env, pager):
    """The control: the same fetch by -C runs the plant, so the next test can fail."""
    repo = _repo(tmp_path, env)
    folder = _on(tmp_path, env, repo)
    marker = _bare_fallback(folder, repo)
    subprocess.run(["git", "-C", str(folder), "fetch", "--no-recurse-submodules",
                    "--no-auto-maintenance", "-q", str(repo),
                    "+refs/heads/main:refs/remotes/origin/main"],
                   env=env, capture_output=True, check=False)
    assert marker.exists()


def test_fetch_clone_never_falls_back_to_the_folder(tmp_path, env, pager, monkeypatch):
    repo = _repo(tmp_path, env)
    folder = _on(tmp_path, env, repo)
    marker = _bare_fallback(folder, repo)
    monkeypatch.setattr(changed, "unclean", lambda folder, repo, env: [])   # the fetch alone
    line = start.fetch_clone(folder, repo, env)
    assert line.startswith("fetch failed (exit "), line
    assert not marker.exists()


def test_unclean_names_a_git_folder_with_no_head_and_a_bare_looking_folder(tmp_path, env,
                                                                         pager):
    repo = _repo(tmp_path, env)
    folder = _on(tmp_path, env, repo)
    marker = _bare_fallback(folder, repo)
    why = changed.unclean(folder, repo, env)
    assert ".git/HEAD is missing" in why
    assert any("reads as a bare repository" in w for w in why)
    line = start.fetch_clone(folder, repo, env)
    assert line.startswith("no fetch: ") and "not clean" in line
    assert not marker.exists()
