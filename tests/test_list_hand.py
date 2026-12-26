"""seat-hand S1: `session list` says a seat's HAND - `up`, `finished`,
`settled`, `parked` or none - read at render time from `hand.json` and
`park.json` in its session dir, and from its transcript's turns."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from sessiontools import listing, park, procs, tmux
from sessiontools.procs import Proc

START = "Sun Jun  9 17:00:00 2030"
T0 = procs.parse_ctime(START)
NOW = T0 + 3600
CWD = "/seat-hand-fleet/seat"
BOB, ALICE = "73f2f616-aaaa", "a907dd33-bbbb"


@pytest.fixture
def fleet(tmp_path, monkeypatch):
    """Two live sidecars (bob busy, alice idle), each with a session dir
    under tmp_path, and a transcript reader that serves TURNS[sid] and
    counts its calls."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    cars = tmp_path / "sidecars"
    cars.mkdir()
    monkeypatch.setenv("SESSION_SIDECAR_DIR", str(cars))
    monkeypatch.setenv("SESSIONS_DIR", str(tmp_path / "sessions"))
    listing.repo_name.cache_clear()

    def car(pid, sid, status, name):
        (cars / f"{pid}.json").write_text(json.dumps({
            "pid": pid, "sessionId": sid, "agent": name, "name": name, "status": status,
            "updatedAt": (NOW - 600) * 1000, "startedAt": T0 * 1000, "procStart": START,
            "cwd": CWD, "version": "2.1.283"}))
        (tmp_path / "sessions" / sid).mkdir(parents=True)
    car(100, BOB, "busy", "bob")
    car(200, ALICE, "idle", "alice")
    table = {100: Proc(100, 10, T0), 10: Proc(10, 1, T0),
             200: Proc(200, 20, T0), 20: Proc(20, 1, T0), 1: Proc(1, 0, T0)}
    monkeypatch.setattr(procs, "table", lambda: table)
    monkeypatch.setattr(tmux, "pane_index", lambda: {10: ("default", "%11"), 20: ("work", "%4")})

    turns: dict[str, list[float] | None] = {BOB: [], ALICE: []}
    calls: list[str] = []

    def read_turn_after(sid, cwd, at, env=None):
        calls.append(sid)
        ats = turns.get(sid)
        if ats is None:
            return None
        return any(t > at for t in ats)
    monkeypatch.setattr(park, "read_turn_after", read_turn_after)

    class Fleet:
        root = tmp_path
    Fleet.turns, Fleet.calls = turns, calls
    return Fleet


def _park(sid, at, clean=True):
    """A park record for SID at AT, as `park.write` writes one: every check
    PASS when CLEAN, else the first one FAIL."""
    checks = tuple(park.Check(name, park.PASS if clean or i else park.FAIL, "checked")
                   for i, name in enumerate(park.CHECK_NAMES))
    park.write(park.Record(sid, at, at - 10, "work ended", checks))
    assert park.read(park.record_path(sid), sid)[0].clean is clean


def _hand(fleet, sid, body):
    path = fleet.root / "sessions" / sid / listing.HAND_FILE
    path.write_text(body if isinstance(body, str) else json.dumps(body))


def _hand_of(sid):
    row = next(r for r in listing.rows() if r.session.id == sid)
    return listing.hand_of(row)


def test_the_words():
    assert listing.HAND_FILE == "hand.json"
    assert listing.HAND_WORDS == ("up", "finished", "settled", "parked")


def test_a_clean_park_with_no_turn_after_is_settled(fleet):
    _park(BOB, NOW - 100)
    fleet.turns[BOB] = [NOW - 500]
    assert _hand_of(BOB) == ("settled", None)


def test_an_unclean_park_is_parked(fleet):
    _park(BOB, NOW - 100, clean=False)
    assert _hand_of(BOB) == ("parked", None)


def test_a_turn_after_the_park_clears_it(fleet):
    _park(BOB, NOW - 100)
    fleet.turns[BOB] = [NOW - 50]
    assert _hand_of(BOB) == (None, None)


def test_an_unreadable_transcript_counts_as_worked(fleet):
    _park(BOB, NOW - 100)
    fleet.turns[BOB] = None
    assert _hand_of(BOB) == (None, None)


def test_up_stays_up_with_a_turn_after_it_and_beats_a_clean_park(fleet):
    _park(BOB, NOW - 10)
    _hand(fleet, BOB, {"v": 1, "word": "up", "why": "need a key", "at": NOW - 100})
    fleet.turns[BOB] = [NOW - 50]
    assert _hand_of(BOB) == ("up", "need a key")


def test_finished_newer_than_the_park_wins(fleet):
    _park(BOB, NOW - 200)
    _hand(fleet, BOB, {"v": 1, "word": "finished", "why": "shipped", "at": NOW - 100})
    assert _hand_of(BOB) == ("finished", "shipped")


def test_finished_older_than_the_park_loses(fleet):
    _park(BOB, NOW - 100, clean=False)
    _hand(fleet, BOB, {"v": 1, "word": "finished", "why": "shipped", "at": NOW - 200})
    assert _hand_of(BOB) == ("parked", None)


def test_finished_with_a_turn_after_is_null(fleet):
    _hand(fleet, BOB, {"v": 1, "word": "finished", "why": None, "at": NOW - 200})
    fleet.turns[BOB] = [NOW - 100]
    assert _hand_of(BOB) == (None, None)
    fleet.turns[BOB] = [NOW - 300]
    assert _hand_of(BOB) == ("finished", None)


@pytest.mark.parametrize("body", [
    {"v": 2, "word": "up", "why": None, "at": NOW - 100},
    {"v": 1, "word": "waiting", "why": None, "at": NOW - 100},
    {"v": 1, "word": "up", "why": None, "at": True},
    {"v": 1, "word": "up", "why": 7, "at": NOW - 100},
    {"v": True, "word": "up", "why": None, "at": NOW - 100},
    "not json {",
    "[1]",
])
def test_a_bad_hand_file_is_ignored(fleet, body):
    _hand(fleet, BOB, body)
    assert listing.read_hand(BOB) is None
    assert _hand_of(BOB) == (None, None)
    _hand(fleet, BOB, {"v": 1, "word": "up", "why": None, "at": NOW - 100})
    assert listing.read_hand(BOB) == ("up", None, NOW - 100)       # the same seat, a good file


def test_no_candidate_reads_no_transcript(fleet):
    assert listing.hands(listing.rows()) == {BOB: (None, None), ALICE: (None, None)}
    assert fleet.calls == []
    _park(BOB, NOW - 100)
    assert listing.hands(listing.rows()) == {BOB: ("settled", None), ALICE: (None, None)}
    assert fleet.calls == [BOB]                                     # once, and only bob


def _column(out: str, name: str) -> dict[str, str]:
    """NAME's cell per SHORT, split as awk splits: on runs of blanks."""
    lines = out.splitlines()
    i = lines[0].split().index(name)
    return {ln.split()[0]: ln.split()[i] for ln in lines[2:]}


def test_the_table_has_a_hand_column(fleet):
    _park(BOB, NOW - 100)
    out = listing.render_table(listing.rows(), now=NOW)
    header = out.splitlines()[0].split()
    assert header[header.index("STATUS") + 1:header.index("STATE") + 1] == ["HAND", "STATE"]
    assert _column(out, "HAND") == {BOB[:8]: "settled", ALICE[:8]: "-"}


def test_idle_with_children_does_not_shift_hand(fleet):
    found = listing.rows()
    found = [replace(r, session=replace(r.session, busy=False, turn_ended_at=NOW - 30))
             if r.session.id == BOB else r for r in found]
    assert found[0].session.state == "idle with children"
    out = listing.render_table(found, now=NOW,
                               hand_of_row={BOB: ("parked", None), ALICE: (None, None)})
    assert _column(out, "HAND") == {BOB[:8]: "parked", ALICE[:8]: "-"}
    assert "idle with children" in out


def test_json_rows_carry_hand_and_hand_why(fleet):
    _hand(fleet, ALICE, {"v": 1, "word": "up", "why": "which branch?", "at": NOW - 100})
    rows = {r["session_id"]: r for r in json.loads(listing.render_json(listing.rows(), now=NOW))}
    assert (rows[ALICE]["hand"], rows[ALICE]["hand_why"]) == ("up", "which branch?")
    assert (rows[BOB]["hand"], rows[BOB]["hand_why"]) == (None, None)
    keys = list(rows[BOB])
    assert keys[keys.index("state") + 1:keys.index("state") + 3] == ["hand", "hand_why"]
