"""The parts a keyed start runs, checked on tmux's global PATH: `parts`,
`session maintainer starter on|status`, and the PATH the starter hands
`session start`.

No real tmux: `placement.global_environment` is faked. The pane's PATH is
a folder of the test's own, with sh files for `session`, `claude`,
`ssh-agent`, `ssh-add` and a `python3` whose `-c` exits 0 only when the
pane's own environment (PANE_MARK, never the caller's) reaches it.
`SESSION_KEY_INIT` in the fake global environment names a file beside a
`lamp-check`.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sessiontools import tmux
from sessiontools.maintainer import changed, parts, start, starter, switch
from sessiontools.start import placement

GOOD_PYTHON = '#!/bin/sh\n[ "$PANE_MARK" = yes ] || exit 1\nexit 0\n'
BAD_PYTHON = "#!/bin/sh\nexit 1\n"


def _exe(path: Path, text: str = "#!/bin/sh\nexit 0\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)
    return path


class World:
    def __init__(self, tmp_path: Path, monkeypatch):
        self.tmp = tmp_path
        self.bin = tmp_path / "pane-bin"
        for name in ("session", "claude", "ssh-agent", "ssh-add"):
            _exe(self.bin / name)
        self.python3 = _exe(self.bin / "python3", GOOD_PYTHON)
        self.keys = tmp_path / "keys"
        self.key_init = _exe(self.keys / "session-key-init")
        self.lamp = _exe(self.keys / "lamp-check")
        caller_bin = tmp_path / "caller-bin"
        caller_bin.mkdir()
        self.env = {"HOME": str(tmp_path / "home"), "SESSION_STATE_DIR": str(tmp_path / "state"),
                    "AGENTS_DIR": str(tmp_path / "agents"), "PATH": str(caller_bin)}
        (tmp_path / "home").mkdir()
        self.globals: dict[str, str | None] | None = {
            "PATH": str(self.bin), "SESSION_KEY_INIT": str(self.key_init), "PANE_MARK": "yes",
            "GONE": None}
        self.asked: list[dict] = []

        def fake(env=None):
            self.asked.append(dict(env or {}))
            return None if self.globals is None else dict(self.globals)
        monkeypatch.setattr(placement, "global_environment", fake)

    def store(self, name: str, agent: str, keyed: bool) -> None:
        path = changed.record_path(name, self.env)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"agent": agent, "folder": None, "repo": None}))
        agents = Path(self.env["AGENTS_DIR"])
        agents.mkdir(parents=True, exist_ok=True)
        (agents / f"{agent}.md").write_text(
            f"---\nname: {agent}\nstart:\n  keyed: {'true' if keyed else 'false'}\n---\nbody\n")


@pytest.fixture
def w(tmp_path, monkeypatch):
    for name in ("ATOM_SEAT", "CLAUDE_CODE_AGENT"):
        monkeypatch.delenv(name, raising=False)
    return World(tmp_path, monkeypatch)


def _on(w, capsys) -> tuple[int, str, str]:
    capsys.readouterr()
    code = starter.main(["on"], w.env)
    out, err = capsys.readouterr()
    return code, out, err


def _status(w, capsys) -> tuple[int, list[str]]:
    capsys.readouterr()
    code = starter.main(["status"], w.env)
    return code, capsys.readouterr().out.splitlines()


def _all_ok(w) -> list[str]:
    return [f"ok    tmux  {tmux.TMUX_BIN}",
            f"ok    session  {w.bin / 'session'}",
            f"ok    claude  {w.bin / 'claude'}",
            f"ok    session-key-init  {w.key_init}",
            f"ok    lamp-check  {w.lamp}",
            f"ok    ssh-agent  {w.bin / 'ssh-agent'}",
            f"ok    ssh-add  {w.bin / 'ssh-add'}",
            f"ok    python3  {w.python3} (imports cryptography)"]


# ---------- every part ok ------------------------------------------------------

def test_every_part_ok_turns_on_and_status_says_each(w, capsys):
    code, out, err = _on(w, capsys)
    assert (code, err) == (0, "")
    assert out.startswith("starter on  by ")
    assert switch.read(w.env).on is True
    code, lines = _status(w, capsys)
    assert code == 0
    assert lines[1:] == ["store  none set up here", f"pane PATH  {w.bin}", *_all_ok(w)]


def test_the_global_environment_is_asked_with_the_callers_env(w):
    parts.check(w.env, [])
    assert w.asked and w.asked[0]["PATH"] == w.env["PATH"]


# ---------- what FAILs ---------------------------------------------------------

def test_a_key_tool_that_is_not_there_fails_on_and_the_switch_stays_off(w, capsys):
    w.globals["SESSION_KEY_INIT"] = "/nonexistent"
    code, out, err = _on(w, capsys)
    assert (code, out) == (2, "")
    assert "FAIL  session-key-init  /nonexistent: not an executable file" in err.splitlines()
    assert switch.read(w.env).on is False
    assert not switch.path(w.env).exists()


def test_a_python3_that_cannot_import_fails_on(w, capsys):
    _exe(w.python3, BAD_PYTHON)
    code, _out, err = _on(w, capsys)
    assert code == 2
    assert err.splitlines() == [f"FAIL  python3  {w.python3}: cannot import cryptography"]


def test_the_probe_runs_in_the_panes_environment_not_the_callers(w, capsys):
    """PANE_MARK is in tmux's global environment only."""
    assert "PANE_MARK" not in w.env
    assert parts.check(w.env, [])[-1] == parts.Part("python3", parts.OK, str(w.python3))
    del w.globals["PANE_MARK"]
    assert parts.check(w.env, [])[-1].state == parts.FAIL


def test_no_lamp_check_fails(w):
    w.lamp.unlink()
    failed = [p for p in parts.check(w.env, []) if p.state == parts.FAIL]
    assert failed == [parts.Part("lamp-check", parts.FAIL, str(w.lamp), "not an executable file")]


def test_no_session_on_the_panes_path_fails(w, capsys):
    (w.bin / "session").unlink()
    code, _out, err = _on(w, capsys)
    assert code == 2
    assert err.splitlines() == ["FAIL  session  -: not on the pane's PATH"]


def test_no_tmux_server_fails_and_nothing_else_is_checked(w, capsys):
    w.globals = None
    assert parts.check(w.env, []) == [parts.Part("tmux", parts.FAIL, "", parts.NO_SERVER)]
    code, _out, err = _on(w, capsys)
    assert code == 2
    assert err == "FAIL  tmux  -: no tmux server answers here; the starter never starts one\n"
    code, lines = _status(w, capsys)
    assert lines[-2:] == ["pane PATH  -", "FAIL  tmux  -: " + parts.NO_SERVER]


def test_a_virtual_env_in_tmux_is_stripped_from_the_panes_path(w):
    venv = w.tmp / "venv"
    _exe(venv / "bin" / "python3", BAD_PYTHON)
    w.globals["VIRTUAL_ENV"] = str(venv)
    w.globals["PATH"] = f"{venv / 'bin'}:{w.bin}"
    assert parts.pane_path(w.env) == str(w.bin)
    assert "VIRTUAL_ENV" not in parts.pane_env(w.env)
    assert parts.check(w.env, [])[-1] == parts.Part("python3", parts.OK, str(w.python3))


def test_the_panes_environment_drops_removed_names_and_session_identity(w):
    w.globals["CLAUDE_CODE_AGENT"] = "someone"
    pane = parts.pane_env(w.env)
    assert "GONE" not in pane and "CLAUDE_CODE_AGENT" not in pane
    assert pane["PANE_MARK"] == "yes"


# ---------- keyed or not -------------------------------------------------------

def test_a_store_whose_agent_is_not_keyed_skips_the_key_parts(w, capsys):
    w.store("foobar", "plain", keyed=False)
    w.globals["SESSION_KEY_INIT"] = "/nonexistent"       # never looked at
    _exe(w.python3, BAD_PYTHON)                          # never run
    found = parts.check(w.env, ["foobar"])
    assert [parts.line(p) for p in found] == [
        f"ok    tmux  {tmux.TMUX_BIN}",
        f"ok    session  {w.bin / 'session'}",
        f"ok    claude  {w.bin / 'claude'}",
        "skip  keys: foobar's agent plain is not keyed"]
    code, _out, err = _on(w, capsys)
    assert (code, err) == (0, "")


def test_a_keyed_store_beside_one_not_keyed_runs_the_key_parts(w):
    w.store("foobar", "plain", keyed=False)
    w.store("other", "signer", keyed=True)
    assert parts.keyed("other", w.env) is True and parts.keyed("foobar", w.env) is False
    lines = [parts.line(p) for p in parts.check(w.env, ["foobar", "other"])]
    assert lines[3] == "skip  keys: foobar's agent plain is not keyed"
    assert lines[4:] == _all_ok(w)[3:]


def test_an_agent_that_cannot_be_read_counts_as_keyed(w):
    path = changed.record_path("foobar", w.env)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"agent": "missing"}))
    assert parts.keyed("foobar", w.env) is True


# ---------- status's exit ------------------------------------------------------

def test_status_is_exit_1_when_on_and_a_part_fails(w, capsys):
    assert _on(w, capsys)[0] == 0
    (w.bin / "claude").unlink()
    code, lines = _status(w, capsys)
    assert code == 1
    assert "FAIL  claude  -: not on the pane's PATH" in lines


def test_status_is_exit_0_when_off_and_a_part_fails(w, capsys):
    (w.bin / "claude").unlink()
    code, lines = _status(w, capsys)
    assert code == 0
    assert lines[0] == "starter off  never turned on here"
    assert "FAIL  claude  -: not on the pane's PATH" in lines


def test_on_already_on_with_a_part_failing_is_exit_2_and_stays_on(w, capsys):
    assert _on(w, capsys)[0] == 0
    before = switch.path(w.env).read_bytes()
    (w.bin / "ssh-add").unlink()
    code, _out, err = _on(w, capsys)
    assert code == 2 and "FAIL  ssh-add  -: not on the pane's PATH" in err
    assert switch.path(w.env).read_bytes() == before


def test_off_runs_no_parts(w, capsys, monkeypatch):
    def no(*a, **k):
        raise AssertionError("off checks no part")
    monkeypatch.setattr(parts, "check", no)
    assert starter.main(["off"], w.env) == 0


# ---------- the PATH the starter hands session start ----------------------------

def _row(w) -> start.Row:
    return start.Row("foobar", ["ask-1"], verdict=start.START, why="1 ask waits",
                     line=["start", "--in-tmux", "maintainer", "Wake"])


def test_launch_hands_session_start_tmuxs_global_path(w, monkeypatch):
    seen: list[tuple[list[str], dict]] = []

    def session(args, env):
        seen.append((list(args), dict(env)))
        return 0, "placed (@7)\n", ""
    monkeypatch.setattr(start, "run_session", session)
    out = start._launch(_row(w), w.env, 100)
    assert out == ["started foobar+maintainer in foobar:maintainer (@7), start 1"]
    assert [(a, e["PATH"]) for a, e in seen] == [(_row(w).line, str(w.bin))]
    assert seen[0][1]["HOME"] == w.env["HOME"]          # the rest is the caller's


def test_launch_with_no_global_path_launches_nothing_and_counts_a_start(w, monkeypatch):
    def session(args, env):
        raise AssertionError("no launch")
    monkeypatch.setattr(start, "run_session", session)
    w.globals = None
    out = start._launch(_row(w), w.env, 100)
    assert out == ["tmux's global PATH cannot be read; it counts as start 1"]
    assert start.read_start("foobar", w.env) == start.StartFile(100, 1, None, False)


def test_the_dry_run_shows_the_pane_path_and_runs_with_it(w, monkeypatch):
    seen: list[tuple[list[str], str]] = []

    def session(args, env):
        seen.append((list(args), env["PATH"]))
        return 0, "dry\n", ""
    monkeypatch.setattr(start, "run_session", session)
    out = start.show(_row(w), w.env)
    assert out[-3:] == [f"  pane PATH   {w.bin}", "  session start --dry-run prints:", "    dry"]
    assert out[-4].startswith("  line        session start ")
    assert seen == [(["start", "--dry-run", "--in-tmux", "maintainer", "Wake"], str(w.bin))]


def test_the_dry_run_with_no_global_path_says_so(w, monkeypatch):
    monkeypatch.setattr(start, "run_session", lambda args, env: pytest.fail("no dry run"))
    w.globals = None
    assert start.show(_row(w), w.env)[-2:] == [
        "  pane PATH   -", "  tmux's global PATH cannot be read; it would count as start 1"]


# ---------- the lines ----------------------------------------------------------

def test_the_three_line_forms():
    assert parts.line(parts.Part("claude", parts.OK, "/b/claude")) == "ok    claude  /b/claude"
    assert parts.line(parts.Part("python3", parts.OK, "/b/python3")) == \
        "ok    python3  /b/python3 (imports cryptography)"
    assert parts.line(parts.Part("claude", parts.FAIL, "", "gone")) == "FAIL  claude  -: gone"
    assert parts.line(parts.Part("keys", parts.SKIP, "", "why")) == "skip  keys: why"
