"""A placed start carries `environment: inherit:` names.

A placed window runs `session start` again in its pane, and the pane's
environment is the tmux server's, not the caller's: kin's token seats came
up "Not logged in". The outer
launcher now writes each inherit value ITS environment holds to a 0600
`launches/<token>/inherit.json`, the pane's line names it with the hidden
`--inherit-file`, and the pane takes its inherit values from that file
alone.
"""

from __future__ import annotations

import glob
import json
import os
import shlex
import stat
import subprocess
from types import SimpleNamespace

import pytest
from start_support import TIMEOUT_S, at_a_terminal, clean_env, make_agents_root
from test_start_inherit import VENDOR_SEES
from test_start_run import dry_run_main

from sessiontools import start
from sessiontools.start import pane, placement
from sessiontools.start.environment import CREDENTIAL_VARS
from sessiontools.start.errors import EXIT_OK, EXIT_USAGE, LaunchError

TOKEN = "sk-ant-oat01-FAKE-placed-inherit"
NAME = "CLAUDE_CODE_OAUTH_TOKEN"
INHERIT = f"environment:\n  inherit: [{NAME}]\n"


# ---------- the line ------------------------------------------------------------

def test_the_line_names_the_inherit_file_in_the_launcher_prefix():
    assert pane.pane_argv(["--in-tmux", "scout", "--model", "opus"], None, "/s/i.json") == [
        "--inherit-file", "/s/i.json", "scout", "--model", "opus"]


def test_with_words_both_files_ride_the_prefix_and_no_word_does():
    assert pane.pane_argv(["--in-tmux", "scout", "hi", "there"], "/s/m.md", "/s/i.json") == [
        "--inherit-file", "/s/i.json", "--first-message-file", "/s/m.md",
        "--first-message-file-over", "0", "scout"]


@pytest.mark.parametrize("carried", [["--inherit-file", "/old"], ["--inherit-file=/old"]])
def test_a_new_inherit_file_replaces_a_carried_one(carried):
    assert pane.pane_argv([*carried, "scout"], None, "/new") == [
        "--inherit-file", "/new", "scout"]


def test_with_no_new_file_a_carried_one_stays():
    assert pane.pane_argv(["--inherit-file", "/old", "scout"], None) == [
        "--inherit-file", "/old", "scout"]


def test_the_flag_goes_before_a_separator():
    assert pane.pane_argv(["--in-tmux", "--", "scout"], None, "/i") == [
        "--inherit-file", "/i", "--", "scout"]


def test_the_handoff_is_taken_when_the_line_derives_with_the_inherit_file():
    entered = {pane.ENTERED_ENV: "session start --in-tmux scout",
               pane.ENTERED_DIR_ENV: "/w"}
    own = ["--inherit-file", "/i", "scout"]
    assert pane.take_handoff(dict(entered), own, None, "/i") == (["--in-tmux", "scout"], "/w")
    assert pane.take_handoff(dict(entered), own, None) is None


# ---------- the file ------------------------------------------------------------

def state(tmp_path):
    return {"SESSION_STATE_DIR": str(tmp_path / "state")}


def test_the_file_is_0600_in_a_0700_token_dir_and_reads_back(tmp_path):
    path = pane.write_inherit_file({NAME: TOKEN, "B": "two"}, "t1", state(tmp_path))
    assert path == pane.inherit_file_path("t1", state(tmp_path))
    assert path == str(tmp_path / "state" / "launches" / "t1" / "inherit.json")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode) == 0o700
    assert pane.read_inherit_file(path) == {NAME: TOKEN, "B": "two"}


def test_none_held_is_an_empty_object_not_a_missing_file(tmp_path):
    path = pane.write_inherit_file({}, "t1", state(tmp_path))
    assert pane.read_inherit_file(path) == {}


@pytest.mark.parametrize("message_first", [True, False])
def test_both_files_share_one_token_dir_in_either_order(tmp_path, message_first):
    env = state(tmp_path)
    if message_first:
        message = pane.write_message_file("hello", "t1", env)
        inherit = pane.write_inherit_file({NAME: TOKEN}, "t1", env)
    else:
        inherit = pane.write_inherit_file({NAME: TOKEN}, "t1", env)
        message = pane.write_message_file("hello", "t1", env)
    assert os.path.dirname(message) == os.path.dirname(inherit)
    assert pane.read_message_file(message) == "hello"
    pane.discard_launch_files((message, inherit))
    assert not os.path.exists(os.path.dirname(message))


def refused(path):
    with pytest.raises(LaunchError) as caught:
        pane.read_inherit_file(str(path))
    assert caught.value.code == EXIT_USAGE
    assert TOKEN not in str(caught.value)
    assert str(caught.value).startswith(f"--inherit-file {path}: ")
    return str(caught.value)


def private(path, text):
    path.write_text(text)
    path.chmod(0o600)
    return path


def test_a_missing_file_refuses_and_never_falls_back(tmp_path):
    assert "the inherit values are gone" in refused(tmp_path / "gone.json")


def test_a_file_open_to_group_refuses(tmp_path):
    path = private(tmp_path / "i.json", json.dumps({NAME: TOKEN}))
    path.chmod(0o640)
    assert "it must be 0600" in refused(path)


def test_a_symlink_refuses(tmp_path):
    target = private(tmp_path / "real.json", json.dumps({NAME: TOKEN}))
    link = tmp_path / "link.json"
    link.symlink_to(target)
    assert "not a regular file" in refused(link)


@pytest.mark.parametrize("text", ["[]", "not json", json.dumps({NAME: 1}), '"x"'])
def test_anything_but_an_object_of_strings_refuses(tmp_path, text):
    assert "not a JSON object" in refused(private(tmp_path / "i.json", text))


# ---------- the outer launcher ------------------------------------------------------

def outer(tmp_path, monkeypatch, *argv, front_matter=INHERIT, held=True):
    """`start.main(ARGV)` as the outer launcher, its environment holding
    TOKEN when HELD; place_pane recorded, never run."""
    st = tmp_path / "state"
    monkeypatch.setenv("AGENTS_DIR", make_agents_root(tmp_path, front_matter=front_matter))
    monkeypatch.setenv("SESSIONS_DIR", str(tmp_path / "agents" / "sessions"))
    monkeypatch.setenv("SESSION_STATE_DIR", str(st))
    monkeypatch.setenv("TMUX", "/x,1,2")
    for name in CREDENTIAL_VARS:
        monkeypatch.delenv(name, raising=False)
    if held:
        monkeypatch.setenv(NAME, TOKEN)
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    monkeypatch.chdir(work)
    monkeypatch.setenv("PWD", str(work))
    calls = []

    def recorded(line, cwd, session, window, token, switch, handoff, **kw):
        calls.append(SimpleNamespace(line=line, token=token, handoff=dict(handoff), kw=kw))
        return placement.TmuxPlacement(session, window, "@7", False, "%9", 4242)

    monkeypatch.setattr(start, "place_pane", recorded)
    code = start.main(list(argv))
    return code, (calls[0] if calls else None), st


def test_the_outer_launcher_writes_what_it_holds_and_the_line_names_it(
        tmp_path, monkeypatch, capsys):
    code, call, st = outer(tmp_path, monkeypatch, "--in-tmux", "--no-switch", "scout", "hi")
    assert code == EXIT_OK, capsys.readouterr().err
    path = st / "launches" / call.token / "inherit.json"
    assert call.kw["inherit_file"] == str(path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text()) == {NAME: TOKEN}
    assert shlex.split(call.line)[2:4] == ["--inherit-file", str(path)]
    assert TOKEN not in call.line
    assert TOKEN not in " ".join(call.handoff.values())
    assert TOKEN not in capsys.readouterr().out


def test_an_outer_launcher_holding_none_writes_an_empty_object(tmp_path, monkeypatch):
    code, call, st = outer(tmp_path, monkeypatch, "--in-tmux", "scout", held=False)
    assert code == EXIT_OK
    assert json.loads((st / "launches" / call.token / "inherit.json").read_text()) == {}


def test_an_agent_with_no_inherit_gets_no_file_and_no_flag(tmp_path, monkeypatch):
    code, call, st = outer(tmp_path, monkeypatch, "--in-tmux", "scout",
                           front_matter="claude:\n  effort: high\n")
    assert code == EXIT_OK
    assert "--inherit-file" not in call.line and "inherit_file" not in call.kw
    assert not (st / "launches").exists()


def test_the_dry_run_shows_the_flag_and_writes_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SESSION_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv(NAME, TOKEN)
    assert dry_run_main(tmp_path, monkeypatch, "--tmux-target", "gold:win", "scout",
                        front_matter=INHERIT) == EXIT_OK
    out = capsys.readouterr().out
    line = next(row for row in out.splitlines() if row.startswith("pane:"))
    assert "session start --inherit-file " in line
    assert "/launches/<token>/inherit.json" in line and line.endswith(" scout")
    assert TOKEN not in out
    assert not (tmp_path / "state" / "launches").exists()


# ---------- the pane: the finding's own test ------------------------------------------

def pane_launch(tmp_path, values, pane_env=None, path=None):
    """The pane's `session start --inherit-file F scout`, as a subprocess
    whose environment (tmux's) holds no credential unless PANE_ENV says so,
    against a stub claude that writes what it got."""
    record, bin_dir = tmp_path / "record", tmp_path / "vbin"
    record.mkdir()
    bin_dir.mkdir()
    (bin_dir / "claude").write_text(VENDOR_SEES % {"dir": record})
    (bin_dir / "claude").chmod(0o755)
    root = make_agents_root(tmp_path, front_matter=INHERIT)
    (tmp_path / "work").mkdir()
    if path is None:
        path = pane.write_inherit_file(values, "t1", state(tmp_path))
    env = clean_env(AGENTS_DIR=root, SESSIONS_DIR=os.path.join(root, "sessions"),
                    PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    for name in CREDENTIAL_VARS:
        env.pop(name, None)
    env.update(pane_env or {})
    result = subprocess.run(at_a_terminal("--inherit-file", str(path), "scout"),
                            capture_output=True, text=True, timeout=TIMEOUT_S,
                            cwd=str(tmp_path / "work"), env=env, check=False)
    return result, record, root


@pytest.mark.needs_host
def test_the_pane_carries_a_name_set_only_in_the_caller(tmp_path):
    result, record, root = pane_launch(tmp_path, {NAME: TOKEN})
    assert result.returncode == 0, result.stderr
    assert (record / "token").read_text() == TOKEN
    assert TOKEN not in (record / "argv").read_text()
    assert f"inherit: {NAME} carried" in result.stdout
    [env_file] = glob.glob(os.path.join(root, "sessions", "*", "launch", "env"))
    with open(env_file) as handle:
        recorded = handle.read()
    assert TOKEN not in recorded
    assert f"{NAME}={'*' * len(TOKEN)}" in recorded.splitlines()


@pytest.mark.needs_host
def test_the_file_wins_over_what_tmux_holds(tmp_path):
    result, record, _root = pane_launch(tmp_path, {NAME: TOKEN}, {NAME: "stale-tmux-value"})
    assert result.returncode == 0, result.stderr
    assert (record / "token").read_text() == TOKEN


@pytest.mark.needs_host
def test_a_caller_that_held_none_carries_none_whatever_tmux_holds(tmp_path):
    result, record, _root = pane_launch(tmp_path, {}, {NAME: "stale-tmux-value"})
    assert result.returncode == 0, result.stderr
    assert (record / "token").read_text() == "UNSET"


@pytest.mark.needs_host
def test_a_missing_inherit_file_refuses_the_pane(tmp_path):
    result, record, _root = pane_launch(tmp_path, {}, path=tmp_path / "gone.json")
    assert result.returncode == EXIT_USAGE
    assert "--inherit-file" in result.stderr and "gone" in result.stderr
    assert not (record / "token").exists(), "the vendor ran"
