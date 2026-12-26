"""Who started a placed seat: `start.parent`, `--parent`, `@parent` and the
maintainer starter's line. No tmux; `message address --json` is faked."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from start_support import make_agents_root, plan_for
from test_start_holders import write_sidecar
from test_start_placement import outer
from test_start_run import dry_run_main

from sessiontools import settings, start, tmux
from sessiontools.maintainer import start as maintainer
from sessiontools.start import identity, parent, placement, realm, run
from sessiontools.start.errors import EXIT_USAGE

SID = "11111111-2222-3333-4444-555555555555"


@pytest.fixture(autouse=True)
def _own_folders(tmp_path, monkeypatch):
    for variable, name in (("HOME", "home"), ("TMPDIR", "tmp")):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(variable, str(tmp_path / name))
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)


def answering(address="tess@h", code=0, stdout=None, raises=None):
    """A fake `run` for `message address --json`; `.calls` holds (argv, kwargs)."""
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        if raises is not None:
            raise raises
        said = json.dumps({"address": address}) if stdout is None else stdout
        return SimpleNamespace(returncode=code, stdout=said)
    run.calls = calls
    return run


@pytest.fixture
def recorded(tmp_path):
    """An environment whose session has the record address wren@h."""
    env = {"HOME": str(tmp_path / "home"), "SESSIONS_DIR": str(tmp_path / "sessions"),
           "CLAUDE_CODE_SESSION_ID": SID}
    path = settings.session_dir(SID, env) / "settings" / "session.json"
    assert path.is_relative_to(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"address": "wren@h"}))
    return env


def test_parent_typed_wins(recorded):
    assert parent.parent_of(" boss@h ", recorded, live_ids=lambda: {SID},
                            run=answering()) == ("boss@h", "--parent")


def test_parent_from_a_live_record(recorded):
    assert parent.parent_of(None, recorded, live_ids=lambda: {SID},
                            run=answering()) == ("wren@h", "the caller's session")


def test_a_record_not_live_is_skipped(recorded):
    run = answering()
    assert parent.parent_of(None, recorded, live_ids=lambda: {"other"},
                            run=run) == ("tess@h", "the caller's address")
    (argv, kwargs), = run.calls
    assert argv == ["message", "address", "--json"]
    assert kwargs == {"env": recorded, "capture_output": True, "text": True, "timeout": 5}


def test_live_ids_default_to_the_live_sessions(recorded, monkeypatch):
    monkeypatch.setattr(parent.claude_code, "live", lambda env: [SimpleNamespace(id=SID)])
    assert parent.parent_of(None, recorded, run=answering()) == (
        "wren@h", "the caller's session")


@pytest.mark.parametrize("text", ["not json", "[]", "{}", '{"address": 3}'])
def test_a_bad_record_has_no_address(recorded, text):
    (settings.session_dir(SID, recorded) / "settings" / "session.json").write_text(text)
    assert parent.record_address(SID, recorded) == ""


def test_a_pane_option_is_never_read(tmp_path, monkeypatch):
    def refused(*a, **k):
        pytest.fail("tmux was asked")
    monkeypatch.setattr(tmux, "run", refused)
    env = {"HOME": str(tmp_path / "home"), "TMUX": "/x,1,2", "TMUX_PANE": "%1"}
    assert parent.parent_of(None, env, run=answering()) == ("tess@h", "the caller's address")


def test_parent_none(tmp_path):
    env = {"HOME": str(tmp_path / "home")}
    assert parent.parent_of(None, env, run=answering(code=1)) == ("", "")


@pytest.mark.parametrize("run", [
    answering(code=1),
    answering(raises=subprocess.TimeoutExpired("message", 5)),
    answering(raises=FileNotFoundError("message")),
    answering(stdout="not json"),
    answering(stdout="{}"),
])
def test_caller_address_failures(run):
    assert parent.caller_address({}, run=run) == ""


def test_seat_address_env():
    run = answering("foo@h")
    env = {"CLAUDE_CODE_SESSION_ID": SID, "EMAIL": "e@h", "SESSION_SEAT": "s", "KEEP": "1",
           "CLAUDE_CODE_AGENT": "old"}
    assert parent.seat_address("foo", env, run=run) == "foo@h"
    assert run.calls[0][1]["env"] == {"CLAUDE_CODE_AGENT": "foo", "KEEP": "1"}


def test_place_hands_the_parent(tmp_path, monkeypatch, capsys):
    found = [("p@h", "--parent")]
    monkeypatch.setattr(start, "parent_of", lambda typed, environ: found[0])
    code, call, _state = outer(tmp_path, monkeypatch, "--in-tmux", "--no-switch", "scout")
    assert code == 0, capsys.readouterr().err
    assert call.handoff["SESSION_START_PARENT"] == "p@h"
    assert call.parent == "p@h"
    found[0] = ("", "")
    code, call, _state = outer(tmp_path, monkeypatch, "--in-tmux", "--no-switch", "scout")
    assert code == 0, capsys.readouterr().err
    assert "SESSION_START_PARENT" not in call.handoff
    assert call.parent == ""


@pytest.mark.parametrize("create", [True, False])
def test_sequence_sets_parent(create):
    def sequence(**kwargs):
        return placement.placement_sequence("x", "/w", "S", "seat", "TOKEN", {},
                                            create=create, **kwargs)
    marked = sequence(parent="p@h")
    option = [tmux.SEPARATOR, "set-option", "-p", "-t", "=S:ssp-TOKEN", "@parent", "p@h"]
    at = marked.index("remain-on-exit") + 2
    assert marked[at:at + len(option)] == option
    assert "@parent" not in sequence()


@pytest.mark.parametrize("lost", [False, True])
def test_place_pane_passes_the_parent_to_both_sequences(tmp_path, monkeypatch, lost):
    ran = []

    def run(arguments, socket=None, **_kwargs):
        ran.append(list(arguments))
        if lost and arguments[0] == "new-session":
            return SimpleNamespace(returncode=1, stdout="", stderr="duplicate session: S")
        return SimpleNamespace(returncode=0, stdout="@1 %2 3", stderr="")
    monkeypatch.setattr(placement._tmux, "run", run)
    monkeypatch.setattr(placement, "session_exists", lambda *a, **k: False)
    monkeypatch.setattr(placement, "run_tmux", lambda *a, **k: None)
    placement.place_pane("x", str(tmp_path), "S", "seat", "TOKEN", False, {},
                         environ={"HOME": str(tmp_path / "home")}, parent="p@h")
    placing = [a for a in ran if a[0] in ("new-session", "new-window")]
    assert [a[0] for a in placing] == (["new-session", "new-window"] if lost
                                       else ["new-session"])
    assert all("@parent" in a for a in placing)


def test_dry_run_parent_line(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(start, "window_names", lambda *_a, **_k: [])
    monkeypatch.setattr(realm, "server_tag", lambda *_a, **_k: None)   # its one read
    monkeypatch.setattr(parent, "caller_address", lambda *a, **k: "")
    assert dry_run_main(tmp_path, monkeypatch, "--tmux-target", "eng", "--parent", "p@h",
                        "scout") == 0
    lines = capsys.readouterr().out.splitlines()
    at = next(n for n, line in enumerate(lines) if line.startswith("realm:"))
    assert lines[at + 1] == "parent:   p@h  (--parent)"
    assert "--parent" not in next(line for line in lines if line.startswith("pane:"))
    assert start.main(["--dry-run", "--tmux-target", "eng", "scout"]) == 0
    assert "parent:   none" in capsys.readouterr().out.splitlines()


def test_parent_needs_a_placement(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AGENTS_DIR", make_agents_root(tmp_path))
    assert start.main(["--parent", "x", "scout"]) == EXIT_USAGE
    assert "--in-tmux, --tmux-target or --project" in capsys.readouterr().err


def test_maintainer_line_passes_parent(tmp_path):
    def line(**kwargs):
        return maintainer.line("foobar", tmp_path, "maintainer", None, [],
                               Path("/f.json"), **kwargs)
    words = line(parent="tess@h")
    at = words.index("--parent")
    assert words[at:at + 3] == ["--parent", "tess@h", "maintainer"]
    assert "--parent" not in line() and "--parent" not in line(parent=None)


# ---------- the pane's own launch records its address and parent ------------

def fake_tmux(monkeypatch, pane_parent=""):
    """Fake `sessiontools.tmux.run`; the returned list holds each call."""
    calls = []

    def tmux_run(arguments, socket=None, **_kwargs):
        assert socket is None
        calls.append(list(arguments))
        return SimpleNamespace(returncode=0, stdout=f"{pane_parent}\n", stderr="")
    monkeypatch.setattr(tmux, "run", tmux_run)
    return calls


def addressing(environ, run=None):
    """A fake `caller_address`: SEAT@h by CLAUDE_CODE_AGENT, else SID@h, else "".
    It drops `<` and `>` from the name, as `message address` does."""
    name = environ.get("CLAUDE_CODE_AGENT") or environ.get("CLAUDE_CODE_SESSION_ID", "")
    return f"{name.strip('<>')}@h" if name else ""


IN_PANE = {"TMUX": "/x,1,2", "TMUX_PANE": "%7"}


def test_take_parent_pops():
    env = {"SESSION_START_PARENT": " p@h ", "KEEP": "1"}
    assert parent.take_parent(env) == "p@h"
    assert env == {"KEEP": "1"}
    assert parent.take_parent(env) == ""


def test_own_address_claimed_and_not():
    env = {"CLAUDE_CODE_SESSION_ID": "caller", "CLAUDE_CODE_AGENT": "old", "EMAIL": "e@h",
           "SESSION_SEAT": "s", "KEEP": "1"}
    run_ = answering("foo@h")
    assert parent.own_address("foo", SID, env, run=run_) == "foo@h"
    assert run_.calls[0][1]["env"] == {"CLAUDE_CODE_AGENT": "foo", "KEEP": "1"}
    run_ = answering("sid@h")
    assert parent.own_address(None, SID, env, run=run_) == "sid@h"
    assert run_.calls[0][1]["env"] == {"CLAUDE_CODE_SESSION_ID": SID, "KEEP": "1"}


def test_launch_parent_order(monkeypatch):
    found = ["of@h"]
    monkeypatch.setattr(parent, "parent_of", lambda typed, environ: (found[0], ""))
    fake_tmux(monkeypatch, "pane@h")
    assert parent.launch_parent("handed@h", IN_PANE) == "handed@h"
    assert parent.launch_parent("", IN_PANE) == "pane@h"
    assert parent.launch_parent("", {}) == "of@h"
    fake_tmux(monkeypatch, "")
    assert parent.launch_parent("", IN_PANE) == "of@h"
    found[0] = ""
    assert parent.launch_parent("", IN_PANE) == ""


def test_respawn_keeps_parent(tmp_path, monkeypatch):
    monkeypatch.setattr(parent, "caller_address", addressing)
    fake_tmux(monkeypatch, "tess@h")
    plan = plan_for(tmp_path, "", extra_env=IN_PANE)
    assert plan.parent == "tess@h"
    assert plan.address == f"{plan.identity.session_id}@h"


def test_record_launch_merges(tmp_path):
    path = tmp_path / "s" / "settings" / "session.json"
    assert parent.record_launch(str(tmp_path / "s"), "", "") is None
    assert not path.exists()
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"agent": "scout", "seat": "s"}))
    assert parent.record_launch(str(tmp_path / "s"), "a@h", "p@h") == str(path)
    assert json.loads(path.read_text()) == {"agent": "scout", "seat": "s",
                                            "address": "a@h", "parent": "p@h"}
    assert parent.record_launch(str(tmp_path / "s"), "b@h", "") == str(path)
    assert json.loads(path.read_text())["parent"] == "p@h"
    assert [entry.name for entry in path.parent.iterdir()] == ["session.json"]


def test_mark_pane_one_call(monkeypatch):
    calls = fake_tmux(monkeypatch)
    parent.mark_pane("a@h", "p@h", IN_PANE)
    parent.mark_pane("a@h", "", IN_PANE)
    parent.mark_pane("a@h", "p@h", {"TMUX_PANE": "%7"})
    address = ["set-option", "-p", "-t", "%7", "@address", "a@h"]
    assert calls == [[*address, ";", "set-option", "-p", "-t", "%7", "@parent", "p@h"], address]


def test_mark_pane_skips_empty(monkeypatch):
    calls = fake_tmux(monkeypatch)
    parent.mark_pane("", "p@h", IN_PANE)
    parent.mark_pane("", "", IN_PANE)
    assert calls == [["set-option", "-p", "-t", "%7", "@parent", "p@h"]]


def test_pane_reads_time_out(monkeypatch):
    timeouts = []

    def tmux_run(arguments, socket=None, env=None, timeout=None):
        timeouts.append(timeout)
        raise subprocess.TimeoutExpired("tmux", timeout)
    monkeypatch.setattr(tmux, "run", tmux_run)
    assert parent.pane_parent(IN_PANE) == ""
    assert parent.mark_pane("a@h", "p@h", IN_PANE) is None
    assert timeouts == [5, 5]


def test_execute_records_before_exec(tmp_path, monkeypatch):
    monkeypatch.setattr(parent, "caller_address", addressing)
    calls = fake_tmux(monkeypatch, "p@h")
    plan = plan_for(tmp_path, "", extra_env=IN_PANE)
    for name, value in IN_PANE.items():
        monkeypatch.setenv(name, value)
    seen = []

    class Exec(Exception):
        pass

    def fake_exec(*_args):
        path = Path(plan.identity.session_dir, "settings", "session.json")
        seen.append((json.loads(path.read_text()),
                     [call for call in calls if call[0] == "set-option"]))
        raise Exec
    monkeypatch.setattr(os, "execvpe", fake_exec)
    monkeypatch.setattr(run, "name_own_window", lambda *a, **k: None)
    with pytest.raises(Exec):
        run.execute(plan)
    (data, marked), = seen
    address = f"{plan.identity.session_id}@h"
    assert (data["address"], data["parent"], data["agent"]) == (address, "p@h", "scout")
    assert len(marked) == 1 and address in marked[0] and "p@h" in marked[0]


def test_dry_run_address_line(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(parent, "caller_address", addressing)
    monkeypatch.setattr(run, "_isatty", lambda _stream: True)
    monkeypatch.setenv("SESSION_START_PARENT", "p@h")
    assert dry_run_main(tmp_path, monkeypatch, "scout") == 0
    assert "SESSION_START_PARENT" not in os.environ
    lines = capsys.readouterr().out.splitlines()
    at = lines.index("parent:   p@h")
    assert lines[at + 1] == "address:  scout@h"


@pytest.mark.parametrize("held", [False, pytest.param(True, marks=pytest.mark.needs_host)])
def test_dry_run_seat_address(tmp_path, monkeypatch, capsys, held):
    monkeypatch.setattr(parent, "caller_address", addressing)
    monkeypatch.setattr(run, "_isatty", lambda _stream: True)
    sidecars = tmp_path / "sidecars"
    monkeypatch.setenv("SESSION_SIDECAR_DIR", str(sidecars))
    flags = []
    if held:
        write_sidecar(sidecars)             # this process, live, holds scout
        flags = ["--allow-second-holder"]
    assert dry_run_main(tmp_path, monkeypatch, *flags, "scout") == 0
    lines = capsys.readouterr().out.splitlines()
    sid = next(line for line in lines if line.startswith("session:")).split()[1]
    address = next(line for line in lines if line.startswith("address:"))
    assert address == f"address:  {sid if held else 'scout'}@h"


@pytest.mark.parametrize(("address", "shown"), [
    ("<keyed-session-id-minted-at-launch>@h", "SID@h (the session id is minted at launch)"),
    ("keyed-session-id-minted-at-launch@h", "SID@h (the session id is minted at launch)"),
    ("pat@h", "pat@h"),
    ("", "none"),
])
def test_dry_run_address_forms(address, shown):
    assert run._dry_run_address(address) == shown


def test_dry_run_placeholder_address(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(parent, "caller_address", addressing)
    monkeypatch.setattr(run, "_isatty", lambda _stream: True)
    key_init = tmp_path / "key-init"
    key_init.write_text("#!/bin/sh\nexit 1\n")    # a dry run never runs it
    key_init.chmod(0o755)
    monkeypatch.setenv("SESSION_KEY_INIT", str(key_init))
    # `-n` takes no claim
    assert dry_run_main(tmp_path, monkeypatch, "--keyed", "scout", "-n", "other") == 0
    lines = capsys.readouterr().out.splitlines()
    assert f"session:  {identity.DRY_RUN_KEYED_ID}" in lines
    address = next(line for line in lines if line.startswith("address:"))
    assert address == "address:  SID@h (the session id is minted at launch)"
