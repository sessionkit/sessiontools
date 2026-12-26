"""`session maintainer wake`: the agent file's generator.

Every layer is under tmp_path: HOME, the agent leaf (the agent file is the
shipped one, copied in), the seat layer and the sessions folder are named
by a hand-built env, so nothing reads the live settings or `~/.session`.
atom is a fake: `run_atom` replaced, or a script on a tmp_path PATH.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from sessiontools import cli, settings
from sessiontools.maintainer import install, wake

SHIPPED = install.FILES / "agent" / "maintainer.md"
FOUR = [("maintainer.answer_min", 10), ("maintainer.start_min", 3),
        ("idle.nudge_min", 40), ("idle.close_min", 50)]


def _env(tmp_path: Path, *, agent: str | None = "maintainer", seat: str | None = "alice",
         sid: str | None = "s-1", **more: str) -> dict[str, str]:
    env = {"HOME": str(tmp_path / "home"), "SESSIONS_DIR": str(tmp_path / "sessions"),
           "PATH": str(tmp_path / "no-bin")}
    if agent is not None:
        env["CLAUDE_CODE_AGENT"] = agent
    if seat is not None:
        env["SESSION_SEAT"] = seat
    if sid is not None:
        env["CLAUDE_SESSION_ID"] = sid
    env.update(more)
    return env


def _agent(env: dict[str, str], text: str | None = None) -> Path:
    """The agent file at `agent/config/maintainer.md`: the shipped one, or TEXT."""
    path = settings.agent_config("maintainer", env)
    path.parent.mkdir(parents=True, exist_ok=True)
    if text is None:
        shutil.copyfile(SHIPPED, path)
    else:
        path.write_text(text)
    return path


def _seat(env: dict[str, str], doc: dict | str, seat: str = "alice") -> Path:
    d = settings.seat_dir(seat, env) / "settings"
    d.mkdir(parents=True, exist_ok=True)
    (d / "session.json").write_text(doc if isinstance(doc, str) else json.dumps(doc))
    return d / "session.json"


def _agent_with(times: str) -> str:
    return f"---\nname: maintainer\nsettings:\n{times}---\n\nbody\n"


# ---------- times() --------------------------------------------------------------

def test_times_are_the_agent_files_four_in_keys_order(tmp_path):
    env = _env(tmp_path)
    _agent(env)
    assert wake.times(env) == FOUR


def test_keys_are_the_four_in_order():
    assert [f"{b}.{k}" for b, k in wake.KEYS] == [k for k, _ in FOUR]


def test_a_seat_layer_wins_over_the_agent_file(tmp_path):
    env = _env(tmp_path)
    _agent(env)
    _seat(env, {"maintainer": {"answer_min": 25}})
    assert wake.times(env) == [("maintainer.answer_min", 25), *FOUR[1:]]


def test_a_key_not_set_is_left_out(tmp_path):
    env = _env(tmp_path)
    _agent(env, _agent_with("  session.maintainer.start_min: 3\n"
                            "  session.idle.close_min: 50\n"))
    assert wake.times(env) == [("maintainer.start_min", 3), ("idle.close_min", 50)]


@pytest.mark.parametrize("bad", ["0", "'ten'", "true", "-4", "2.5"])
def test_a_value_not_a_whole_number_above_zero_is_left_out(tmp_path, bad):
    env = _env(tmp_path)
    _agent(env, _agent_with(f"  session.maintainer.answer_min: {bad}\n"
                            "  session.idle.close_min: 50\n"))
    assert wake.times(env) == [("idle.close_min", 50)]


def test_no_agent_and_no_seat_gives_none(tmp_path):
    env = _env(tmp_path, agent=None, seat=None)
    _agent(env)
    _seat(env, {"maintainer": {"answer_min": 25}})
    assert wake.times(env) == []


def test_blank_agent_and_seat_are_none(tmp_path):
    env = _env(tmp_path, agent="  ", seat=" ")
    _agent(env)
    _seat(env, {"maintainer": {"answer_min": 25}})
    assert wake.times(env) == []


def test_the_session_layer_is_read_from_claude_session_id(tmp_path):
    env = _env(tmp_path, sid=" s-9 ")
    _agent(env)
    d = Path(env["SESSIONS_DIR"]) / "s-9" / "settings"
    d.mkdir(parents=True)
    (d / "session.json").write_text(json.dumps({"idle": {"close_min": 70}}))
    assert wake.times(env) == [*FOUR[:3], ("idle.close_min", 70)]


def test_times_catches_nothing(tmp_path):
    env = _env(tmp_path)
    _agent(env)
    _seat(env, "{not json")
    with pytest.raises(settings.SettingsError):
        wake.times(env)


# ---------- line() ---------------------------------------------------------------

def test_line_for_the_four():
    assert wake.line(FOUR) == ("maintainer.answer_min=10 maintainer.start_min=3 "
                               "idle.nudge_min=40 idle.close_min=50")


def test_line_for_none_is_empty():
    assert wake.line([]) == ""


# ---------- main() ---------------------------------------------------------------

class FakeAtom:
    def __init__(self, rc: int = 0):
        self.rc = rc
        self.calls: list[tuple[list[str], dict[str, str]]] = []

    def __call__(self, args, env):
        self.calls.append((list(args), dict(env)))
        return self.rc


@pytest.fixture
def fake(monkeypatch):
    f = FakeAtom(rc=5)
    monkeypatch.setattr(wake, "run_atom", f)
    return f


def test_main_runs_atom_maintainer_wake_with_the_times(tmp_path, fake, capsys):
    env = _env(tmp_path, OTHER="kept")
    _agent(env)
    assert wake.main([], env) == 5
    [(args, child)] = fake.calls
    assert args == ["store", "maintainer", "wake"]
    assert child[wake.TIMES_ENV] == wake.line(FOUR)
    assert child["OTHER"] == "kept" and child["SESSION_SEAT"] == "alice"
    assert wake.TIMES_ENV not in env, "the caller's env is not changed"
    assert capsys.readouterr().err == ""


def test_with_times_a_callers_value_is_replaced(tmp_path, fake):
    env = _env(tmp_path, **{wake.TIMES_ENV: "maintainer.answer_min=99"})
    _agent(env)
    wake.main([], env)
    assert fake.calls[0][1][wake.TIMES_ENV] == wake.line(FOUR)


def test_with_no_times_a_callers_value_stands(tmp_path, fake):
    env = _env(tmp_path, agent=None, seat=None, **{wake.TIMES_ENV: "idle.close_min=9"})
    assert wake.main([], env) == 5
    assert fake.calls[0][1][wake.TIMES_ENV] == "idle.close_min=9"


def test_with_no_times_and_none_set_none_is_added(tmp_path, fake):
    env = _env(tmp_path, agent=None, seat=None)
    wake.main([], env)
    assert wake.TIMES_ENV not in fake.calls[0][1]


def test_a_layer_not_json_is_one_line_and_atom_still_runs(tmp_path, fake, capsys):
    env = _env(tmp_path, **{wake.TIMES_ENV: "idle.close_min=9"})
    _agent(env)
    bad = _seat(env, "{not json")
    assert wake.main([], env) == 5
    err = capsys.readouterr().err
    assert err.startswith("session maintainer wake: the seat's times could not be read: ")
    assert str(bad) in err and err.count("\n") == 1
    [(args, child)] = fake.calls
    assert args == ["store", "maintainer", "wake"]
    assert child[wake.TIMES_ENV] == "idle.close_min=9", "no new value"


def test_main_takes_no_arguments(tmp_path, fake):
    with pytest.raises(SystemExit) as e:
        wake.main(["extra"], _env(tmp_path))
    assert e.value.code == 2 and fake.calls == []


# ---------- run_atom() for real -------------------------------------------------

def test_run_atom_runs_atom_from_path(tmp_path, capfd):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    atom = bin_dir / "atom"
    atom.write_text('#!/bin/sh\necho "argv: $*"\necho "times: $ATOMNOTE_MAINTAINER_TIMES"\n'
                    'read -r line && echo "stdin: $line"\nexit 7\n')
    atom.chmod(0o755)
    env = {"PATH": str(bin_dir), wake.TIMES_ENV: "idle.close_min=50"}
    assert wake.run_atom(["store", "maintainer", "wake"], env) == 7
    out = capfd.readouterr().out
    assert out == "argv: store maintainer wake\ntimes: idle.close_min=50\n", "stdin is /dev/null"


def test_run_atom_hands_atom_no_stdin(monkeypatch):
    """pytest puts /dev/null on fd 0 for every test, so what a real atom
    reads there says nothing: read the call itself."""
    seen = {}

    def spy(argv, **kw):
        seen.update(kw, argv=argv)
        return subprocess.CompletedProcess(argv, 0)
    # stand-ins for wake's own two names: the real modules stay whole for
    # every fixture that runs a command while this test is up
    monkeypatch.setattr(wake, "shutil", SimpleNamespace(which=lambda name, path=None: f"/bin/{name}"))
    monkeypatch.setattr(wake, "subprocess", SimpleNamespace(run=spy, DEVNULL=subprocess.DEVNULL))
    env = {"PATH": "/bin", "K": "v"}
    assert wake.run_atom(["store", "maintainer", "wake"], env) == 0
    assert seen["stdin"] is subprocess.DEVNULL
    assert seen["argv"] == ["/bin/atom", "store", "maintainer", "wake"] and seen["env"] == env


def test_run_atom_with_no_atom_is_127_and_the_line(tmp_path, capfd):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert wake.run_atom(["store", "maintainer", "wake"], {"PATH": str(empty)}) == 127
    assert capfd.readouterr().err == "session maintainer wake: no atom on PATH\n"


def test_run_atom_with_no_path_in_env_looks_nowhere(tmp_path, capfd, monkeypatch):
    """ENV is atom's whole environment: with no PATH in it, the caller's
    PATH is not searched in its place."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    atom = bin_dir / "atom"
    atom.write_text("#!/bin/sh\nexit 0\n")
    atom.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    assert wake.run_atom(["store", "maintainer", "wake"], {}) == 127
    assert capfd.readouterr().err == "session maintainer wake: no atom on PATH\n"


# ---------- the verb -------------------------------------------------------------

def test_session_maintainer_wake_reaches_it(monkeypatch, fake, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))         # no settings file of this host is read
    monkeypatch.delenv("CLAUDE_CODE_AGENT", raising=False)
    monkeypatch.delenv("SESSION_SEAT", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    monkeypatch.delenv("CLAUDE_SESSION_ID", raising=False)
    assert cli.main(["maintainer", "wake"]) == 5
    assert [args for args, _ in fake.calls] == [["store", "maintainer", "wake"]]
