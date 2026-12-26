"""The starter reads moves and the last seat's clean park (s6b).

The world, the seams and the helpers are test_maintainer_start's. A park
record is written with `park.write` into the session folder of the claim's
`sessionId`, under the env fixture's own HOME.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from test_maintainer_changed import STORE, env, pager
from test_maintainer_start import (
    NOW,
    _gone_claim,
    _host,
    _one,
    _start_file,
    seams,
    world,
)

from sessiontools import idle, park, settings
from sessiontools.maintainer import start

__all__ = ["env", "pager", "seams", "world"]  # fixtures, imported so pytest finds them

SID = "5e55a0a1-0000-4000-8000-000000000001"
SEAT = "foobar+maintainer"


def _checks(**words) -> tuple[park.Check, ...]:
    return tuple(park.Check(n, words.get(n, park.PASS), "x") for n in park.CHECK_NAMES)


def _park(env, parked_at, *, shown=None, sid=SID, hearing_until=None, **words) -> None:
    folder = settings.session_dir(sid, env)
    folder.mkdir(parents=True, exist_ok=True)
    park.write(park.Record(sid, float(parked_at), float(parked_at), "x", _checks(**words),
                           hearing_until=hearing_until, shown=shown), env)


def _gone(env, claimed, sid=SID) -> None:
    """A claim taken at CLAIMED by session SID whose holder is gone."""
    _gone_claim(env, claimed)
    from sessiontools.start import holders
    claim = holders.claim_paths(SEAT, env)[1]
    data = json.loads(claim.read_text())
    if sid is not None:
        data["sessionId"] = sid
    claim.write_text(json.dumps(data))


def _hhmm(at) -> str:
    return start._hhmm(at)


# ---------- waited -------------------------------------------------------------

def test_waited_reads_moves(env, seams):
    seams.atom_answer = (0, json.dumps([{"store": "a", "asks": ["x@h"], "moves": ["m@h"]}]), "")
    assert start.waited(env, dry_run=True) == ({"a": ["x@h"]}, {"a": ["m@h"]}, {})


def test_row_with_no_moves_key_is_as_today(env, seams):
    seams.waits = {"a": ["x@h"]}
    assert start.waited(env, dry_run=True) == ({"a": ["x@h"]}, {"a": []}, {})
    assert start.waiting(env, dry_run=True) == ({"a": ["x@h"]}, {})


@pytest.mark.parametrize("moves", ["m@h", [1], None, {"m": 1}])
def test_moves_not_a_list_fails(env, seams, moves):
    seams.atom_answer = (0, json.dumps([{"store": "a", "asks": [], "moves": moves}]), "")
    with pytest.raises(start.AtomFailed, match="not the JSON it promises"):
        start.waited(env, dry_run=True)


# ---------- the judge ----------------------------------------------------------

@pytest.mark.parametrize("kind", ["review", "decision", "merge"])
def test_three_dry_runs_start_on_one_move(world, env, seams, kind):
    at = NOW - 600
    _start_file(env, at=at, attempt=1)
    _gone(env, at + 5)
    _park(env, at + 60, shown=())
    mid = f"{kind}-1@hub"
    seams.atom_answer = (0, json.dumps([{"store": STORE, "asks": [], "moves": [mid]}]), "")
    row = _one(env)
    lines = start.show(row, env)
    assert f"  start file  spent (parked {_hhmm(at + 60)})" in lines
    assert f"  moves       1  <{mid}>" in lines
    assert f"  verdict     START: 1 move waits and no seat holds {SEAT}" in lines
    assert row.parked == at + 60


def _shown_world(env, seams, moves, *, shown, **words):
    at = NOW - 600
    _start_file(env, at=at, attempt=1)
    _gone(env, at + 5)
    _park(env, at + 60, shown=shown, **words)
    seams.atom_answer = (0, json.dumps(
        [{"store": STORE, "asks": ["ask-1@h"], "moves": moves}]), "")
    return at + 60


def test_every_id_shown_at_a_clean_park_is_nothing(world, env, seams):
    parked = _shown_world(env, seams, ["move-1@h"], shown=("<ask-1@h>", "<move-1@h>"),
                          mail=park.UNKNOWN, promises=park.FAIL)
    row = _one(env)
    assert (row.verdict, row.why) == (
        "NOTHING", f"its last seat parked on these at {_hhmm(parked)}")
    assert seams.tmux == 0


def test_one_new_id_starts(world, env, seams):
    _shown_world(env, seams, ["move-1@h", "move-2@h"], shown=("<ask-1@h>", "<move-1@h>"),
                 mail=park.UNKNOWN, promises=park.FAIL)
    row = _one(env)
    assert (row.verdict, row.why) == (
        "START", f"1 ask and 2 moves wait and no seat holds {SEAT}")


def test_unclean_park_holds_nothing_back(world, env, seams):
    _shown_world(env, seams, ["move-1@h"], shown=None, work=park.FAIL)
    row = _one(env)
    assert (row.start, row.verdict, row.parked) == ("spent", "START", None)


def test_clean_park_with_no_shown_holds_nothing_back(world, env, seams):
    """A clean park that kept no ids (an older record, a read that failed):
    its start is spent, and whatever waits starts a seat."""
    parked = _shown_world(env, seams, ["move-1@h"], shown=None,
                          mail=park.UNKNOWN, promises=park.FAIL)
    row = _one(env)
    assert (row.start, row.verdict, row.parked) == (
        f"spent (parked {_hhmm(parked)})", "START", parked)


@pytest.mark.parametrize("attempt", [1, 2])
def test_short_stage_closed_by_its_park_is_spent(world, env, seams, attempt):
    _host(env, {"start_min": 3})
    at = NOW - 60
    _start_file(env, at=at, attempt=attempt)
    _gone(env, at + 5)
    _park(env, at + 50, shown=())
    seams.waits = {STORE: ["ask-1@h"]}
    row = _one(env)
    assert (row.start, row.verdict, row.attempt, row.gone) == (
        f"spent (parked {_hhmm(at + 50)})", "START", 1, None)


def test_park_before_this_start_does_not_count(world, env, seams):
    at = NOW - 600
    _start_file(env, at=at, attempt=1)
    _gone(env, at + 5)
    _park(env, at - 1, shown=("<ask-1@h>",))
    seams.waits = {STORE: ["ask-1@h"]}
    row = _one(env)
    assert (row.start, row.verdict, row.parked) == ("spent", "START", None)


def test_claim_before_this_start_does_not_count(world, env, seams):
    at = NOW - 600
    _start_file(env, at=at, attempt=1)
    _gone(env, at - 5)
    _park(env, at + 60, shown=("<ask-1@h>",))
    seams.waits = {STORE: ["ask-1@h"]}
    row = _one(env)
    assert (row.start, row.verdict, row.attempt, row.parked) == (
        "failed (attempt 1)", "START", 2, None)


def test_record_that_does_not_parse_is_none(world, env, seams):
    at = NOW - 600
    _start_file(env, at=at, attempt=1)
    _gone(env, at + 5)
    _park(env, at + 60, shown=("<ask-1@h>",))
    park.record_path(SID, env).write_text("{broken")
    seams.waits = {STORE: ["ask-1@h"]}
    row = _one(env)
    assert (row.start, row.verdict, row.parked) == ("spent", "START", None)
    assert start.last_park({"sessionId": SID}, env) is None


def test_claim_without_session_id_is_todays_rules(world, env, seams):
    at = NOW - 600
    _start_file(env, at=at, attempt=1)
    _gone(env, at + 5, sid=None)
    _park(env, at + 60, shown=("<ask-1@h>",))
    seams.waits = {STORE: ["ask-1@h"]}
    row = _one(env)
    assert (row.start, row.verdict, row.parked) == ("spent", "START", None)
    assert start.last_park(None, env) is None
    assert start.last_park({"sessionId": ""}, env) is None


def test_no_start_file_reads_the_park(world, env, seams):
    _gone(env, NOW - 600)
    _park(env, NOW - 300, shown=("ask-1@h",))
    seams.waits = {STORE: ["<ask-1@h>"]}
    row = _one(env)
    assert (row.start, row.verdict, row.why) == (
        "none", "NOTHING", f"its last seat parked on these at {_hhmm(NOW - 300)}")
    assert "  start file  none" in start.show(row, env)


@pytest.mark.parametrize("until,asleep", [(NOW + 60, True), (NOW, False), (NOW - 1, False)])
def test_seat_asleep_before_its_hearing_returns(world, env, seams, until, asleep):
    _park(env, NOW - 120, shown=(), hearing_until=until)
    seams.waits = {STORE: ["ask-1@h"]}
    seams.row = SimpleNamespace(session=SimpleNamespace(id=SID),
                                to_dict=lambda now: {"short": SID[:8]})
    row = _one(env)
    want = (f"its seat parked at {park.clock(NOW - 120)}, asleep until {park.clock(until)}; "
            "the tick closes it") if asleep else f"its seat is live ({SID[:8]})"
    assert (row.verdict, row.why) == ("NOTHING", want)



def test_an_unclean_park_asleep_is_not_closed_by_the_tick(world, env, seams):
    _park(env, NOW - 120, shown=(), hearing_until=NOW + 60, tree=park.FAIL)
    seams.waits = {STORE: ["ask-1@h"]}
    seams.row = SimpleNamespace(session=SimpleNamespace(id=SID),
                                to_dict=lambda now: {"short": SID[:8]})
    row = _one(env)
    assert (row.verdict, row.why) == (
        "NOTHING",
        f"its seat parked at {park.clock(NOW - 120)}, asleep until {park.clock(NOW + 60)}")

def test_act_keeps_a_parked_start_file(world, env, seams, capsys):
    at = NOW - 600
    path = _start_file(env, at=at, attempt=1)
    _gone(env, at + 5)
    _park(env, at + 60, shown=("<ask-1@h>",))
    seams.waits = {STORE: ["ask-1@h"]}
    row = _one(env)
    assert row.verdict == "NOTHING" and row.start.startswith("spent (parked ")
    assert start.act(row, env, now=NOW) == []
    assert path.exists() and json.loads(path.read_text())["at"] == at


@pytest.mark.parametrize("asks,moves,said", [
    (2, 0, "2 asks wait"), (0, 1, "1 move waits"), (0, 3, "3 moves wait"),
    (1, 2, "1 ask and 2 moves wait"), (2, 1, "2 asks and 1 move wait"),
])
def test_start_why_counts_asks_and_moves(world, env, seams, asks, moves, said):
    seams.atom_answer = (0, json.dumps([{
        "store": STORE, "asks": [f"a{i}@h" for i in range(asks)],
        "moves": [f"m{i}@h" for i in range(moves)]}]), "")
    row = _one(env)
    assert (row.verdict, row.why) == ("START", f"{said} and no seat holds {SEAT}")


def test_mail_lists_the_moves(world, env, seams):
    row = start.Row(STORE, ["a@h"], moves=["m@h"], held=700, holder="claim pid 1")
    seams.sent = (True, "")
    start._mail(row, start.StartFile(NOW, 1, None, False), env)
    body = seams.mails[0][2]
    assert "Waiting: 1\n  <a@h>\nMoves: 1\n  <m@h>\n" in body


def test_parked_clean():
    def rec(checks):
        return park.Record("s", 1.0, 1.0, "x", checks)
    for mail in park.WORDS:
        for promises in park.WORDS:
            assert idle.parked_clean(rec(_checks(mail=mail, promises=promises)))
    assert not idle.parked_clean(None)
    assert not idle.parked_clean(rec(_checks(work=park.FAIL)))
    no_tree = tuple(c for c in _checks() if c.name != "tree")
    assert not idle.parked_clean(rec(no_tree))

