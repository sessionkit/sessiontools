"""`session park` keeps the ids it was shown and names the moves (park.py)."""

from __future__ import annotations

import json

import pytest
from test_park_close import Pager, data
from test_park_note import Atom, go, note, seat, untracked
from test_park_verb import PARK_AT, SID, Home, human

from sessiontools import park


@pytest.fixture
def home(tmp_path) -> Home:
    return Home(tmp_path)


def answer(**fields) -> tuple[int, str, str]:
    """What `atom store maintainer waiting foobar --format json` prints for one row."""
    return 0, json.dumps([{"store": "foobar", **fields}]), ""


def row_atom(fields: dict) -> Atom:
    """An atom seam whose `waiting` answers that row for the store foobar."""
    return Atom(waiting=answer(**fields))


def test_clean_with_asks_and_move(home, capsys):
    seat(home)
    atom = row_atom({"asks": ["<a@x>", "<b@x>"], "moves": ["<m@x>"]})
    go(home, capsys, Pager(), atom)
    assert data(home)["shown"] == ["<a@x>", "<b@x>", "<m@x>"]
    assert len(atom.news) == 1
    assert atom.news[0]["title"] == "Parked with 2 asks untaken, 1 move unanswered"
    assert "untaken <a@x>" in atom.news[0]["body"]
    assert "unanswered <m@x>" in atom.news[0]["body"]


def test_move_only_bare_id(home, capsys):
    seat(home)
    atom = row_atom({"asks": [], "moves": ["m@x"]})
    go(home, capsys, Pager(), atom)
    assert atom.news[0]["title"] == "Parked with 1 move unanswered"
    assert "unanswered <m@x>" in atom.news[0]["body"]
    assert data(home)["shown"] == ["<m@x>"]


def test_no_moves_key(home, capsys):
    seat(home)
    atom = row_atom({"asks": ["<a@x>"]})
    go(home, capsys, Pager(), atom)
    assert atom.news[0]["title"] == "Parked with 1 ask untaken"
    assert data(home)["shown"] == ["<a@x>"]


def test_nothing_waits(home, capsys):
    seat(home)
    atom = row_atom({"asks": [], "moves": []})
    go(home, capsys, Pager(), atom)
    assert atom.news == []
    assert data(home)["shown"] == []


def test_same_id_in_both_once(home, capsys):
    seat(home)
    atom = row_atom({"asks": ["<a@x>"], "moves": ["a@x"]})
    go(home, capsys, Pager(), atom)
    assert data(home)["shown"] == ["<a@x>"]


def test_untracked_file_reads_nothing(home, capsys):
    seat(home)
    untracked(home, "F.txt")
    atom = row_atom({"asks": ["<a@x>"], "moves": ["<m@x>"]})
    go(home, capsys, Pager(), atom)
    assert [a for a, _ in atom.calls if a[:2] == ["store", "maintainer"]] == []
    assert data(home)["shown"] is None
    assert "unanswered" not in atom.news[0]["body"]


def test_waiting_exits_2(home, capsys):
    seat(home)
    atom = Atom(waiting=(2, "", "atom: error: boom\n"))
    _, out = go(home, capsys, Pager(), atom)
    assert data(home)["shown"] is None
    assert note(out) == ["note      fail  not read: exit 2: atom: error: boom"]


def test_key_off(home, capsys):
    seat(home, key=False)
    atom = row_atom({"asks": ["<a@x>"], "moves": ["<m@x>"]})
    go(home, capsys, Pager(), atom)
    assert data(home)["shown"] is None
    assert atom.calls == []


def test_moves_not_a_list(home, capsys):
    seat(home)
    atom = row_atom({"asks": ["<a@x>"], "moves": "x"})
    _, out = go(home, capsys, Pager(), atom)
    assert "not the JSON it promises" in note(out)[0]
    assert data(home)["shown"] is None and atom.news == []


def test_same_park_again_told_and_new_move_tells(home, capsys):
    seat(home)
    atom = row_atom({"asks": ["<a@x>"], "moves": ["<m@x>"]})
    go(home, capsys, Pager(), atom)
    _, out = go(home, capsys, Pager(), atom, now=PARK_AT + 60)
    assert len(atom.news) == 1
    assert note(out) == ["note      told  already"]
    assert data(home)["shown"] == ["<a@x>", "<m@x>"]
    atom.waiting = answer(asks=["<a@x>"], moves=["<m@x>", "<n@x>"])
    go(home, capsys, Pager(), atom, now=PARK_AT + 120)
    assert len(atom.news) == 2
    assert "unanswered <n@x>" in atom.news[1]["body"]
    assert data(home)["shown"] == ["<a@x>", "<m@x>", "<n@x>"]


def rec(**over) -> str:
    checks = tuple(park.Check(n, park.PASS, "ok") for n in park.CHECK_NAMES)
    d = park.Record(SID, 1.0, None, "x", checks).to_dict()
    d.pop("shown")
    d.update(over)
    return json.dumps(d)


def test_parse_shown():
    r, why = park.parse(rec(), SID)
    assert r is not None and r.shown is None
    r, _ = park.parse(rec(shown=["<a@x>"]), SID)
    assert r is not None and r.shown == ("<a@x>",)
    for bad in (5, [5]):
        r, why = park.parse(rec(shown=bad), SID)
        assert r is None and why == "shown is not a list of ids"


def test_untaken_two_values():
    def run(args, stdin, env):
        return 0, json.dumps([{"store": "st", "asks": ["<a@x>"], "moves": ["<m@x>"]}]), ""

    assert park.untaken("st", {}, run) == (["<a@x>"], None)
    assert park.waited("st", {}, run) == (["<a@x>"], ["<m@x>"], None)


def shown_lines(out: str) -> list[str]:
    return [ln for ln in out.splitlines() if ln.startswith("shown")]


def test_text_shows_each_id_after_note(home, capsys):
    seat(home)
    atom = row_atom({"asks": ["<a@x>"], "moves": ["<m@x>"]})
    _, out = go(home, capsys, Pager(), atom)
    assert shown_lines(out) == ["shown     <a@x>", "shown     <m@x>"]
    lines = out.splitlines()
    assert lines.index(note(out)[0]) < lines.index("shown     <a@x>")
    assert lines.index("shown     <a@x>") + 1 == lines.index("shown     <m@x>")


def test_text_shows_ids_when_told_already(home, capsys):
    seat(home)
    atom = row_atom({"asks": ["<a@x>"], "moves": ["<m@x>"]})
    go(home, capsys, Pager(), atom)
    _, out = go(home, capsys, Pager(), atom, now=PARK_AT + 60)
    assert note(out) == ["note      told  already"]
    assert shown_lines(out) == ["shown     <a@x>", "shown     <m@x>"]


def test_text_no_shown_when_not_read(home, capsys):
    seat(home, key=False)
    _, out = go(home, capsys, Pager(), row_atom({"asks": ["<a@x>"]}))
    assert shown_lines(out) == []


def test_text_no_shown_when_nothing_waits(home, capsys):
    seat(home)
    _, out = go(home, capsys, Pager(), row_atom({"asks": [], "moves": []}))
    assert shown_lines(out) == []


def test_json_has_no_new_key(home, capsys):
    seat(home)
    atom = row_atom({"asks": ["<a@x>"], "moves": ["<m@x>"]})
    _, out = go(home, capsys, Pager(), atom, "--no-promises", "--json")
    doc = json.loads(out)
    assert doc["record"]["shown"] == ["<a@x>", "<m@x>"]
    assert "shown" not in doc
    assert set(doc) == {"v", "session_id", "name", "parked", "why_not_parked", "turn",
                        "clean", "checks", "record", "hearing", "note"}


def test_check_shows_ids_of_a_park_that_holds(home, capsys):
    seat(home)
    atom = row_atom({"asks": ["<a@x>"], "moves": ["<m@x>"]})
    go(home, capsys, Pager(), atom)
    code, out = go(home, capsys, Pager(), atom, "--check", now=PARK_AT + 5)
    assert code == park.EXIT_CLEAN
    assert shown_lines(out) == ["shown     <a@x>", "shown     <m@x>"]


def test_check_after_a_turn_shows_no_ids(home, capsys):
    seat(home)
    atom = row_atom({"asks": ["<a@x>"], "moves": ["<m@x>"]})
    go(home, capsys, Pager(), atom)
    home.lines[SID].append(human(PARK_AT + 60))
    code, out = go(home, capsys, Pager(), atom, "--check", now=PARK_AT + 70)
    assert code == park.EXIT_NOT_PARKED
    assert out.startswith("parked: no")
    assert shown_lines(out) == []
