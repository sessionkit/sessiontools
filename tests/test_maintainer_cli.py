"""`session maintainer`: the group, and the two verbs atom's hooks run.

Every seat here is FAKE. `privileged` reads a host settings file written
under the walled HOME conftest sets, with the FQDN lookup patched, so
nothing asks the network or reads live settings. `seat-status` is handed
its rows and seats through the listing's two seams; nothing reads the live
fleet.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from settings_support import host

from sessiontools import claude_code as cc
from sessiontools import cli, listing, snapshot
from sessiontools import operator as op_mod
from sessiontools.listing import Row
from sessiontools.maintainer import cli as mcli
from sessiontools.maintainer import privileged, seat_status, switch

THIS_HOST = "thishost"


@pytest.fixture(autouse=True)
def _walled(monkeypatch):
    """No operator, host name or FQDN from the caller or the network."""
    monkeypatch.delenv(op_mod.AGENT_OPERATOR_ADDR_ENV, raising=False)
    for name in op_mod.MAIL_HOST_ENVS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("ATOM_SEAT", raising=False)
    monkeypatch.setattr(op_mod, "_resolve_fqdn", lambda: "unrelated.invalid")
    monkeypatch.setattr(op_mod, "_resolve_hostname", lambda: "unrelated")


def _privileged(*names: str) -> None:
    """The host settings list NAMES as privileged, and nothing else."""
    home = Path(os.environ["HOME"])
    assert "no-home" in str(home), "the walled HOME, never the live one"
    d = host(home, "session")
    d.mkdir(parents=True, exist_ok=True)
    (d / "session.json").write_text(json.dumps({"operator": {"privileged": list(names)}}))


def _env(seat: str | None) -> dict[str, str]:
    env = {**os.environ, "SESSIONMAIL_HOST": THIS_HOST}
    if seat is not None:
        env["ATOM_SEAT"] = seat
    return env


# ---------- the group ----------------------------------------------------------

@pytest.mark.parametrize("argv", [[], ["-h"], ["--help"]])
def test_no_word_or_help_is_the_usage_on_stdout(argv, capsys):
    assert mcli.main(argv, {}) == 0
    out, err = capsys.readouterr()
    assert out == mcli.usage() and err == ""
    for sub in mcli.SUBS:
        assert sub in out


def test_an_unknown_word_is_one_line_and_the_usage_on_stderr(capsys):
    assert mcli.main(["frobnicate"], {}) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert err == "session maintainer: unknown subcommand 'frobnicate'\n" + mcli.usage()


def test_the_group_dispatches_only_through_subs(monkeypatch, capsys):
    """A row added to SUBS is reached; nothing else in cli.py is needed."""
    monkeypatch.setitem(mcli.SUBS, "seat-status-too", "sessiontools.maintainer.seat_status:build_parser")
    monkeypatch.setattr(seat_status, "main", lambda argv, env: 7 if argv == ["x"] else 0)
    assert mcli.main(["seat-status-too", "x"], {}) == 7


@pytest.mark.parametrize("sub,module", [("privileged", privileged),
                                        ("seat-status", seat_status)])
def test_each_sub_is_reached_through_session(sub, module, monkeypatch):
    seen = []
    monkeypatch.setattr(module, "main", lambda argv, env: seen.append(argv) or 5)
    assert cli.main(["maintainer", sub, "a", "b"]) == 5
    assert seen == [["a", "b"]]


def test_install_is_reached_through_session(monkeypatch):
    from sessiontools.maintainer import install
    monkeypatch.setattr(install, "main", lambda argv, env: 6 if argv == ["--dry-run"] else 0)
    assert cli.main(["maintainer", "install", "--dry-run"]) == 6


def test_session_maintainer_with_no_word_is_the_group_usage(capsys):
    assert cli.main(["maintainer"]) == 0
    assert capsys.readouterr().out == mcli.usage()


# ---------- privileged -------------------------------------------------------

@pytest.mark.parametrize("seat", [None, "", "   "])
def test_no_seat_is_the_operators_own_shell(seat, capsys):
    _privileged("alice")
    assert privileged.main([], _env(seat)) == 0
    assert capsys.readouterr().out == "privileged: no seat\n"


def test_a_listed_seat_is_privileged(capsys):
    _privileged("alice")
    assert privileged.main([], _env(" alice ")) == 0
    assert capsys.readouterr().out == "privileged: alice\n"


def test_a_listed_seat_at_this_host_is_privileged(capsys):
    _privileged("alice")
    assert privileged.main([], _env(f"alice@{THIS_HOST}")) == 0
    assert capsys.readouterr().out == f"privileged: alice@{THIS_HOST}\n"


def test_a_listed_seat_at_another_host_is_not(capsys):
    _privileged("alice")
    assert privileged.main([], _env("alice@elsewhere")) == 1
    assert capsys.readouterr().out == "not privileged: alice@elsewhere\n"


def test_a_seat_not_listed_is_not_privileged(capsys):
    _privileged("alice")
    assert privileged.main(["ignored"], _env("bob")) == 1
    assert capsys.readouterr().out == "not privileged: bob\n"


def test_an_address_listed_as_given_is_privileged(capsys):
    _privileged("bob@elsewhere")
    assert privileged.main([], _env("bob@elsewhere")) == 0
    assert capsys.readouterr().out == "privileged: bob@elsewhere\n"


def test_a_seat_listed_by_its_address_at_this_host_is_privileged(capsys):
    """atom gives the bare seat; the list may hold the operator's address."""
    _privileged(f"alice@{THIS_HOST}")
    assert privileged.main([], _env("alice")) == 0
    assert capsys.readouterr().out == "privileged: alice\n"


def test_a_seat_listed_by_its_address_at_another_host_is_not(capsys):
    _privileged("alice@elsewhere")
    assert privileged.main([], _env("alice")) == 1
    assert capsys.readouterr().out == "not privileged: alice\n"


@pytest.mark.parametrize("listed,seat", [
    ("alice", f"alice@{THIS_HOST}"),
    ("alice", f"alice@{THIS_HOST}.tail.example"),
    (f"alice@{THIS_HOST}", "alice"),
    (f"alice@{THIS_HOST}.tail.example", "alice"),
    (f"alice@{THIS_HOST}.tail.example", f"ALICE@{THIS_HOST}"),
])
def test_the_short_host_and_the_name_under_it_are_both_this_host(listed, seat, monkeypatch):
    """Where the FQDN is a name under the short host (a tailnet name),
    `host_part` is that FQDN, and the short name is not under it: the test
    is against the short host, which takes both."""
    monkeypatch.setattr(op_mod, "_resolve_fqdn", lambda: f"{THIS_HOST}.tail.example")
    env = _env(seat)
    assert op_mod.host_part(env) == f"{THIS_HOST}.tail.example"
    _privileged(listed)
    assert privileged.main([], env) == 0


def test_a_name_that_only_starts_like_this_host_is_another_host(capsys):
    _privileged("alice")
    assert privileged.main([], _env(f"alice@{THIS_HOST}er")) == 1
    _privileged(f"alice@{THIS_HOST}er")
    assert privileged.main([], _env("alice")) == 1


# ---------- seat-status ------------------------------------------------------

def _row(sid: str, name: str, pane: str | None, busy: bool = False) -> Row:
    s = cc.Session(id=sid, harness=cc.HARNESS, busy=busy, updated_at=1.0, pid=4000,
                   name=name, raw_status="busy" if busy else "idle", started_at=1.0)
    return Row(session=s, repo="store", tmux_socket="default", tmux_pane=pane, started=1.0)


@pytest.fixture
def fleet(monkeypatch):
    """Hand seat-status its rows and their seats; record how it asked."""
    state: dict = {"rows": [], "seats": {}, "asked": []}

    def rows(want_context, fresh=False, env=None, **_):
        state["asked"].append((want_context, fresh, env))
        return state["rows"]

    def seats(found, env=None):
        assert found is state["rows"]
        return state["seats"]

    monkeypatch.setattr(snapshot, "rows", rows)
    monkeypatch.setattr(listing, "seats", seats)
    return state


def test_seat_of_is_the_store_plus_maintainer():
    assert seat_status.seat_of("foobar") == "foobar+maintainer"


def test_a_live_maintainer_seat_is_exit_0_and_one_line(fleet, capsys):
    other = _row("aaaaaaaa-0000", "foobar+web", "%3")
    mine = _row("bbbbbbbb-0000", "foobar+maintainer", "%12", busy=True)
    fleet["rows"] = [other, mine]
    fleet["seats"] = {"aaaaaaaa-0000": "foobar+web", "bbbbbbbb-0000": "foobar+maintainer"}
    env = {"X": "1"}
    switch.write(True, "a test", env)
    assert seat_status.live_seat("foobar", env) is mine
    assert seat_status.main(["foobar"], env) == 0
    assert capsys.readouterr().out == "bbbbbbbb foobar+maintainer busy pane %12\n"
    assert fleet["asked"][-1] == (False, True, env)


def test_a_live_seat_with_no_pane_says_dash(fleet, capsys):
    fleet["rows"] = [_row("cccccccc-0000", "foobar+maintainer", None)]
    fleet["seats"] = {"cccccccc-0000": "foobar+maintainer"}
    switch.write(True, "a test", {})
    assert seat_status.main(["foobar"], {}) == 0
    assert capsys.readouterr().out == "cccccccc foobar+maintainer idle pane -\n"


def test_no_live_seat_is_exit_1(fleet, capsys):
    switch.write(True, "a test", {})
    assert seat_status.live_seat("foobar", {}) is None
    assert seat_status.main(["foobar"], {}) == 1
    assert capsys.readouterr().out == "no live seat foobar+maintainer\n"


def test_another_stores_maintainer_is_not_this_ones(fleet, capsys):
    switch.write(True, "a test", {})
    fleet["rows"] = [_row("dddddddd-0000", "foobar+maintainer", "%4")]
    fleet["seats"] = {"dddddddd-0000": "atomkit+maintainer"}
    assert seat_status.main(["foobar"], {}) == 1
    assert capsys.readouterr().out == "no live seat foobar+maintainer\n"


def test_seat_status_wants_a_store(capsys):
    with pytest.raises(SystemExit) as e:
        seat_status.main([], {})
    assert e.value.code == 2
