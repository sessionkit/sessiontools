"""hooks/atomnote-worktag, atomnote's `worktag` hook, and the ask keys'
SessionEnd clear (hooks/session-info clear). Both run against scratch tmux
servers of the test's own; `session` is a stub that prints the rows."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from _shorttmp import short_tmp

HOOKS = Path(__file__).resolve().parent.parent / "hooks"
WORKTAG = HOOKS / "atomnote-worktag"
SID = "11111111-2222-3333-4444-555555555555"
ASK = "<100.1.2@host.session-mail>"
TITLE = "fix the thing; it's \"odd\" #{pane_id};"

pytestmark = pytest.mark.skipif(shutil.which("tmux") is None, reason="no tmux")


@pytest.fixture(autouse=True)
def own_folders(monkeypatch, tmp_path):
    for name in ("HOME", "TMPDIR"):
        folder = tmp_path / name.lower()
        folder.mkdir()
        monkeypatch.setenv(name, str(folder))


def tmux(server: list[str], *args: str) -> str:
    done = subprocess.run(["tmux", *server, *args], capture_output=True, text=True,
                          check=True, timeout=10)
    return done.stdout.rstrip("\n")


def start(server: list[str]) -> str:
    return tmux(server, "-f", "/dev/null", "new-session", "-d", "-P", "-F", "#{pane_id}",
                "sleep 60")


@pytest.fixture
def servers():
    """Two `-S` servers; the folder is short, as a socket path must be."""
    folder = short_tmp("st-ask-")
    made = [["-S", os.path.join(folder, name)] for name in ("one", "two")]
    panes = [start(server) for server in made]
    yield [(server, server[1], pane) for server, pane in zip(made, panes, strict=True)]
    for server in made:
        subprocess.run(["tmux", *server, "kill-server"], capture_output=True, check=False)
    shutil.rmtree(folder, ignore_errors=True)


def keys(server: list[str], pane: str) -> list[str]:
    return [tmux(server, "display-message", "-p", "-t", pane, "#{" + key + "}")
            for key in ("@ask", "@ask_title")]


def preset(server: list[str], pane: str) -> None:
    for key in ("@ask", "@ask_title"):
        tmux(server, "set-option", "-p", "-t", pane, key, "old")


def stub_session(tmp_path: Path, monkeypatch, rows: list[dict], status: int = 0) -> Path:
    """A `session` that prints ROWS and records its arguments."""
    (tmp_path / "rows.json").write_text(json.dumps(rows, indent=2))
    calls = tmp_path / "session-calls"
    stub = tmp_path / "session-stub"
    stub.write_text(f'#!/bin/sh\necho "$*" >> {shlex.quote(str(calls))}\n'
                    f'cat {shlex.quote(str(tmp_path / "rows.json"))}\nexit {status}\n')
    stub.chmod(0o755)
    monkeypatch.setenv("SESSIONTOOLS_SESSION_BIN", str(stub))
    return calls


def row(socket: str | None, pane: str | None, sid: str = SID) -> dict:
    return {"session_id": sid, "tmux_socket": socket, "tmux_pane": pane}


def worktag(state: str, title: str = TITLE) -> int:
    return subprocess.run([str(WORKTAG), state, "store+worker", SID, ASK, title],
                          capture_output=True, check=False, timeout=30).returncode


def test_on_sets_ask_and_title(tmp_path, monkeypatch, servers):
    server, socket, pane = servers[0]
    calls = stub_session(tmp_path, monkeypatch, [row(socket, pane)])
    assert worktag("on") == 0
    assert keys(server, pane) == [ASK, TITLE]
    assert calls.read_text().splitlines() == ["list --json"]


def test_off_unsets_both(tmp_path, monkeypatch, servers):
    server, socket, pane = servers[0]
    stub_session(tmp_path, monkeypatch, [row(socket, pane)])
    preset(server, pane)
    tmux(server, "set-option", "-p", "-t", pane, "@ask", ASK)
    assert worktag("off") == 0
    assert keys(server, pane) == ["", ""]


def test_off_for_another_ask_keeps_keys(tmp_path, monkeypatch, servers):
    """An off for X after an on for Y leaves Y's keys."""
    server, socket, pane = servers[0]
    stub_session(tmp_path, monkeypatch, [row(socket, pane)])
    preset(server, pane)
    assert worktag("off") == 0
    assert keys(server, pane) == ["old", "old"]


@pytest.mark.parametrize("which", ["no-row", "no-pane"])
def test_no_row_is_a_quiet_no(tmp_path, monkeypatch, servers, which):
    server, socket, pane = servers[0]
    rows = [row(socket, pane, sid="another")] if which == "no-row" else [row(None, None)]
    stub_session(tmp_path, monkeypatch, rows)
    monkeypatch.setenv("TMUX", f"{socket},1,0")
    monkeypatch.setenv("TMUX_PANE", pane)
    preset(server, pane)
    assert worktag("off") == 0 and worktag("on") == 0
    assert keys(server, pane) == ["old", "old"]


def test_other_socket_is_reached(tmp_path, monkeypatch, servers):
    (mine, my_socket, my_pane), (other, socket, pane) = servers
    stub_session(tmp_path, monkeypatch, [row(my_socket, my_pane, sid="another"),
                                         row(socket, pane)])
    monkeypatch.setenv("TMUX", f"{my_socket},1,0")
    monkeypatch.setenv("TMUX_PANE", my_pane)
    assert worktag("on") == 0
    assert keys(other, pane) == [ASK, TITLE]
    assert keys(mine, my_pane) == ["", ""]


@pytest.mark.needs_host
def test_a_server_name_is_reached(tmp_path, monkeypatch):
    """`session list` names a server of the account's own, not its path.
    conftest's private TMUX_TMPDIR holds it and kills it."""
    server = ["-L", "named"]
    pane = start(server)
    stub_session(tmp_path, monkeypatch, [row("named", pane)])
    assert worktag("on") == 0
    assert keys(server, pane) == [ASK, TITLE]


def test_a_tmux_failure_exits_1(tmp_path, monkeypatch, servers):
    _server, socket, _pane = servers[0]
    stub_session(tmp_path, monkeypatch, [row(socket, "%999")])
    assert worktag("on") == 1
    assert worktag("off") == 1


def test_a_failed_session_list_exits_1(tmp_path, monkeypatch):
    stub_session(tmp_path, monkeypatch, [], status=3)
    assert worktag("on") == 1


def test_clear_unsets_ask_keys(tmp_path, servers):
    """The hook is exec'd as the pane's own process, so it owns the pane."""
    server, _socket, pane = servers[0]
    preset(server, pane)
    payload = tmp_path / "payload.json"
    payload.write_text('{"reason": "prompt_input_exit"}')
    tmux(server, "set-option", "-p", "-t", pane, "remain-on-exit", "on")
    tmux(server, "respawn-pane", "-k", "-t", pane,
         f"exec /bin/sh {shlex.quote(str(HOOKS / 'session-info'))} clear "
         f"< {shlex.quote(str(payload))}")
    deadline = time.monotonic() + 20
    while tmux(server, "display-message", "-p", "-t", pane, "#{pane_dead}") != "1":
        assert time.monotonic() < deadline, "the hook never ended"
        time.sleep(0.05)
    assert keys(server, pane) == ["", ""]
