"""Each start in its own space: which tmux session a placement goes in, what
its window is called, and how a missing session is born. No tmux runs here
but in `test_first_window`, on a scratch server."""

from __future__ import annotations

import shutil
import subprocess
import uuid
from types import SimpleNamespace

import pytest
from start_support import make_agents_root
from test_placement_realm import _name, _ok, scratch  # noqa: F401 - the fixture
from test_start_run import dry_run_main

from sessiontools import start
from sessiontools.start import agentfile, holders, placement, realm
from sessiontools.start.args import parse_args
from sessiontools.start.errors import EXIT_OK, AuthoringError

PLAIN = "claude:\n  effort: high\n"


@pytest.fixture
def outer(tmp_path, monkeypatch):
    """`start.main` as the outer launcher: `place_pane` recorded, no tmux.
    `windows` is what `window_names` answers; each call is recorded."""
    seen = SimpleNamespace(calls=[], windows=[], asked=[])
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setenv("SESSION_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SESSIONS_DIR", str(tmp_path / "sessions"))

    def no_server(arguments, socket=None, env=None, timeout=None):
        return subprocess.CompletedProcess(arguments, 1, "", "no server")

    def names(session, environ=None, *, socket=None):
        seen.asked.append(session)
        return list(seen.windows)

    def recorded(line, cwd, session, window, token, switch, handoff, message_file=None,
                 environ=None, socket=None, boot_tag=None):
        seen.calls.append(SimpleNamespace(line=line, session=session, window=window))
        return placement.TmuxPlacement(session, window, "@7", False, "%9", 4242)

    monkeypatch.setattr(placement._tmux, "run", no_server)
    monkeypatch.setattr(placement, "window_names", names)
    monkeypatch.setattr(start, "window_names", names)
    monkeypatch.setattr(realm, "server_tag", lambda *_a, **_k: None)
    monkeypatch.setattr(start, "place_pane", recorded)

    def run(*argv, agent="wren", front_matter=PLAIN, work="work"):
        monkeypatch.setenv("AGENTS_DIR", make_agents_root(tmp_path, name=agent,
                                                          front_matter=front_matter))
        folder = tmp_path / work
        folder.mkdir(parents=True, exist_ok=True)
        monkeypatch.chdir(folder)
        monkeypatch.setenv("PWD", str(folder))
        assert start.main(list(argv)) == EXIT_OK
        return seen.calls[-1]

    seen.run = run
    return seen


def test_choose_session_order():
    sources = ["t.x:y", "p.1", "a:2", "c.3", "f.4"]
    assert placement.choose_session(*sources) == "t.x:y"
    sources[0] = ""
    assert placement.choose_session(*sources) == "p_1"
    sources[1] = None
    assert placement.choose_session(*sources) == "a_2"
    sources[2] = ""
    assert placement.choose_session(*sources) == "c_3"
    sources[3] = ""
    assert placement.choose_session(*sources) == "f_4"


def test_unique_window_name():
    assert placement.unique_window_name("w", []) == "w"
    assert placement.unique_window_name("w", ["w"]) == "w-2"
    assert placement.unique_window_name("w", ["w", "w-2"]) == "w-3"


@pytest.mark.parametrize("tmux", ["/x,1,2", None])
def test_home(outer, monkeypatch, tmux):
    if tmux:
        monkeypatch.setenv("TMUX", tmux)
    else:
        monkeypatch.delenv("TMUX", raising=False)
    call = outer.run("--in-tmux", "wren")
    assert (call.session, call.window) == ("wren", "wren")
    assert outer.asked == ["wren"]


def test_project(outer, monkeypatch):
    holder = holders.Door("worker", (SimpleNamespace(id="abc", pid=1, tmux=None,
                                                     started_at=None),), 0.0, {})
    monkeypatch.setattr(start, "front_door", lambda *_a, **_k: holder)
    for work in ("clones/atomnote-s4", "clones/atomnote-s5"):
        call = outer.run("--allow-second-holder", "--project", "atom.note", "worker",
                         agent="worker", work=work)
        assert call.session == "atom_note"
        assert call.window == work.split("/")[1]
        assert call.line == "session start --allow-second-holder worker"


def test_named_by_its_spawner(outer):
    """A `-n` launch takes no claim: the window is its work directory's."""
    call = outer.run("--in-tmux", "wren", "-n", "x", work="clones/wren-s1")
    assert (call.session, call.window) == ("wren", "wren-s1")


def test_taken_name(outer):
    outer.windows = ["wren"]
    assert outer.run("--in-tmux", "wren").window == "wren-2"


def test_typed_window_kept(outer):
    outer.windows = ["win"]
    call = outer.run("--tmux-target", "eng:win", "wren")
    assert (call.session, call.window) == ("eng", "win")


def test_dry_run(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(realm, "server_tag", lambda *_a, **_k: None)
    monkeypatch.setattr(start, "window_names", lambda *_a, **_k: ["scout"])
    assert dry_run_main(tmp_path, monkeypatch, "--project", "a.b", "scout") == EXIT_OK
    assert "mode:     tmux window 'scout-2' in session 'a_b'\n" in capsys.readouterr().out


@pytest.mark.parametrize("flag", ["--switch", "--wait"])
def test_project_is_a_placement(flag):
    assert parse_args(["--project", "p", flag, "wren"]).project == "p"


def test_agent_file(outer):
    call = outer.run("--in-tmux", "wren",
                     front_matter="start:\n  tmux:\n    session: lab\n")
    assert call.session == "lab"
    for bad in ({"session": ""}, {"other": "x"}, {}, "lab"):
        with pytest.raises(AuthoringError, match="start: tmux:"):
            agentfile.parse_start({"tmux": bad})


def test_old_agent_file():
    assert agentfile.parse_start({"idle": True}).tmux_session == ""


def test_create_sequence(tmp_path, monkeypatch):
    sequence = placement.placement_sequence("x", "/w", "s", "seat", "t0k", {}, create=True)
    assert sequence[:3] == ["new-session", "-d", "-P"]
    assert sequence[sequence.index("-s") + 1] == "s"
    calls = []

    def fake_run(arguments, socket=None, env=None):
        calls.append((arguments, env))
        return subprocess.CompletedProcess(arguments, 0, "@1 %1 5\n", "")

    monkeypatch.setattr(placement._tmux, "run", fake_run)
    monkeypatch.setattr(placement, "run_tmux", lambda *_a, **_k: "")
    monkeypatch.setattr(placement, "session_exists", lambda *_a, **_k: False)
    placed = placement.place_pane("x", str(tmp_path), "s", "seat", "t0k", False, {"K": "v"},
                                  environ={"CLAUDE_CODE_SESSION_ID": "parent"},
                                  boot_tag="mine")
    assert placed.created_session
    (arguments, env), = calls
    assert arguments[0] == "new-session" and "new-window" not in arguments
    at = arguments.index(";")
    assert arguments[at:at + 5] == [";", "set-option", "-s", "@realm", "mine"]
    assert "-e" in arguments and "CLAUDE_CODE_SESSION_ID" not in env
    at = arguments.index("set-environment")
    assert arguments[at:at + 5] == ["set-environment", "-t", "=s:", "-u", "K"]


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")
@pytest.mark.needs_host
def test_first_window(scratch):  # noqa: F811 - the fixture
    folder, servers = scratch
    server = _name()
    servers.append(server)
    placed = placement.place_pane("sleep 60", str(folder), "home", "seat",
                                  uuid.uuid4().hex[:8], False, {}, socket=server)
    assert placed.created_session
    assert _ok(["list-windows", "-t", "=home:", "-F", "#{window_name}"],
               server).splitlines() == ["seat"]
