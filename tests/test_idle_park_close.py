"""The idle tick closes a park_close seat at its park (fresh-seat s4a).

`decide` and `parked` are called directly with hand-built `Parked`,
`park.Record` and `park.Check`; the class and the nudge use test_reap_idle's rig.
"""

from __future__ import annotations

import hashlib
import json
import os

import pytest
from test_reap import NOW
from test_reap_idle import MIN, Idle, T, checks, rig, session_layer  # noqa: F401

from sessiontools import idle, park, reap

PARKED_AT = NOW - 10
LINE_TREE = "tree FAIL: tree why"


def record(cur=None, *, at=PARKED_AT, hearing=None, digest=None, **words):
    return park.Record("s1", at, at, "last work: x", checks(**words), promises={"declared": "none"},
                       hearing_until=hearing, note_digest=digest)


def parked_of(now_words=None, rec_words=None, *, hearing=None, stands=True, ok=True, at=PARKED_AT,
              digest=None):
    rec = record(at=at, hearing=hearing, digest=digest, **(rec_words or {}))
    return idle.Parked(ok, "parked clean", rec, checks(**(now_words or {})), park.Facts(), stands)


def no_turns(_at):
    return 0


def run(p, *, state=None, now=NOW, turns=no_turns, key=True, t=T):
    return idle.decide(t, p, now - 3600, now, state, turns, park_close=key)


def clock(at):
    return park.clock(at)


def test_clean_standing_park_closes_at_once():
    j = run(parked_of())
    assert j.word == reap.CLOSE
    assert j.why == f"parked {clock(PARKED_AT)}; tree and work clean; park_close"


def test_close_min_is_not_waited_for():
    t = idle.Times(close_min=50, nudge_min=40, unparked="close", mail_to=None)
    assert run(parked_of(), t=t).word == reap.CLOSE


def test_open_promises_do_not_hold_it():
    p = parked_of({"promises": park.FAIL}, ok=False)
    j = run(p)
    assert j.word == reap.CLOSE and j.why.endswith("park_close")



def test_mail_unknown_and_promises_open_at_the_park_close():
    """As a real maintainer park reads: only tree and work hold the close.
    Every other record in this file is PASS throughout."""
    words = {"mail": park.UNKNOWN, "promises": park.FAIL}
    j = run(parked_of(words, words, ok=False))
    assert j.word == reap.CLOSE
    assert j.why == f"parked {clock(PARKED_AT)}; tree and work clean; park_close"

def test_unclean_at_the_park_is_kept_and_told_nothing(rig, capsys):  # noqa: F811
    p = parked_of({"tree": park.FAIL}, {"tree": park.FAIL}, ok=False, digest="d")
    j = run(p)
    assert j.word == reap.KEEP and j.state is None and j.unclean is None
    assert j.why == f"parked {clock(PARKED_AT)} unclean, its store told; {LINE_TREE}"
    row = rig.seat()
    rig.cls.key = lambda sid: True
    cs = checks(tree=park.FAIL)
    rec = park.Record(row.session.id, NOW - 600, NOW - 600, "x", cs, promises={"declared": "none"},
                      hearing_until=NOW - 60)
    rig.parks[row.session.id] = (rec, "", park.Facts(), cs)
    rc, out, _ = rig.main(capsys, "--nudge", "--yes")
    assert rc == 0 and "KEEP" in out and rig.sent == []


def test_unclean_at_the_park_and_clean_now_is_kept():
    p = parked_of({}, {"tree": park.FAIL}, digest="d")
    j = run(p)
    assert j.word == reap.KEEP and j.state is None and j.unclean is None
    assert j.why == (f"parked {clock(PARKED_AT)} unclean, its store told; "
                     "tree and work clean now")


def test_unclean_work_at_the_park_and_clean_now_is_kept():
    assert run(parked_of({}, {"work": park.UNKNOWN}, digest="d")).word == reap.KEEP


def test_unclean_at_the_park_with_no_note_says_its_store_was_not_told():
    j = run(parked_of({"tree": park.FAIL}, {"tree": park.FAIL}, ok=False))
    assert j.word == reap.KEEP
    assert j.why == f"parked {clock(PARKED_AT)} unclean, its store not told; {LINE_TREE}"


def test_through_the_rig_unclean_at_the_park_and_clean_now_is_not_closed(rig, capsys):  # noqa: F811
    row = rig.seat()
    rig.cls.key = lambda sid: True
    rec = park.Record(row.session.id, NOW - 600, NOW - 600, "x", checks(tree=park.FAIL),
                      promises={"declared": "none"}, hearing_until=None, note_digest="d")
    rig.parks[row.session.id] = (rec, "", park.Facts(), checks())
    rc, out, _ = rig.main(capsys, "--nudge", "--yes")
    assert rc == 0 and "KEEP" in out and "clean now" in out
    assert rig.act.closed == [] and rig.sent == []


def test_clean_at_the_park_unclean_since_sleeps_before_hearing_until():
    p = parked_of({"tree": park.FAIL}, hearing=NOW + 300, ok=False)
    j = run(p)
    assert j.word == reap.KEEP and "asleep until" in j.why
    assert j.why == (f"parked {clock(PARKED_AT)}; unclean since, asleep until "
                     f"{clock(NOW + 300)}; {LINE_TREE}")


@pytest.mark.parametrize("hearing", [NOW, NOW - 600])
def test_at_hearing_until_and_after_it_nudges(hearing):
    j = run(parked_of({"tree": park.FAIL}, hearing=hearing, ok=False))
    assert j.word == idle.NUDGE and j.unclean == LINE_TREE
    assert j.state is not None and j.state.nudge_digest == idle.unclean_digest(LINE_TREE)
    assert j.state.nudged_at == NOW


def test_the_same_line_again_is_kept_as_nudged():
    p = parked_of({"tree": park.FAIL}, hearing=NOW - 600, ok=False)
    st = run(p).state
    j = run(p, state=st, now=NOW + 60)
    assert j.word == reap.KEEP and "nudged" in j.why and j.unclean is None
    assert j.why.startswith(f"parked {clock(PARKED_AT)}; unclean since, nudged ")


def test_a_different_failing_line_nudges_again():
    st = run(parked_of({"tree": park.FAIL}, hearing=NOW - 600, ok=False)).state
    p = parked_of({"work": park.FAIL}, hearing=NOW - 600, ok=False)
    j = run(p, state=st)
    assert j.word == idle.NUDGE and j.unclean == "work FAIL: work why"


def test_no_hearing_until_unclean_since_nudges():
    j = run(parked_of({"tree": park.FAIL}, hearing=None, ok=False))
    assert j.word == idle.NUDGE


def test_a_turn_of_its_own_since_the_park_decides_as_today():
    for p in (parked_of(), parked_of({"tree": park.FAIL}, hearing=NOW - 600, ok=False)):
        assert run(p, turns=lambda at: 1) == run(p, turns=lambda at: 1, key=False)


def test_a_park_that_does_not_stand_decides_as_today():
    p = parked_of(stands=False)
    assert run(p) == run(p, key=False)
    assert run(p).word == reap.KEEP


def test_the_key_off_keeps_a_fresh_park_until_close_min():
    j = run(parked_of(), key=False)
    assert j.word == reap.KEEP and "closes at" in j.why


def test_parked_stands_for_clean_and_open_promises_not_for_no_record(tmp_path, monkeypatch, rig):  # noqa: F811
    monkeypatch.setenv("HOME", str(tmp_path))
    row = rig.seat()
    sid = row.session.id
    cs = checks()
    rec = park.Record(sid, PARKED_AT, PARKED_AT, "x", cs, promises={"declared": "none"})
    reads = rig.cls.reads
    rig.parks[sid] = (rec, "", park.Facts(), cs)
    assert idle.parked(row.session, {}, None, reads).stands is True
    cs2 = checks(promises=park.FAIL)
    rig.parks[sid] = (rec, "", park.Facts(), cs2)
    p = idle.parked(row.session, {}, None, reads)
    assert p.stands is True and p.parked is False
    rig.never_parked(row)
    assert idle.parked(row.session, {}, None, reads).stands is False


def test_read_state_and_the_digest(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSIONS_DIR", str(tmp_path))
    env = dict(os.environ)
    d = tmp_path / "s1"
    d.mkdir()
    base = {"v": 1, "idle_start": 1.0, "nudged_at": 2.0, "told_at": None, "asked_at": None}
    (d / "idle.json").write_text(json.dumps(base))
    assert idle.read_state("s1", env) == idle.State(1.0, 2.0)
    (d / "idle.json").write_text(json.dumps({**base, "nudge_digest": 5}))
    assert idle.read_state("s1", env) is None
    idle.write_state("s1", idle.State(1.0, 2.0, None, None, "abc"), env)
    assert idle.read_state("s1", env).nudge_digest == "abc"
    assert json.loads((d / "idle.json").read_text())["v"] == 1


def test_unclean_digest_is_sha256_hex():
    assert idle.unclean_digest("x") == hashlib.sha256(b"x").hexdigest()


def test_the_class_reads_the_key_and_a_failing_read_is_off():
    c = idle.Class()
    c.key = lambda sid: True
    assert c.park_close_of("a") is True

    def boom(sid):
        raise OSError("x")
    c.key = boom
    assert c.park_close_of("a") is False


def standing(rig, **now_words):  # noqa: F811
    row = rig.seat(pane="%7", socket="st146-x")
    sid = row.session.id
    rec = park.Record(sid, NOW - 600, NOW - 600, "x", checks(), promises={"declared": "none"},
                      hearing_until=NOW - 60)
    rig.parks[sid] = (rec, "", park.Facts(), checks(**now_words))
    return row


def test_through_the_rig_the_key_in_the_session_layer_closes(rig, capsys):  # noqa: F811
    row = standing(rig)
    rig.cls.reads.env = dict(os.environ)
    session_layer(row.session.id, {"idle": {"close_min": 50, "park_close": True}})
    rc, out, _ = rig.main(capsys)
    assert rc == 0 and "CLOSE" in out and "park_close" in out
    line = next(ln for ln in out.splitlines() if "CLOSE" in ln)
    assert line.rstrip().endswith("park_close")


def test_through_the_rig_an_unclean_since_park_mails_once(rig, capsys):  # noqa: F811
    row = standing(rig, tree=park.FAIL)
    rig.cls.key = lambda sid: True
    rc, _out, _ = rig.main(capsys, "--nudge", "--yes")
    assert rc == 0 and len(rig.sent) == 1
    assert LINE_TREE in rig.sent[0][2] and rig.sent[0][1] == idle.UNCLEAN_SUBJECT
    assert idle.UNCLEAN_SUBJECT != idle.NUDGE_SUBJECT and len(idle.UNCLEAN_SUBJECT) <= 69
    assert rig.state(row).nudge_digest == idle.unclean_digest(LINE_TREE)
    rig.main(capsys, "--nudge", "--yes")
    assert len(rig.sent) == 1


def test_the_unclean_nudge_asks_for_a_park_and_no_change():
    # s12, 13 Dec: told to "save or remove it" first, a seat ran rm on a file
    # it had not written and parked clean; the store was told nothing.
    body = idle.unclean_body("foobar-12", LINE_TREE)
    assert LINE_TREE in body and "session park" in body
    assert "Change no file" in body and "do not save, move or remove" in body
    for words in (idle.UNCLEAN_SUBJECT.lower(), body.lower()):
        assert "save or remove it" not in words and "save it or remove it" not in words
    assert "change nothing" in idle.UNCLEAN_SUBJECT
