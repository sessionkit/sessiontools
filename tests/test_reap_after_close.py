"""Reap runs the starter once after a park close and says its last line."""

from __future__ import annotations

import json
import os

import pytest
from test_reap import NOW, Fleet
from test_reap_act import swap
from test_reap_idle import MIN, Idle, checks, rig, session_layer  # noqa: F401

from sessiontools import park, reap
from sessiontools.maintainer import start

PARKED_AT = NOW - 600
BASE = {"at": 5, "attempt": 2, "window": "w:1", "mailed": True, "gone": 7}


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    return tmp_path


def path():
    return start.start_path("foobar", dict(os.environ))


def put(doc):
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(doc if isinstance(doc, str) else json.dumps(doc))
    return p


def load():
    return json.loads(path().read_text())


class Starter:
    def __init__(self, answer=(0, "", "")):
        self.answer, self.calls = answer, 0

    def __call__(self, env):
        self.calls += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def go(rig, name="foobar+maintainer", *args, shown=("<a@x>",), clean=True, answer=(0, "", "")):  # noqa: F811
    row = rig.seat(name=name, pane="%7", socket="st146-x")
    sid = row.session.id
    session_layer(sid, {"seat": name, "idle": {"close_min": 50, "park_close": True}})
    cs = checks() if clean else checks(tree=park.FAIL)
    rec = park.Record(sid, PARKED_AT, PARKED_AT, "x", cs, promises={"declared": "none"},
                      hearing_until=NOW - 60, shown=shown)
    rig.parks[sid] = (rec, "", park.Facts(), cs)
    rig.cls.key = lambda s: True
    st = Starter(answer)
    rig.act.world.starter = st
    return row, st


def whys(rig, capsys):  # noqa: F811
    rc, out, _ = rig.main(capsys, "--yes", "--json")
    acts = [r["act"] for r in json.loads(out) if r["act"]]
    return rc, acts


def test_closed_starts_once(rig, capsys):  # noqa: F811
    put(BASE)
    _, st = go(rig)
    rc, out = whys(rig, capsys)
    assert rc == 0 and out[0]["outcome"] == reap.CLOSED and len(rig.act.closed) == 1
    assert st.calls == 1 and load() == BASE
    assert out[0]["why"].endswith("; starter ran: nothing started")


@pytest.mark.parametrize("name", ["doctor", "foobar+reviewer"])
def test_other_seats_are_left_alone(rig, capsys, name):  # noqa: F811
    put(BASE)
    _, st = go(rig, name)
    _, out = whys(rig, capsys)
    assert out[0]["outcome"] == reap.CLOSED and st.calls == 0 and load() == BASE
    assert "starter" not in out[0]["why"]


def test_a_keep_runs_nothing(rig, capsys):  # noqa: F811
    put(BASE)
    _, st = go(rig, clean=False)
    _, out = whys(rig, capsys)
    assert out == [] and st.calls == 0 and load() == BASE


def test_a_failed_starter_still_closes(rig, capsys):  # noqa: F811
    put(BASE)
    _, st = go(rig, answer=(1, "", "\nboom\nmore\n"))
    rc, out = whys(rig, capsys)
    assert out[0]["outcome"] == reap.CLOSED and rc == 0 and st.calls == 1
    assert out[0]["why"].endswith("starter failed (exit 1): boom")


def test_a_raising_starter_still_closes(rig, capsys):  # noqa: F811
    put(BASE)
    _, st = go(rig, answer=RuntimeError("x"))
    rc, out = whys(rig, capsys)
    assert out[0]["outcome"] == reap.CLOSED and rc == 0 and st.calls == 1
    assert out[0]["why"].endswith("starter failed (RuntimeError)")


def test_no_start_file_still_starts(rig, capsys):  # noqa: F811
    _, st = go(rig)
    _, out = whys(rig, capsys)
    assert out[0]["why"].endswith("starter ran: nothing started") and st.calls == 1
    assert not path().exists()


def test_without_yes_nothing_runs(rig, capsys):  # noqa: F811
    put(BASE)
    _, st = go(rig)
    rig.main(capsys)
    assert st.calls == 0 and load() == BASE


def test_a_plain_run_says_the_starter_under_the_close(rig, capsys):  # noqa: F811
    put(BASE)
    go(rig)
    _, out, _ = rig.main(capsys, "--yes")
    lines = out.splitlines()
    at = next(i for i, ln in enumerate(lines) if ln.startswith("closed "))
    assert lines[at + 1] == "  starter ran: nothing started"


def test_a_plain_run_of_another_seat_says_no_more(rig, capsys):  # noqa: F811
    put(BASE)
    go(rig, "doctor")
    _, out, _ = rig.main(capsys, "--yes")
    assert "starter" not in out


LAST = ("sell: removed its start file: spent\n"
        "sell: started sell+maintainer in sell:maintainer (@7), start 1\n\n")


def test_starter_last_line_is_said(rig, capsys):  # noqa: F811
    go(rig, answer=(0, LAST, ""))
    want = "starter ran: sell: started sell+maintainer in sell:maintainer (@7), start 1"
    _, out = whys(rig, capsys)
    assert out[0]["why"].endswith(want)
    other = Idle(Fleet())
    go(other, answer=(0, LAST, ""))
    _, text, _ = other.main(capsys, "--yes")
    assert f"  {want}" in text.splitlines()


def test_starter_that_started_nothing_says_so(rig, capsys):  # noqa: F811
    go(rig, answer=(0, "", ""))
    _, out = whys(rig, capsys)
    assert out[0]["why"].endswith("starter ran: nothing started")


SKIPPED = "foobar: SKIP: atom could not read its asks (foobar: no such box here)"


def test_a_skipped_store_is_said_after_nothing_started(rig, capsys):  # noqa: F811
    # atom's own stderr line rides beside the SKIP; only the SKIP is a clause.
    go(rig, answer=(0, "", f"atom: error: maintainer: foobar: no such box here\n{SKIPPED}\n"))
    _, out = whys(rig, capsys)
    assert out[0]["why"].endswith(f"starter ran: nothing started; {SKIPPED}")
    assert "atom: error" not in out[0]["why"]


def test_a_start_and_a_skip_are_both_said(rig, capsys):  # noqa: F811
    go(rig, answer=(0, LAST, f"{SKIPPED}\ngithub: SKIP: its folder is not there\n"))
    _, out = whys(rig, capsys)
    assert out[0]["why"].endswith(
        "starter ran: sell: started sell+maintainer in sell:maintainer (@7), start 1; "
        f"{SKIPPED}; github: SKIP: its folder is not there")


def test_refused_close_runs_no_starter(rig, capsys):  # noqa: F811
    row, st = go(rig)
    rig.act.after_list = lambda: swap(rig.fleet, row, busy=True, raw_status="busy",
                                      updated_at=NOW)
    rc, out = whys(rig, capsys)
    assert out[0]["outcome"] != reap.CLOSED and st.calls == 0 and rc == 1
    assert rig.act.closed == []


def test_no_start_file_is_written_by_a_close(rig, capsys):  # noqa: F811
    p = put('{"at": 5,  "gone":7}')
    before = p.read_bytes()
    go(rig)
    whys(rig, capsys)
    assert p.read_bytes() == before
    p.unlink()
    go(rig)
    rig.main(capsys, "--yes")
    assert not p.exists()
