"""`idle.park_close`: a clean park in such a seat sleeps its hearing (park.py).

Fake seats in a temp tree, as test_park_verb.py; the pager is a seam that
records its calls. Nothing runs `pager`, reads real config or mails.
"""

from __future__ import annotations

import json
import os

import pytest
from test_park_verb import PARK_AT, SID, Home

from sessiontools import idle, park


@pytest.fixture
def home(tmp_path) -> Home:
    return Home(tmp_path)


def layer(h: Home, doc: dict) -> None:
    d = h.sessions / SID / "settings"
    d.mkdir(parents=True, exist_ok=True)
    (d / "session.json").write_text(json.dumps(doc))


class Pager:
    def __init__(self, answer=(0, "")):
        self.calls: list[list[str]] = []
        self.answer = answer

    def __call__(self, argv, env):
        self.calls.append(list(argv))
        return self.answer


def go(h: Home, capsys, pager, *argv, now=PARK_AT):
    for sid in (SID,):
        h.transcript(sid)
    code = park.main(list(argv) or ["--no-promises"], env=h.env, rows=lambda: h.rows,
                     table=lambda: h.table, now=now, listeners=lambda: __import__(
                         "sessiontools.claude_code", fromlist=["x"]).DEFAULT_LISTENERS,
                     own_pid=999_999, pager=pager)
    return code, capsys.readouterr().out


def data(h: Home) -> dict:
    return json.loads(h.record.read_text())


def hear(out: str) -> list[str]:
    return [ln for ln in out.splitlines() if ln.startswith("hearing")]


def on(h: Home) -> None:
    layer(h, {"idle": {"park_close": True}})


def test_key_off_no_call_no_line_no_time(home, capsys):
    pager = Pager()
    layer(home, {"idle": {"close_min": 50}})
    _, out = go(home, capsys, pager)
    assert pager.calls == [] and hear(out) == []
    assert data(home)["hearing_until"] is None


def test_clean_park_sleeps(home, capsys):
    on(home)
    pager = Pager()
    _, out = go(home, capsys, pager)
    until = PARK_AT + 180
    assert pager.calls == [["pager", "focus", "sleep", "--until", park.stamp(until)]]
    assert hear(out) == [f"hearing   off   until {park.clock(until)}"]
    assert data(home)["hearing_until"] == until


def test_tree_fail_no_call(home, capsys):
    on(home)
    (home.task / "worktree" / "dirty.txt").write_text("x")
    pager = Pager()
    _, out = go(home, capsys, pager)
    assert pager.calls == []
    assert hear(out)[0].startswith("hearing   on    tree FAIL: ")
    assert data(home)["hearing_until"] is None


def test_work_fail_no_call(home, capsys):
    on(home)
    home.shell("sleep 500")
    pager = Pager()
    _, out = go(home, capsys, pager)
    assert pager.calls == []
    assert hear(out)[0].startswith("hearing   on    work FAIL: ")



def test_a_missing_check_is_not_clean_no_call(home, capsys, monkeypatch):
    on(home)
    real = park.run_checks
    monkeypatch.setattr(park, "run_checks", lambda world, promises: tuple(
        c for c in real(world, promises) if c.name != "work"))
    pager = Pager()
    go(home, capsys, pager)
    assert pager.calls == []
    assert data(home)["hearing_until"] is None


def test_parked_clean_reads_tree_and_work_alone():
    def checks(**words):
        return tuple(park.Check(n, words.get(n, park.PASS), "x") for n in park.CHECK_NAMES)
    for word in park.WORDS:
        assert park.parked_clean(checks(claim=word, mail=word, promises=word))
    assert not park.parked_clean(checks(tree=park.FAIL))
    assert not park.parked_clean(checks(work=park.UNKNOWN))
    assert not park.parked_clean(tuple(c for c in checks() if c.name != "work"))
    assert not park.parked_clean(())

def test_second_park_keeps_the_sleep(home, capsys):
    on(home)
    pager = Pager()
    go(home, capsys, pager)
    first = data(home)["hearing_until"]
    _, out = go(home, capsys, pager, now=PARK_AT + 60)
    assert len(pager.calls) == 1
    assert data(home)["hearing_until"] == first
    assert hear(out) == [f"hearing   off   until {park.clock(first)}"]


def test_pager_refused(home, capsys):
    on(home)
    pager = Pager((2, "refused: x\nmore"))
    _, out = go(home, capsys, pager)
    assert hear(out) == ["hearing   on    sleep failed: refused: x"]
    assert data(home)["hearing_until"] is None


def test_unreadable_settings_no_sleep_and_the_line_says_so(home, capsys):
    """The seat's own layer is not JSON: the key counts as on, nothing
    sleeps, and the park and --check both say why."""
    d = home.sessions / SID / "settings"
    d.mkdir(parents=True, exist_ok=True)
    (d / "session.json").write_text("{not json")
    pager = Pager()
    _, out = go(home, capsys, pager)
    said = hear(out)
    assert len(said) == 1, out
    assert said[0].startswith("hearing   on    settings unreadable (") and said[0].endswith(")"), said
    assert pager.calls == [] and data(home)["hearing_until"] is None
    before = home.record.read_bytes()
    _, out = go(home, capsys, pager, "--check", now=PARK_AT + 5)
    assert hear(out) == said
    assert pager.calls == [] and home.record.read_bytes() == before


def test_check_reads_and_writes_nothing(home, capsys):
    on(home)
    pager = Pager()
    go(home, capsys, pager)
    before = home.record.read_bytes()
    until = data(home)["hearing_until"]
    n = len(pager.calls)
    _, out = go(home, capsys, pager, "--check", now=PARK_AT + 5)
    assert hear(out) == [f"hearing   off   until {park.clock(until)}"]
    assert len(pager.calls) == n and home.record.read_bytes() == before
    _, out = go(home, capsys, pager, "--check", now=PARK_AT + 200)
    assert hear(out) == [f"hearing   on    since {park.clock(until)}"]
    assert len(pager.calls) == n and home.record.read_bytes() == before


def test_park_close_is_the_boolean_true_only(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSIONS_DIR", str(tmp_path))
    for sid, doc, want in (("a", {"idle": {"park_close": True}}, True),
                           ("b", {"idle": {"park_close": "true"}}, False),
                           ("c", {"idle": {"park_close": 1}}, False),
                           ("d", {"maintainer": {}}, False)):
        d = tmp_path / sid / "settings"
        d.mkdir(parents=True)
        (d / "session.json").write_text(json.dumps(doc))
        assert idle.park_close(sid, os.environ) is want, sid


def test_parse_hearing_until(home, capsys):
    on(home)
    go(home, capsys, Pager())
    body = data(home)
    del body["hearing_until"]
    rec, why = park.parse(json.dumps(body), SID)
    assert rec is not None and rec.hearing_until is None, why
    body["hearing_until"] = "x"
    rec, why = park.parse(json.dumps(body), SID)
    assert rec is None and "hearing_until is not a time" in why


def test_json_carries_the_line(home, capsys):
    on(home)
    _, out = go(home, capsys, Pager(), "--no-promises", "--json")
    assert json.loads(out)["hearing"] == \
        f"hearing   off   until {park.clock(PARK_AT + 180)}"
    layer(home, {})
    _, out = go(home, capsys, Pager(), "--no-promises", "--json", now=PARK_AT + 500)
    assert json.loads(out)["hearing"] is None
