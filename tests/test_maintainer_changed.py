"""`session maintainer changed STORE on|off` and `trust.trusted`.

HOME, the state dir and every folder are under tmp_path. `run_pager` and
`reap_now` are fakes that log their calls; `seat_status.live_seat` is a
fake too. The repository is a real, hermetic git repo (tests/git_support),
and the folder `on` makes for a repo is a real clone under the agent home.
"""

from __future__ import annotations

import fnmatch
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from git_support import HOOKS_OFF, hermetic_env

from sessiontools import settings
from sessiontools.maintainer import changed, fence, install, seat_status, trust

STORE = "foobar"
SEAT = "foobar+maintainer"
FOUR = """\
---
name: maintainer
settings:
  session.maintainer.start_min: 10
  session.maintainer.answer_min: 30
  session.idle.nudge_min: 40
  session.idle.close_min: 120
---
body
"""


# ---------- the world ----------------------------------------------------------

@pytest.fixture
def env(tmp_path) -> dict[str, str]:
    e = hermetic_env(os.environ)
    e.pop("CLAUDE_CONFIG_DIR", None)
    e["HOME"] = str(tmp_path / "home")
    e["SESSION_STATE_DIR"] = str(tmp_path / "state")
    (tmp_path / "home").mkdir()
    return e


@pytest.fixture
def pager(monkeypatch):
    """The fake pager: logs each argv; `codes` maps a verb to its exit."""
    log = SimpleNamespace(calls=[], codes={}, text="")

    def fake(args, env=None):
        log.calls.append(list(args))
        code = log.codes.get(args[1], 0)
        return code, (log.text if code else "")
    monkeypatch.setattr(changed, "run_pager", fake)
    return log


@pytest.fixture
def git_log(monkeypatch):
    """Every git argv the product runs, through to the real git."""
    calls: list[list[str]] = []
    real = changed._git

    def logged(args, env):
        calls.append(list(args))
        return real(args, env)
    monkeypatch.setattr(changed, "_git", logged)
    return calls


def _git(env, *args) -> str:
    done = subprocess.run(["git", *HOOKS_OFF, *args], check=True, capture_output=True,
                          text=True, env=env)
    return done.stdout.strip()


def _repo(tmp_path, env, name: str = "foobar") -> Path:
    repo = tmp_path / "git" / name
    repo.mkdir(parents=True)
    _git(env, "-C", str(repo), "init", "-q", "-b", "main")
    (repo / "README").write_text("hi\n")
    _git(env, "-C", str(repo), "add", "README")
    _git(env, "-C", str(repo), "commit", "-q", "-m", "one")
    return repo


def _agent(env, text=FOUR) -> Path:
    path = settings.agent_config("maintainer", env)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _trust(env, *folders: Path) -> None:
    projects = {str(f): {"hasTrustDialogAccepted": True} for f in folders}
    (Path(env["HOME"]) / ".claude.json").write_text(json.dumps({"projects": projects}))


def _home(env) -> Path:
    """The seat's folder: under the agent home, a repo or none."""
    return settings.agent_home("maintainer", env) / STORE


def _on_calls(store=STORE) -> list[list[str]]:
    return [["rule", "add", r, "--seat", "--for", f"{store}+maintainer"]
            for r in changed.rules(store)]


# ---------- rules --------------------------------------------------------------

def test_rules_are_the_six_lines_in_order():
    assert changed.rules("foobar") == [
        "ride atom-type:ask from:foobar+maintainer@*",
        "wake atom-type:ask askee:foobar",
        "wake atom-type:ask askee:foobar+maintainer",
        "ride atom-type:ask askee:*",
        "wake atom-type:ask to:foobar@*",
        "wake atom-type:ask to:foobar+ask@*",
    ]


def test_an_ask_to_store_plus_ask_wakes_by_the_sixth_rule_not_the_fifth():
    """atom sends an ask with no askee To STORE+ask; the pager matches a
    `to:` glob with fnmatchcase (`*` and `?` only)."""
    to = "sell+ask@hub.example.ts.net"
    globs = [r.split("to:", 1)[1] for r in changed.rules("sell") if " to:" in r]
    assert globs == ["sell@*", "sell+ask@*"]
    assert not fnmatch.fnmatchcase(to, globs[0])
    assert fnmatch.fnmatchcase(to, globs[1])


# ---------- on -----------------------------------------------------------------

def test_on_with_a_repo_sets_the_seat_up(tmp_path, env, pager, capsys):
    repo = _repo(tmp_path, env)
    _agent(env)
    _trust(env, repo, _home(env))
    assert changed.main([STORE, "on", "--repo", str(repo)], env) == 0
    assert pager.calls == _on_calls()

    folder = _home(env)
    assert (folder / ".git").is_dir()                        # a clone, its own git
    assert _git(env, "-C", str(repo), "worktree", "list", "--porcelain").count("worktree ") == 1
    assert ".scratch/" in (folder / ".git" / "info" / "exclude").read_text().splitlines()
    assert _git(env, "-C", str(folder), "rev-parse", "HEAD") == \
        _git(env, "-C", str(repo), "rev-parse", "HEAD")

    record = changed.read_record(STORE, env)
    assert changed.record_path(STORE, env) == tmp_path / "state" / "maintainer" / "foobar.json"
    assert {k: record[k] for k in ("store", "folder", "repo", "agent")} == {
        "store": STORE, "folder": str(folder), "repo": str(repo), "agent": "maintainer"}
    assert record["at"][-6] in "+-" and record["at"][-3] == ":"   # an offset
    assert capsys.readouterr().out.splitlines() == [
        "DONE times", "did rules", "did folder", "did fence", "did record",
        "DONE start file", "DONE trust"]


def test_on_with_no_repo_makes_the_folder_under_the_agent_home(tmp_path, env, pager, capsys):
    _agent(env)
    folder = settings.agent_home("maintainer", env) / STORE
    _trust(env, folder)
    assert changed.main([STORE, "on"], env) == 0
    assert folder.is_dir()
    assert str(folder).startswith(env["HOME"])
    assert not (folder / ".git").exists()
    assert changed.read_record(STORE, env)["repo"] is None


# ---------- the fence ----------------------------------------------------------

def test_on_writes_the_stores_fence_with_its_folder_in_it(tmp_path, env, pager):
    _set_up(tmp_path, env)
    folder = _home(env)
    path = fence.path(STORE, env)
    assert path == tmp_path / "state" / "maintainer-fence" / "foobar.json"
    data = fence.read(STORE, env, folder)                # a fence: read takes it
    assert str(folder) in data["sandbox"]["filesystem"]["allowRead"]


def test_on_writes_nothing_in_the_folder_and_no_exclude_line(tmp_path, env, pager):
    repo, _ = _set_up(tmp_path, env)
    folder = _home(env)
    assert not (folder / ".claude").exists()
    exclude = repo / ".git" / "info" / "exclude"
    assert not exclude.exists() or "settings.local" not in exclude.read_text()
    assert _git(env, "-C", str(folder), "status", "--porcelain") == ""
    (folder / ".scratch").mkdir()                        # .scratch/ is excluded
    (folder / ".scratch" / "x").write_text("x")
    assert _git(env, "-C", str(folder), "status", "--porcelain") == ""


def test_on_leaves_a_settings_local_an_older_on_wrote(tmp_path, env, pager):
    _agent(env)
    folder = settings.agent_home("maintainer", env) / STORE
    (folder / ".claude").mkdir(parents=True)
    old = folder / ".claude" / "settings.local.json"
    old.write_text('{"skipDangerousModePermissionPrompt": true}')
    _trust(env, folder)
    assert changed.main([STORE, "on"], env) == 0
    assert old.read_text() == '{"skipDangerousModePermissionPrompt": true}'


def test_a_rerun_of_on_says_done_fence(tmp_path, env, pager, capsys):
    _set_up(tmp_path, env)
    before = fence.path(STORE, env).read_bytes()
    out = _on_again(env, capsys)
    assert "DONE fence" in out and "did fence" not in out
    assert fence.path(STORE, env).read_bytes() == before


def _own_agent(env, name: str, template: dict) -> None:
    """Agent NAME in a folder of its own, with TEMPLATE as its fence.json."""
    home = settings.agent_root(env) / "config" / name
    home.mkdir(parents=True)
    (home / f"{name}.md").write_text(FOUR.replace("name: maintainer", f"name: {name}"))
    (home / fence.TEMPLATE).write_text(json.dumps(template))
    assert settings.agent_config(name, env) == home / f"{name}.md"


def _shipped() -> dict:
    return json.loads((install.FILES / "agent" / fence.TEMPLATE).read_text())


def test_a_template_with_the_sandbox_off_fails_on_at_the_fence(tmp_path, env, pager, capsys):
    bad = _shipped()
    bad["sandbox"]["enabled"] = False
    _own_agent(env, "other", bad)
    folder = settings.agent_home("maintainer", env) / STORE
    _trust(env, folder)
    assert changed.main([STORE, "on", "--agent", "other"], env) == 1
    out, err = capsys.readouterr()
    assert out.splitlines() == ["DONE times", "did rules", "did folder"]
    err = err.splitlines()
    assert "sandbox.enabled is False" in err[0]
    assert err[-1] == ("foobar: its fence could not be written; mend that, then run atom store "
                       "maintainer on foobar -- --agent other again")
    assert changed.read_record(STORE, env) is None
    assert not fence.path(STORE, env).exists()


def test_an_agent_with_a_fence_of_its_own_gets_that_one(tmp_path, env, pager):
    own = _shipped()
    own["sandbox"]["filesystem"]["allowRead"].append("{folder}/only-other")
    _own_agent(env, "other", own)
    folder = settings.agent_home("maintainer", env) / STORE
    _trust(env, folder)
    assert changed.main([STORE, "on", "--agent", "other"], env) == 0
    assert f"{folder}/only-other" in fence.read(STORE, env, folder)["sandbox"]["filesystem"][
        "allowRead"]


def test_on_refuses_a_fence_that_writes_outside_its_folder(tmp_path, env, pager, capsys):
    own = _shipped()
    own["sandbox"]["filesystem"]["allowWrite"].append("/tmp/x")
    _own_agent(env, "other", own)
    folder = settings.agent_home("maintainer", env) / STORE
    _trust(env, folder)
    assert changed.main([STORE, "on", "--agent", "other"], env) == 1
    assert not fence.path(STORE, env).exists()
    err = capsys.readouterr().err
    assert "its fence could not be written" in err


def test_on_judges_the_rendered_fence(tmp_path, env, pager, capsys, monkeypatch):
    def refuse(template, folder):
        raise fence.FenceError("rendered for X: nope")
    monkeypatch.setattr(fence, "render_checked", refuse)
    _agent(env)
    folder = settings.agent_home("maintainer", env) / STORE
    _trust(env, folder)
    assert changed.main([STORE, "on"], env) != 0
    assert not fence.path(STORE, env).exists()
    out, err = capsys.readouterr()
    assert "its fence could not be written" in out + err


def test_a_rerun_of_on_clones_once_and_keeps_the_record(tmp_path, env, pager,
                                                             git_log, capsys):
    repo = _repo(tmp_path, env)
    _agent(env)
    _trust(env, repo, _home(env))
    assert changed.main([STORE, "on", "--repo", str(repo)], env) == 0
    assert any(c[:1] == ["clone"] for c in git_log)
    before = changed.record_path(STORE, env).read_bytes()
    git_log.clear()
    capsys.readouterr()
    assert changed.main([STORE, "on", "--repo", str(repo)], env) == 0
    assert not any("clone" in c for c in git_log)
    assert changed.record_path(STORE, env).read_bytes() == before
    assert capsys.readouterr().out.splitlines() == [
        "DONE times", "did rules", "DONE folder", "DONE fence", "DONE record",
        "DONE start file", "DONE trust"]


def test_a_relative_repo_is_read_from_where_the_caller_stands(tmp_path, env, pager,
                                                              monkeypatch):
    """atom hands `--repo` on as typed. The folder and the record are named
    from it, so a relative one is made absolute first."""
    repo = _repo(tmp_path, env)
    _agent(env)
    _trust(env, repo, _home(env))
    monkeypatch.chdir(repo.parent)
    assert changed.main([STORE, "on", "--repo", "foobar"], env) == 0
    folder = _home(env)
    assert (folder / ".git").is_dir()
    record = changed.read_record(STORE, env)
    assert record["repo"] == str(repo) and record["folder"] == str(folder)
    assert not (repo.parent / "foobar.worktrees").exists()
    monkeypatch.chdir(repo)
    assert changed.main([STORE, "on", "--repo", "."], env) == 0
    assert changed.read_record(STORE, env) == record


def test_a_folder_that_is_not_a_clone_is_exit_1(tmp_path, env, pager, capsys):
    repo = _repo(tmp_path, env)
    _agent(env)
    folder = _home(env)
    folder.mkdir(parents=True)
    (folder / "notes.txt").write_text("mine\n")
    assert changed.main([STORE, "on", "--repo", str(repo)], env) == 1
    err = capsys.readouterr().err
    assert "is not a clean clone" in err and "move it away" in err
    assert sorted(os.listdir(folder)) == ["notes.txt"]
    assert changed.read_record(STORE, env) is None


@pytest.mark.parametrize("text", [None, "---\nname: maintainer\n---\n",
                                  FOUR.replace("  session.idle.close_min: 120\n", "")])
def test_an_agent_file_without_the_four_times_is_exit_1_and_no_pager(tmp_path, env, pager,
                                                                     capsys, text):
    if text is not None:
        _agent(env, text)
    assert changed.main([STORE, "on"], env) == 1
    assert pager.calls == []
    out, err = capsys.readouterr()
    assert out == ""
    assert "run atom store maintainer on foobar again" in err.splitlines()[-1]
    if text is not None and "nudge" in text:
        assert "session.idle.close_min" in err
    assert not (settings.agent_home("maintainer", env) / STORE).exists()


def test_a_pager_refusal_is_exit_1_with_its_text(tmp_path, env, pager, capsys):
    _agent(env)
    pager.codes["add"] = 2
    pager.text = "pager: rule: bad rule\n"
    assert changed.main([STORE, "on"], env) == 1
    assert len(pager.calls) == 1
    err = capsys.readouterr().err.splitlines()
    assert err[0] == "pager: rule: bad rule"
    assert "exit 2" in err[-1] and err[-1].endswith("run atom store maintainer on foobar again")
    assert not (settings.agent_home("maintainer", env) / STORE).exists()


_PARTS_1_TO_6 = [
    "DONE times", "did rules", "did folder", "did fence", "did record",
    "DONE start file"]


def test_an_untrusted_folder_is_no_failure_and_ends_later_trust(tmp_path, env, pager, capsys):
    repo = _repo(tmp_path, env)
    _agent(env)
    folder = _home(env)
    assert changed.main([STORE, "on", "--repo", str(repo)], env) == 0
    out, err = capsys.readouterr()
    assert err == ""
    assert out.splitlines() == _PARTS_1_TO_6 + [
        f"LATER trust: Claude Code trusts {folder} at its seat's first start"]
    assert fence.path(STORE, env).is_file()
    assert changed.read_record(STORE, env) is not None


def test_an_untrusted_folder_with_a_space_is_named_whole_in_the_later_line(
        tmp_path, env, pager, capsys):
    repo = _repo(tmp_path, env, "foo bar")
    _agent(env)
    folder = _home(env)
    assert changed.main([STORE, "on", "--repo", str(repo)], env) == 0
    out, err = capsys.readouterr()
    assert err == ""
    assert out.splitlines()[-1] == (
        f"LATER trust: Claude Code trusts {folder} at its seat's first start")


def test_changed_source_no_longer_tells_the_hand_to_trust():
    text = Path(changed.__file__).read_text(encoding="utf-8")
    assert "does not trust" not in text
    assert "Launch once by hand" not in text


# ---------- where the clone starts ---------------------------------------------

def test_the_clone_starts_at_the_repos_head(tmp_path, env, pager):
    """The clone checks out REPO's branch; the starter fetches it fresh."""
    repo = _repo(tmp_path, env)
    _agent(env)
    _trust(env, repo, _home(env))
    assert changed.main([STORE, "on", "--repo", str(repo)], env) == 0
    assert _git(env, "-C", str(_home(env)), "rev-parse", "HEAD") == \
        _git(env, "-C", str(repo), "rev-parse", "HEAD")


# ---------- the record is the memory -------------------------------------------

def test_a_plain_rerun_keeps_the_records_repo_and_folder(tmp_path, env, pager, capsys):
    """The fault as it was measured, in three steps. atom hands on only what
    followed `--`, so the rerun the trust line asks for may come with no
    `--repo`: the seat stays in its repository, and the line itself says
    the whole command."""
    repo = _repo(tmp_path, env)
    _agent(env)
    folder = _home(env)
    home = settings.agent_home("maintainer", env) / STORE
    assert changed.main([STORE, "on", "--repo", str(repo)], env) == 0     # not trusted: no failure
    before = changed.record_path(STORE, env).read_bytes()
    assert capsys.readouterr().err == ""

    assert changed.main([STORE, "on"], env) == 0                          # run as a bare line
    out, err = capsys.readouterr()
    assert err == ""                                     # the same folder
    assert out.splitlines() == [
        "DONE times", "did rules", "DONE folder", "DONE fence", "DONE record",
        "DONE start file", f"LATER trust: Claude Code trusts {folder} at its seat's first start"]
    assert changed.record_path(STORE, env).read_bytes() == before
    assert (home / ".git").is_dir()                      # the one folder, the clone
    settings.agent_config("maintainer", env).unlink()   # a bare rerun that fails names the
    assert changed.main([STORE, "on"], env) == 1         # record's repo in its whole command
    last = capsys.readouterr().err.splitlines()[-1]
    assert last.endswith(f"run atom store maintainer on foobar -- --repo {repo} again"), last
    _agent(env)                                          # the agent file back

    _trust(env, repo, _home(env))
    assert changed.main([STORE, "on"], env) == 0
    assert changed.record_path(STORE, env).read_bytes() == before
    assert changed.read_record(STORE, env)["folder"] == str(folder)


def _fail_times(tmp_path, env, pager, repo):
    settings.agent_config("maintainer", env).unlink()


def _fail_rules(tmp_path, env, pager, repo):
    pager.codes["add"] = 2


def _fail_folder(tmp_path, env, pager, repo):
    _home(env).mkdir(parents=True)
    (_home(env) / "notes.txt").write_text("mine\n")


def _fail_not_a_repository(tmp_path, env, pager, repo):
    shutil.move(str(repo / ".git"), str(tmp_path / "moved.git"))


def _fail_fence(tmp_path, env, pager, repo):
    flat = settings.agent_config("maintainer", env)
    home = flat.parent / "maintainer"                    # the agent in a folder of its own
    home.mkdir()
    shutil.move(str(flat), str(home / "maintainer.md"))
    (home / fence.TEMPLATE).write_text("[1, 2]")


def _fail_record(tmp_path, env, pager, repo):
    path = changed.record_path(STORE, env)
    path.parent.mkdir(parents=True)
    path.write_text("not json {")


@pytest.mark.parametrize("breaks", [_fail_times, _fail_rules, _fail_folder,
                                    _fail_not_a_repository, _fail_fence, _fail_record],
                         ids=lambda f: f.__name__[6:])
def test_every_failure_of_on_given_a_repo_says_the_whole_command(tmp_path, env, pager,
                                                                 capsys, breaks):
    """A paste of the last line must be right before a record exists too."""
    repo = _repo(tmp_path, env)
    _agent(env)
    breaks(tmp_path, env, pager, repo)
    capsys.readouterr()
    assert changed.main([STORE, "on", "--repo", str(repo)], env) == 1
    last = capsys.readouterr().err.splitlines()[-1]
    assert f"then run atom store maintainer on foobar -- --repo {repo} again" in last


def test_command_is_atoms_whole_line_as_a_shell_takes_it(tmp_path):
    assert changed.command(STORE, "on") == "atom store maintainer on foobar"
    assert changed.command(STORE, "off") == "atom store maintainer off foobar"
    assert changed.command(STORE, "on", Path("/r/foobar")) == \
        "atom store maintainer on foobar -- --repo /r/foobar"
    assert changed.command(STORE, "on", None, "other") == \
        "atom store maintainer on foobar -- --agent other"
    assert changed.command(STORE, "on", Path("/r/my repo"), "other") == \
        "atom store maintainer on foobar -- --repo '/r/my repo' --agent other"


def _set_up(tmp_path, env, *extra) -> tuple[Path, bytes]:
    """A store set up in a repository and trusted; (its repo, its record)."""
    repo = _repo(tmp_path, env)
    _agent(env)
    _trust(env, repo, _home(env))
    assert changed.main([STORE, "on", "--repo", str(repo), *extra], env) == 0
    return repo, changed.record_path(STORE, env).read_bytes()


def test_a_repo_that_differs_from_the_record_is_exit_1_and_nothing_moves(tmp_path, env, pager,
                                                                         capsys):
    repo, before = _set_up(tmp_path, env)
    other = tmp_path / "git" / "other"
    shutil.copytree(repo, other)
    pager.calls.clear()
    capsys.readouterr()
    assert changed.main([STORE, "on", "--repo", str(other)], env) == 1
    out, err = capsys.readouterr()
    folder = _home(env)
    assert out == "" and pager.calls == []
    assert err == (f"foobar: its seat is set up in {folder}, a clone of {repo}; --repo "
                   f"{other} would move it. Nothing is changed. To move it: atom store maintainer "
                   f"off foobar, then atom store maintainer on foobar -- --repo {other}\n")
    assert changed.record_path(STORE, env).read_bytes() == before
    assert _git(env, "-C", str(folder), "config", "remote.origin.url") == str(repo)


def test_the_records_own_repo_by_another_spelling_is_the_same_repo(tmp_path, env, pager):
    repo, before = _set_up(tmp_path, env)
    link = tmp_path / "link"
    link.symlink_to(repo)
    assert changed.main([STORE, "on", "--repo", str(link)], env) == 0
    assert changed.record_path(STORE, env).read_bytes() == before
    assert not (tmp_path / "link.worktrees").exists()


def test_a_repo_for_a_seat_set_up_with_none_is_taken_and_keeps_the_folder(
        tmp_path, env, pager, capsys):
    """A record with no repo takes a given --repo: the empty folder becomes
    its clone, and the folder, agent and at stay."""
    _agent(env)
    home = settings.agent_home("maintainer", env) / STORE
    _trust(env, home)
    assert changed.main([STORE, "on"], env) == 0
    before = changed.read_record(STORE, env)
    repo = _repo(tmp_path, env)
    capsys.readouterr()
    assert changed.main([STORE, "on", "--repo", str(repo)], env) == 0
    after = changed.read_record(STORE, env)
    assert after == {**before, "repo": str(repo)}
    assert (home / ".git").is_dir()
    assert not (tmp_path / "git" / "foobar.worktrees").exists()


def test_an_agent_that_differs_from_the_record_is_exit_1(tmp_path, env, pager, capsys):
    repo, before = _set_up(tmp_path, env)
    pager.calls.clear()
    capsys.readouterr()
    assert changed.main([STORE, "on", "--agent", "other"], env) == 1
    out, err = capsys.readouterr()
    assert out == "" and pager.calls == []
    assert "for agent maintainer; --agent other would change it. Nothing is changed." in err
    assert err.endswith("To change it: atom store maintainer off foobar, then atom store maintainer on "
                        f"foobar -- --repo {repo} --agent other\n")
    assert changed.record_path(STORE, env).read_bytes() == before
    assert changed.main([STORE, "on", "--agent", "maintainer"], env) == 0   # the record's own


def test_a_plain_rerun_keeps_the_records_agent_and_names_it(tmp_path, env, pager, capsys):
    """An agent that is not the default is in the record, and in the line."""
    repo = _repo(tmp_path, env)
    path = settings.agent_config("other", env)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(FOUR.replace("name: maintainer", "name: other"))
    assert changed.main([STORE, "on", "--repo", str(repo), "--agent", "other"], env) == 0
    before = changed.record_path(STORE, env).read_bytes()
    assert changed.read_record(STORE, env)["agent"] == "other"
    assert capsys.readouterr().err == ""
    assert changed.main([STORE, "on"], env) == 0          # no `maintainer` agent file is read
    out, err = capsys.readouterr()
    assert out.splitlines()[0] == "DONE times" and err == ""
    assert changed.record_path(STORE, env).read_bytes() == before
    path.unlink()                                         # a failing bare rerun names the agent
    assert changed.main([STORE, "on"], env) == 1
    last = capsys.readouterr().err.splitlines()[-1]
    assert last.endswith(f"run atom store maintainer on foobar -- --repo {repo} --agent other again"), last


@pytest.mark.parametrize("text", ["not json {", "[1, 2]", ""])
def test_a_broken_record_is_exit_1_untouched_and_never_read_as_none(tmp_path, env, pager,
                                                                    capsys, text):
    """Read as none, a plain `on` would set the seat up under the agent home."""
    _agent(env)
    path = changed.record_path(STORE, env)
    path.parent.mkdir(parents=True)
    path.write_text(text)
    assert changed.main([STORE, "on"], env) == 1
    out, err = capsys.readouterr()
    assert out == "" and pager.calls == []
    assert err.startswith(f"foobar: its record {path} cannot be read (")
    assert err.endswith("mend it or move it away, then run atom store maintainer on foobar again\n")
    assert path.read_text() == text
    assert not (settings.agent_home("maintainer", env) / STORE).exists()
    assert changed.read_record(STORE, env) is None        # the lenient reader, for off


def test_a_dangling_link_at_the_records_path_is_a_broken_record(tmp_path, env, pager, capsys):
    """Read as no record, a plain `on` would set the seat up under the agent home."""
    _agent(env)
    path = changed.record_path(STORE, env)
    path.parent.mkdir(parents=True)
    path.symlink_to(tmp_path / "nowhere")
    assert changed.main([STORE, "on"], env) == 1
    out, err = capsys.readouterr()
    assert out == "" and pager.calls == []
    assert err.startswith(f"foobar: its record {path} cannot be read (")
    assert path.is_symlink()
    assert not (settings.agent_home("maintainer", env) / STORE).exists()


@pytest.mark.parametrize("key, value", [("repo", 7), ("folder", ["/x"]), ("agent", True),
                                        ("repo", {"path": "/x"})])
def test_a_record_value_that_is_not_text_is_a_broken_record(tmp_path, env, pager, capsys,
                                                            key, value):
    """Read as none, a number for `repo` was "no repository", and the next
    `on` wrote `repo: null` over it."""
    _repo_path, record = _set_up(tmp_path, env)
    pager.calls.clear()
    capsys.readouterr()
    path = changed.record_path(STORE, env)
    text = json.dumps({**json.loads(record), key: value})
    path.write_text(text)
    assert changed.main([STORE, "on"], env) == 1
    out, err = capsys.readouterr()
    assert out == "" and pager.calls == []
    assert err == (f"foobar: its record {path} cannot be read (its {key} is not text); mend "
                   "it or move it away, then run atom store maintainer on foobar again\n")
    assert path.read_text() == text
    assert changed.read_record(STORE, env) is None


@pytest.mark.parametrize("under, why", [
    ("", "it is the home folder or above it"),
    (".ssh/store", "it reaches ~/.ssh, which the deny list keeps"),
    ("work/s*", "a pattern character in it would open more than the folder")])
def test_a_record_whose_folder_cannot_be_fenced_is_exit_1_and_nothing_is_made(
        tmp_path, env, pager, capsys, monkeypatch, under, why):
    """The home itself, under a secret, or a pattern: refused before the first part."""
    monkeypatch.setenv("HOME", env["HOME"])
    _agent(env)
    folder = Path(env["HOME"]) / under if under else Path(env["HOME"])
    _trust(env, folder)
    path = changed.record_path(STORE, env)
    path.parent.mkdir(parents=True)
    text = json.dumps({"store": STORE, "folder": str(folder), "repo": None,
                       "agent": "maintainer", "at": "2026-12-06T21:00:00+11:00"})
    path.write_text(text)
    before = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*"))
    assert changed.main([STORE, "on"], env) == 1
    out, err = capsys.readouterr()
    assert out == "" and pager.calls == []
    assert err == f"foobar: {folder} cannot be a fence's folder: {why}. Nothing is changed.\n"
    assert path.read_text() == text
    assert not fence.path(STORE, env).exists()
    assert not (settings.agent_home("maintainer", env) / STORE).exists()
    if under:
        assert not folder.exists()
        assert not folder.parent.exists()               # ~/.ssh, ~/work: nothing made
    assert sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*")) == before


def test_a_record_with_no_repository_is_read(tmp_path, env, pager):
    """`repo: null` is what `on` writes for a seat with no repository."""
    _agent(env)
    folder = settings.agent_home("maintainer", env) / STORE
    _trust(env, folder)
    assert changed.main([STORE, "on"], env) == 0
    assert json.loads(changed.record_path(STORE, env).read_text())["repo"] is None
    assert changed.main([STORE, "on"], env) == 0


def test_off_then_a_new_repo_is_how_a_seat_moves(tmp_path, env, pager, seats):
    repo, _ = _set_up(tmp_path, env)
    other = tmp_path / "git" / "other"
    shutil.copytree(repo, other)
    _trust(env, repo, other)
    assert changed.main([STORE, "off"], env) == 0
    assert changed.main([STORE, "on", "--repo", str(other)], env) == 0
    record = changed.read_record(STORE, env)
    assert record["repo"] == str(other)
    assert record["folder"] == str(_home(env))


# ---------- trusted ------------------------------------------------------------

def test_trusted_by_the_folders_own_entry(tmp_path, env):
    folder = tmp_path / "f"
    folder.mkdir()
    assert not trust.trusted(folder, env)
    _trust(env, folder)
    assert trust.trusted(folder, env)


def test_trusted_by_the_main_repositorys_entry(tmp_path, env):
    repo = _repo(tmp_path, env)
    wt = tmp_path / "wt"
    _git(env, "-C", str(repo), "worktree", "add", "-q", "--detach", str(wt), "HEAD")
    _trust(env, tmp_path / "elsewhere")
    assert not trust.trusted(wt, env)
    _trust(env, repo, _home(env))
    assert trust.trusted(wt, env)


def test_a_false_entry_is_not_trusted(tmp_path, env):
    folder = tmp_path / "f"
    folder.mkdir()
    (Path(env["HOME"]) / ".claude.json").write_text(
        json.dumps({"projects": {str(folder): {"hasTrustDialogAccepted": "yes"}}}))
    assert not trust.trusted(folder, env)


@pytest.mark.parametrize("text", [None, "not json {", "[1]"])
def test_no_file_or_a_bad_one_is_not_trusted(tmp_path, env, text):
    folder = tmp_path / "f"
    folder.mkdir()
    config = Path(env["HOME"]) / ".claude.json"
    if text is not None:
        config.write_text(text)
    assert not trust.trusted(folder, env)
    if text is not None:
        assert config.read_text() == text


# ---------- off ----------------------------------------------------------------

def _record(env) -> Path:
    path = changed.record_path(STORE, env)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"store": "foobar"}\n')
    return path


@pytest.fixture
def seats(monkeypatch):
    """live_seat answers from `rows`, one per call; reap_now is logged."""
    world = SimpleNamespace(rows=[], reaped=[], text="")

    def live(store, env=None):
        assert store == STORE
        return world.rows.pop(0) if world.rows else None

    def reap(short, env=None):
        world.reaped.append(short)
        return 0, world.text
    monkeypatch.setattr(seat_status, "live_seat", live)
    monkeypatch.setattr(changed, "reap_now", reap)
    return world


@pytest.mark.parametrize("code", [0, 3])
def test_off_removes_the_rules_and_the_record(tmp_path, env, pager, seats, capsys, code):
    pager.codes["remove"] = code
    path = _record(env)
    assert changed.main([STORE, "off"], env) == 0
    assert pager.calls == [["rule", "remove", r, "--seat", "--for", SEAT]
                           for r in changed.rules(STORE)]
    assert not path.exists()
    assert seats.reaped == []
    assert capsys.readouterr().out.splitlines() == [
        "did rules", "DONE seat", "did record", "DONE fence", "DONE start file"]


def test_off_removes_the_fence_and_a_second_off_says_done(tmp_path, env, pager, seats,
                                                          capsys):
    _set_up(tmp_path, env)
    assert fence.path(STORE, env).is_file()
    capsys.readouterr()
    assert changed.main([STORE, "off"], env) == 0
    assert not fence.path(STORE, env).exists()
    assert capsys.readouterr().out.splitlines() == [
        "did rules", "DONE seat", "did record", "did fence", "DONE start file"]
    assert changed.main([STORE, "off"], env) == 0
    assert "DONE fence" in capsys.readouterr().out.splitlines()


def test_off_refused_by_pager_is_exit_1(tmp_path, env, pager, seats, capsys):
    pager.codes["remove"] = 2
    pager.text = "pager: broken\n"
    path = _record(env)
    assert changed.main([STORE, "off"], env) == 1
    assert path.exists()
    assert capsys.readouterr().err.splitlines()[0] == "pager: broken"


def test_off_closes_a_live_seat(tmp_path, env, pager, seats):
    seats.rows = [SimpleNamespace(short="3f2a9c1b")]
    path = _record(env)
    assert changed.main([STORE, "off"], env) == 0
    assert seats.reaped == ["3f2a9c1b"]
    assert not path.exists()


def test_off_with_a_seat_reap_keeps_is_exit_1_and_the_record_stays(tmp_path, env, pager,
                                                                     seats, capsys):
    seats.rows = [SimpleNamespace(short="3f2a9c1b"), SimpleNamespace(short="3f2a9c1b")]
    seats.text = "kept 3f2a9c1b: unsaved work\n"
    path = _record(env)
    assert changed.main([STORE, "off"], env) == 1
    assert seats.reaped == ["3f2a9c1b"]
    assert path.exists()
    assert capsys.readouterr().err.splitlines() == [
        "kept 3f2a9c1b: unsaved work",
        ("foobar: its seat 3f2a9c1b is kept (unsaved work or a running job); the idle close "
         "will take it, or mend it and run atom store maintainer off foobar again")]


def test_a_rerun_of_off_with_nothing_left_is_exit_0(tmp_path, env, pager, seats):
    assert changed.main([STORE, "off"], env) == 0
    assert changed.main([STORE, "off"], env) == 0


# ---------- the start file -----------------------------------------------------

@pytest.fixture
def windows(monkeypatch):
    """start.window_dead and start.close_window, logged; `dead` and `closes`
    are their answers. A call no test expects fails it."""
    from sessiontools.maintainer import start
    log = SimpleNamespace(dead=None, closes=None, asked=[], closed=[])

    def dead(window, env):
        assert log.dead is not None, f"window_dead({window!r}) was not expected"
        log.asked.append(window)
        return log.dead

    def close(window, env):
        assert log.closes is not None, f"close_window({window!r}) was not expected"
        log.closed.append(window)
        return log.closes
    monkeypatch.setattr(start, "window_dead", dead)
    monkeypatch.setattr(start, "close_window", close)
    return log


def _failed_start(env, text=None) -> Path:
    from sessiontools.maintainer import start
    path = start.start_path(STORE, env)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text if text is not None else json.dumps(
        {"at": 5, "attempt": 2, "window": "@4", "mailed": True}))
    return path


def _on_again(env, capsys) -> list[str]:
    capsys.readouterr()
    assert changed.main([STORE, "on"], env) == 0
    return capsys.readouterr().out.splitlines()


def test_on_closes_a_failed_starts_dead_window_and_removes_its_file(tmp_path, env, pager,
                                                                   windows, capsys):
    _set_up(tmp_path, env)
    path = _failed_start(env)
    windows.dead, windows.closes = True, True
    out = _on_again(env, capsys)
    assert out[-3:] == ["DONE record", "did start file (closed its dead window @4)",
                        "DONE trust"]
    assert (windows.asked, windows.closed) == (["@4"], ["@4"])
    assert not os.path.lexists(path)


@pytest.mark.parametrize("dead,closes", [(False, None), (True, False)])
def test_on_closes_no_live_window_and_removes_the_file(tmp_path, env, pager, windows, capsys,
                                                       dead, closes):
    _set_up(tmp_path, env)
    path = _failed_start(env)
    windows.dead, windows.closes = dead, closes
    out = _on_again(env, capsys)
    assert out[-2:] == ["did start file", "DONE trust"]
    assert windows.closed == ([] if closes is None else ["@4"])
    assert not os.path.lexists(path)


@pytest.mark.parametrize("text", ["not json {", json.dumps({"at": 5, "attempt": 2})])
def test_on_removes_a_start_file_it_cannot_read_or_with_no_window(tmp_path, env, pager,
                                                                 windows, capsys, text):
    _set_up(tmp_path, env)
    path = _failed_start(env, text)
    out = _on_again(env, capsys)
    assert out[-2:] == ["did start file", "DONE trust"]
    assert not os.path.lexists(path)


def test_off_removes_the_start_file_and_closes_nothing(tmp_path, env, pager, seats, windows,
                                                      capsys):
    _record(env)
    path = _failed_start(env)
    assert changed.main([STORE, "off"], env) == 0
    assert not os.path.lexists(path)
    assert capsys.readouterr().out.splitlines() == [
        "did rules", "DONE seat", "did record", "DONE fence", "did start file"]
    assert (windows.asked, windows.closed) == ([], [])


# ---------- the hook file ------------------------------------------------------

HOOK = install.FILES / "hooks" / "maintainer-changed"


def test_the_hook_file_is_executable_and_installed():
    assert stat.S_IMODE(HOOK.stat().st_mode) == 0o755
    assert "maintainer-changed" in install.HOOK_NAMES


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck is not installed")
def test_the_hook_file_passes_shellcheck():
    done = subprocess.run(["shellcheck", str(HOOK)], check=False, capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_hook_runs_session_maintainer_changed(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "argv.log"
    fake = bin_dir / "session"
    fake.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" > "{log}"\n')
    fake.chmod(0o755)
    done = subprocess.run([str(HOOK), "foobar", "on", "--repo", "R"], check=False,
                          stdin=subprocess.DEVNULL, env={"PATH": str(bin_dir)},
                          capture_output=True, text=True)
    assert done.returncode == 0
    assert log.read_text() == "maintainer changed foobar on --repo R\n"


def test_changed_is_a_sub_verb_after_privileged():
    from sessiontools.maintainer import cli
    assert list(cli.SUBS)[:3] == ["privileged", "changed", "seat-status"]
