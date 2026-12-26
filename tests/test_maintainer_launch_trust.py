"""`_launch` on a START row: exit 0 with --trust, 4 (one mail), 5, and the rest."""

from __future__ import annotations

import pytest
from test_maintainer_changed import STORE, _trust, env, pager
from test_maintainer_start import NOW, _launched, _live_claim, _read, _row, seams, world

from sessiontools.maintainer import start

__all__ = ["env", "pager", "seams", "world"]  # fixtures, imported so pytest finds them here

RECEIPT = "session start: placed foobar+maintainer in tmux window 'maintainer' (@12) of session x\n"
MCP = "foobar+maintainer (pane %3, window @12) is on the MCP approval for NAME: press 1"
DLG = "foobar+maintainer (pane %3, window @12) is still on the trust dialog for /x: wait"


def _go(world, env, seams, answer, *, trusted=False, by="alice", sent=(True, "")):
    if trusted:
        _trust(env, world.folder)
    seams.waits = {STORE: ["ask-1"]}
    seams.by, seams.sent = by, sent
    seams.session_answer = answer
    row = _row(env)
    assert row.verdict == "START"
    return row, start.act(row, env, now=NOW)


def _untrusted(world, env, seams, answer, **kw):
    _trust(env)                                   # trusts nothing
    return _go(world, env, seams, answer, **kw)


def test_exit_0_with_trust_keeps_window_and_says_trusted(world, env, seams):
    row, out = _untrusted(world, env, seams, (0, RECEIPT, ""))
    assert "--trust" in row.line
    assert _read(env).window == "@12"
    assert out[-1].endswith(f"; Claude trusts {world.folder} now")


def test_exit_0_without_the_flag_is_as_today(world, env, seams):
    row, out = _go(world, env, seams, (0, RECEIPT, ""), trusted=True)
    assert "--trust" not in row.line
    assert "Claude trusts" not in out[-1] and out[-1].startswith("started ")


def test_exit_4_mcp_mails_once(world, env, seams, monkeypatch):
    _, out = _untrusted(world, env, seams, (4, RECEIPT, "x\n" + MCP + "\n\n"))
    f = _read(env)
    assert (f.window, f.mailed) == ("@12", True)
    assert len(seams.mails) == 1
    to, subject, body = seams.mails[0]
    assert (to, subject) == ("alice", "foobar's maintainer waits at a dialog")
    assert MCP in body and body.startswith("A start of foobar+maintainer stopped")
    assert f"session start left a dialog standing (exit 4): {MCP}" in out
    assert "mailed alice: a dialog stands" in out
    # the next arrival under the same claim: held past start_min, no second mail
    _live_claim(env, monkeypatch, NOW - 600)
    again = _row(env)
    assert again.held is not None
    assert start.act(again, env, now=NOW) == []
    assert len(seams.mails) == 1


def test_exit_4_answered_by_another_hand_sends_no_mail(world, env, seams, monkeypatch):
    # the folder reads untrusted when judged, trusted when read again
    _trust(env)
    seams.waits = {STORE: ["ask-1"]}
    seams.by, seams.sent = "alice", (True, "")

    def answer(args):
        _trust(env, world.folder)
        return 4, RECEIPT, DLG + "\n"
    seams.session_answer = answer
    row = _row(env)
    out = start.act(row, env, now=NOW)
    assert seams.mails == []
    assert (f"Claude trusts {world.folder} now: the dialog was answered by another hand; "
            "no mail") in out
    f = _read(env)
    assert (f.window, f.mailed) == ("@12", False)


def test_exit_4_trusted_but_mcp_still_mails(world, env, seams):
    _, out = _go(world, env, seams, (4, RECEIPT, MCP + "\n"), trusted=True)
    assert len(seams.mails) == 1 and "mailed alice: a dialog stands" in out


def test_exit_4_mail_not_sent(world, env, seams):
    _r, out = _untrusted(world, env, seams, (4, RECEIPT, MCP + "\n"),
                         sent=(False, "boom"))
    assert "could not mail alice (boom)" in out
    assert _read(env).mailed is False and _read(env).window == "@12"


def test_exit_5_keeps_window_no_mail(world, env, seams):
    _r, out = _untrusted(world, env, seams, (5, RECEIPT, "still waiting\n"))
    assert seams.mails == []
    f = _read(env)
    assert (f.window, f.mailed) == ("@12", False)
    assert out[-1] == ("session start is slow (exit 5): still waiting; its window "
                       "foobar:maintainer (@12) is kept, start 1")


@pytest.mark.parametrize("code", [6, 1])
def test_other_exits_are_a_failed_start_with_no_window(world, env, seams, code):
    _r, out = _untrusted(world, env, seams, (code, RECEIPT, "gone\n"))
    assert _launched(out) == [f"session start failed (exit {code}): gone; it counts as start 1"]
    assert _read(env).window is None and seams.mails == []
