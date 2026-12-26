"""`session maintainer starter on|off|status`: the host's starter switch, and
what obeys it (`start`, `seat-status`). Every seat is FAKE: the operator's
privileged list is a host settings file under the env's own HOME, with the
FQDN lookup patched, as test_maintainer_cli does.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from settings_support import host
from test_maintainer_changed import env, pager
from test_maintainer_start import NO, PANE_PATH, STORE, seams, world

from sessiontools import cli
from sessiontools import operator as op_mod
from sessiontools.maintainer import cli as mcli
from sessiontools.maintainer import install, parts, seat_status, start, starter, switch

__all__ = ["env", "pager", "seams", "world"]  # fixtures, imported so pytest finds them

AT = "2026-12-07T00:10:28+11:00"


@pytest.fixture(autouse=True)
def _walled(monkeypatch):
    monkeypatch.delenv(op_mod.AGENT_OPERATOR_ADDR_ENV, raising=False)
    for name in op_mod.MAIL_HOST_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("ATOM_SEAT", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_AGENT", raising=False)
    monkeypatch.setattr(op_mod, "_resolve_fqdn", lambda: "unrelated.invalid")
    monkeypatch.setattr(op_mod, "_resolve_hostname", lambda: "unrelated")


#: What the fake `parts` answer: tmux's global PATH, and one part, ok.
PANE = PANE_PATH                     # the seams fixture's fake answers the same
OK = parts.Part("tmux", parts.OK, "/pane/bin/tmux")


@pytest.fixture(autouse=True)
def _parts_ok(monkeypatch):
    """Every part ok, so `on` and `status` reach no real tmux."""
    monkeypatch.setattr(parts, "check", lambda env, stores: [OK])
    monkeypatch.setattr(parts, "pane_path", lambda env: PANE)


def _privileged(env, *names: str) -> None:
    d = host(Path(env["HOME"]), "session")
    d.mkdir(parents=True, exist_ok=True)
    (d / "session.json").write_text(json.dumps({"operator": {"privileged": list(names)}}))


def _as(env, seat=None, agent=None) -> dict[str, str]:
    out = {**env, "SESSIONMAIL_HOST": "thishost"}
    if seat is not None:
        out["ATOM_SEAT"] = seat
    if agent is not None:
        out["CLAUDE_CODE_AGENT"] = agent
    return out


def _status(env, capsys) -> list[str]:
    capsys.readouterr()
    assert starter.main(["status"], env) == 0
    return capsys.readouterr().out.splitlines()


# ---------- status -------------------------------------------------------------

def test_no_file_is_off_and_no_store_is_said(env, capsys):
    assert _status(env, capsys) == ["starter off  never turned on here",
                                    "store  none set up here", f"pane PATH  {PANE}",
                                    "ok    tmux  /pane/bin/tmux"]
    assert not switch.path(env).exists()


def test_a_store_set_up_is_listed_under_the_first_line(world, env, capsys):
    assert _status(env, capsys) == ["starter off  never turned on here", f"store  {STORE}",
                                    f"pane PATH  {PANE}", "ok    tmux  /pane/bin/tmux"]


# ---------- on and off ---------------------------------------------------------

def test_on_with_no_seat_is_by_a_caller_with_no_seat(env, capsys):
    assert starter.main(["on"], _as(env)) == 0
    data = json.loads(switch.path(env).read_text())
    assert data["on"] is True and data["by"] == switch.NO_SEAT
    first = _status(env, capsys)[0]
    assert first.startswith("starter on  by a caller with no seat at ")
    assert first.endswith(data["at"])


def test_on_by_a_privileged_seat_is_by_that_seat(env, capsys):
    _privileged(env, "alice")
    assert starter.main(["on"], _as(env, seat=" alice ")) == 0
    assert json.loads(switch.path(env).read_text())["by"] == "alice"
    assert capsys.readouterr().out.startswith("starter on  by alice at ")


def test_a_seat_not_privileged_is_refused_and_the_switch_stays_off(env, capsys):
    _privileged(env, "alice")
    capsys.readouterr()
    assert starter.main(["on"], _as(env, seat="bob")) == 2
    out, err = capsys.readouterr()
    assert (out, err) == ("", "refused: bob is not privileged here (session operator)\n")
    assert not switch.path(env).exists()
    assert switch.read(env).on is False


def test_the_agent_env_is_the_caller_when_no_atom_seat(env, capsys):
    _privileged(env, "alice")
    assert starter.caller_seat(_as(env, agent=" bob ")) == "bob"
    assert starter.caller_seat(_as(env, seat="  ", agent="bob")) == "bob"
    assert starter.caller_seat(_as(env, seat="alice", agent="bob")) == "alice"
    assert starter.main(["on"], _as(env, agent="bob")) == 2
    assert not switch.path(env).exists()
    assert starter.main(["on"], _as(env, agent="alice")) == 0


def test_off_is_gated_as_on_is(env, capsys):
    _privileged(env, "alice")
    assert starter.main(["on"], _as(env, seat="alice")) == 0
    before = switch.path(env).read_bytes()
    assert starter.main(["off"], _as(env, seat="bob")) == 2
    assert switch.path(env).read_bytes() == before
    assert switch.read(env).on is True
    assert starter.main(["off"], _as(env, seat="alice")) == 0
    assert switch.read(env).on is False


@pytest.mark.parametrize("first,second", [("on", "on"), ("off", "off")])
def test_the_same_word_twice_is_already_and_the_file_is_untouched(env, capsys, first, second):
    if first == "off":                        # off is "already" only after an off was written
        assert starter.main(["on"], _as(env)) == 0
    assert starter.main([first], _as(env)) == 0
    before = switch.path(env).read_bytes()
    capsys.readouterr()
    assert starter.main([second], _as(env)) == 0
    assert capsys.readouterr().out.startswith(f"starter {second} (already)  by ")
    assert switch.path(env).read_bytes() == before


def test_off_when_never_turned_on_writes_an_off(env, capsys):
    assert starter.main(["off"], _as(env)) == 0
    assert json.loads(switch.path(env).read_text())["on"] is False
    assert capsys.readouterr().out.startswith("starter off  by a caller with no seat at ")


def test_an_unwritable_file_is_exit_1_and_says_where(env, capsys, monkeypatch):
    def boom(path, text):
        raise OSError("disk full")
    from sessiontools.maintainer import changed
    monkeypatch.setattr(changed, "_write_atomic", boom)
    assert starter.main(["on"], _as(env)) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert err == f"session maintainer starter on: cannot write {switch.path(env)} (disk full)\n"


@pytest.mark.parametrize("text", [
    "not json", "[1]", '{"on": "yes", "by": "a", "at": "b"}',
    '{"on": true, "at": "b"}', '{"on": true, "by": "a"}', '{"on": true, "by": 1, "at": "b"}',
])
def test_a_file_that_is_not_the_switch_reads_off(env, capsys, text):
    p = switch.path(env)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    sw = switch.read(env)
    assert sw.on is False and sw.by is None
    first = _status(env, capsys)[0]
    assert first.startswith("starter off  its file ") and "cannot be read" in first
    assert "session maintainer starter on or off writes it again" in first


def test_the_switch_round_trips_through_its_file(env):
    sw = switch.write(True, "alice", env, at=AT)
    assert sw == switch.Switch(True, "alice", AT, "")
    assert switch.read(env) == sw
    assert switch.first_line(sw) == f"starter on  by alice at {AT}"
    assert switch.first_line(sw, already=True) == f"starter on (already)  by alice at {AT}"


# ---------- the starter obeys --------------------------------------------------

def test_off_with_a_store_prints_the_off_line_and_does_nothing(world, env, seams, capsys):
    seams.waits = {STORE: ["ask-1"]}
    seams.session_answer = seams.dead = seams.closes = seams.by = seams.sent = NO
    capsys.readouterr()
    assert start.main([], env) == 0
    assert capsys.readouterr() == (switch.OFF_LINE + "\n", "")
    assert (seams.atom, seams.session, seams.tmux, seams.live) == ([], [], 0, [])


def test_a_corrupt_switch_file_starts_nothing_either(world, env, seams, capsys):
    p = switch.path(env)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{")
    seams.waits = {STORE: ["ask-1"]}
    capsys.readouterr()
    assert start.main([], env) == 0
    assert capsys.readouterr().out == switch.OFF_LINE + "\n"
    assert seams.atom == []


def test_turned_on_the_starter_goes_on(world, env, seams, capsys):
    switch.write(True, "a test", env)
    capsys.readouterr()
    assert start.main([], env) == 0
    assert seams.atom == [["store", "maintainer", "waiting", "--format", "json"]]
    assert switch.OFF_LINE not in capsys.readouterr().out


def test_no_store_prints_nothing_and_the_switch_is_not_read(env, seams, capsys, monkeypatch):
    def no(env):
        raise AssertionError("the switch is not read")
    monkeypatch.setattr(switch, "read", no)
    assert start.main([], env) == 0
    assert capsys.readouterr() == ("", "")
    assert seams.atom == []


def test_the_dry_run_says_off_then_shows_the_block(world, env, seams, capsys):
    capsys.readouterr()
    assert start.main(["--dry-run"], env) == 0
    assert capsys.readouterr().out == (
        switch.OFF_LINE + "\n"
        "foobar\n"
        "  waiting     0\n"
        "  holder      not read\n"
        "  start file  not read\n"
        "  verdict     NOTHING: nothing waits\n")


# ---------- seat-status --------------------------------------------------------

def test_seat_status_says_the_starter_is_off_on_both_lines(env, capsys, monkeypatch):
    monkeypatch.setattr(seat_status, "live_seat", lambda store, env=None: None)
    assert seat_status.main(["foobar"], env) == 1
    assert capsys.readouterr().out == "no live seat foobar+maintainer; starter is off\n"

    class D:
        def to_dict(self, now):
            return {"short": "abcd1234", "name": "foobar+maintainer", "state": "idle",
                    "tmux_pane": "%1"}
    monkeypatch.setattr(seat_status, "live_seat", lambda store, env=None: D())
    assert seat_status.main(["foobar"], env) == 0
    assert capsys.readouterr().out == "abcd1234 foobar+maintainer idle pane %1; starter is off\n"


def test_seat_status_is_as_it_was_when_on(env, capsys, monkeypatch):
    switch.write(True, "a test", env)
    monkeypatch.setattr(seat_status, "live_seat", lambda store, env=None: None)
    assert seat_status.main(["foobar"], env) == 1
    assert capsys.readouterr().out == "no live seat foobar+maintainer\n"


# ---------- install, the group -------------------------------------------------

def test_install_leaves_the_switch_off(tmp_path, env):
    env = {**env, "ATOMNOTE_HOOKS": str(tmp_path / "hooks"),
           "AGENTS_DIR": str(tmp_path / "agents")}
    assert install.main([], env) == 0
    assert not switch.path(env).exists()
    assert switch.read(env).on is False


def test_starter_is_a_sub_and_in_the_usage():
    assert mcli.SUBS["starter"] == "sessiontools.maintainer.starter:build_parser"
    assert "starter" in mcli.usage()
    assert "starter on|off|status" in Path(cli.__file__).read_text()


def test_the_group_reaches_starter(env, capsys):
    assert mcli.main(["starter", "status"], env) == 0
    assert capsys.readouterr().out.splitlines()[0] == "starter off  never turned on here"


def test_the_word_is_one_of_on_off_status(capsys):
    with pytest.raises(SystemExit) as e:
        starter.main(["maybe"], {})
    assert e.value.code == 2
