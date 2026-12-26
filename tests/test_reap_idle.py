"""`session reap --class idle`: the idle class (`idle`, design v5 piece 6).

Every seat is FAKE (test_reap's `Fleet`, test_reap_act's `Act`): injected
rows, a synthetic process table, and a close that only edits that table.
Park's reads are doubles; the session dirs are under the test's own
`$SESSIONS_DIR` (conftest). No mail is sent: `send` is a list.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_reap import NOW, Fleet
from test_reap_act import Act, log_lines

from sessiontools import idle, park, reap, role_settings, settings

MIN = 60
T = idle.Times(close_min=50, nudge_min=40, unparked="close", mail_to="tess")


def checks(**words: str) -> tuple[park.Check, ...]:
    return tuple(park.Check(n, words.get(n, park.PASS), f"{n} why") for n in park.CHECK_NAMES)


class Idle:
    """The idle class over a Fleet: each seat's times, park and mail."""

    def __init__(self, fleet: Fleet):
        self.fleet = fleet
        self.act = Act(fleet)
        self.times: dict[str, object] = {}
        self.parks: dict[str, tuple] = {}
        self.unread: dict[str, park.Unread] = {}
        self.actions: dict[str, dict] = {}
        self.asks: dict[str, object] = {}
        self.ask_reads: list[str] = []
        self.seats: dict[str, str | None] = {}
        self.sent: list[tuple[str, str, str]] = []
        self.senders: list[str | None] = []
        self.send_ok = (True, "")
        reads = idle.Reads(checks=lambda s, t, ls: self.parks[s.id],
                           unread=lambda sid: self.unread.get(sid, park.Unread(None)),
                           actions=lambda sid: self.actions.get(sid, {}),
                           asks=self._asks, seat=self._seat, env=dict(os.environ))
        self.cls = idle.Class(reads=reads, times=self._times)
        self.act.world.idle_class = self.cls
        self.act.world.send = self._send

    def _times(self, sid):
        got = self.times.get(sid)
        if isinstance(got, Exception):
            raise got
        return got

    def _asks(self, who):
        """WHO's asks to do (packet 3), as `atom asks --on WHO` answers: a
        list, or an exception to raise. Unnamed: one ask to take. Never the
        real `atom asks`: a test reads no store."""
        self.ask_reads.append(who)
        got = self.asks.get(who, [ONE_ASK])
        if isinstance(got, Exception):
            raise got
        return got

    def _seat(self, row):
        """ROW's seat word, as the live claim names it: rig.seats, else the
        row's name."""
        return self.seats.get(row.session.id, row.session.name)

    def _send(self, to, subject, body, sender=None):
        self.sent.append((to, subject, body))
        self.senders.append(sender)
        return self.send_ok

    def seat(self, name="foobar+maintainer", *, idle_min: float = 45, times=T, **kw):
        row = self.fleet.seat("/nowhere", name=name, idle=idle_min * MIN, **kw)
        sid = row.session.id
        (Path(os.environ["SESSIONS_DIR"]) / sid).mkdir(parents=True, exist_ok=True)
        if times is not None:
            self.times[sid] = times
        self.never_parked(row)
        return row

    def never_parked(self, row, turns=(), **words):
        self.parks[row.session.id] = (None, "never parked", park.Facts(
            turns=[park.TurnStart(at, "human") for at in turns]), checks(**words))

    def parked(self, row, *, ended_min_ago: float, parked_min_ago: float | None = None, **words):
        sid = row.session.id
        at = NOW - (ended_min_ago if parked_min_ago is None else parked_min_ago) * MIN
        cs = checks(**words)
        rec = park.Record(sid, at, NOW - ended_min_ago * MIN, "last work: x", cs,
                          promises={"declared": "none"})
        self.parks[sid] = (rec, "", park.Facts(), cs)

    def main(self, capsys, *argv):
        self.act.reads = 0
        self.cls.judged.clear()
        return self.act.main(["--class", "idle", *argv], capsys)

    def state(self, row):
        return idle.read_state(row.session.id, os.environ)


@pytest.fixture
def rig():
    return Idle(Fleet())


# --- who is in the class ----------------------------------------------------------------

def test_a_seat_with_no_close_min_of_its_own_is_not_listed(rig, capsys):
    rig.seat("pat", times=None)
    row = rig.seat()
    rc, out, _ = rig.main(capsys)
    assert rc == 0 and row.short in out and "pat" not in out


def test_no_member_idle_says_so(rig, capsys):
    rig.seat("pat", times=None)
    rc, out, _ = rig.main(capsys)
    assert rc == 0 and "No idle seat in the idle class." in out and "nothing was done" in out


def test_settings_that_cannot_be_read_keep_the_seat(rig, capsys):
    row = rig.seat()
    rig.times[row.session.id] = settings.SettingsError("bad json")
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and "KEEP" in out and "idle settings unreadable (SettingsError)" in out
    assert rig.act.closed == [] and rig.sent == []


def session_layer(sid: str, doc: dict) -> None:
    d = Path(os.environ["SESSIONS_DIR"]) / sid / "settings"
    d.mkdir(parents=True, exist_ok=True)
    (d / "session.json").write_text(json.dumps(doc))


def test_times_reads_the_seats_own_layers():
    session_layer("s1", {"idle": {"close_min": 50, "nudge_min": 40, "unparked": "close",
                                  "keep_mail_to": " tess "}})
    assert idle.times("s1", os.environ) == idle.Times(50, 40, "close", "tess")
    session_layer("s2", {"idle": {"close_min": 120}})
    assert idle.times("s2", os.environ) == idle.Times(120, None, "keep", None), \
        "unparked unset is keep: the side that closes less"
    session_layer("s3", {"idle": {"nudge_min": 40}})
    assert idle.times("s3", os.environ) is None, "close_min alone puts a seat in the class"
    session_layer("s4", {"idle": {"close_min": True}})
    assert idle.times("s4", os.environ) is None


def test_a_host_or_template_layer_never_puts_a_seat_in_the_class(monkeypatch):
    doc = {"idle": {"close_min": 50}}
    for layer, inside in (("template", False), ("host", False), ("agent", True),
                          ("seat", True), ("session", True)):
        monkeypatch.setattr(settings, "sources", lambda *a, _l=layer, **k: [
            settings.Source(_l, Path("/x/session.json"), doc)])
        assert (idle.times("s9", os.environ) is not None) is inside, layer


# --- parked ---------------------------------------------------------------------------

def test_a_parked_seat_closes_when_its_work_ended_close_min_ago(rig, capsys):
    row = rig.seat(pane="%7", socket="st146-x")
    rig.parked(row, ended_min_ago=51)
    rc, out, _ = rig.main(capsys, "--yes")
    assert rc == 0 and rig.act.closed == [("st146-x", "%7")]
    assert "close_min 50 reached" in out and f"closed {row.short}" in out
    [line] = log_lines()
    assert line.split("\t")[3] == "class:idle" and line.split("\t")[5] == "closed"


def test_a_parked_seat_is_kept_until_then_and_never_nudged(rig, capsys):
    row = rig.seat()
    rig.parked(row, ended_min_ago=49, parked_min_ago=45)
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and "KEEP" in out and "parked clean; closes at" in out
    assert rig.act.closed == [] and rig.sent == []


def test_the_close_counts_from_the_work_not_the_park(rig, capsys):
    """Parking buys no time: parked 5 minutes ago, work ended 51 ago."""
    row = rig.seat()
    rig.parked(row, ended_min_ago=51, parked_min_ago=5)
    _, out, _ = rig.main(capsys)
    assert "CLOSE" in out


def test_mail_that_rode_in_does_not_undo_a_park(rig, capsys):
    row = rig.seat()
    rig.parked(row, ended_min_ago=51, mail=park.FAIL)
    rig.unread[row.session.id] = park.Unread(None, ("a@x", "b@x"), (), ("<a@x>", "<b@x>"))
    rig.actions[row.session.id] = {"a@x": "ride", "b@x": "ride"}
    _, out, _ = rig.main(capsys)
    assert "CLOSE" in out and "parked; 2 unread rode in" in out


@pytest.mark.parametrize("action", ["wake", "start", "page", ""])
def test_unread_mail_the_pager_woke_for_undoes_a_park(rig, capsys, action):
    """`start` is the mail a maintainer is started for. `page` is a word
    this class has never seen: only an explicit ride lets a park stand."""
    row = rig.seat()
    rig.parked(row, ended_min_ago=51, mail=park.FAIL)
    rig.unread[row.session.id] = park.Unread(None, ("a@x", "b@x"), (), ("<a@x>", "<b@x>"))
    rig.actions[row.session.id] = {"a@x": "ride", "b@x": action}
    _, out, _ = rig.main(capsys)
    assert "CLOSE" not in out and "parked, but unread mail woke it: <b@x>" in out


def test_an_unread_id_with_no_verdict_line_counts_as_woke(rig, capsys):
    """Nothing says it rode. A tidy that skips unknown ids would close a
    seat on an ask it never saw (a planted id)."""
    row = rig.seat()
    rig.parked(row, ended_min_ago=51, mail=park.FAIL)
    rig.unread[row.session.id] = park.Unread(None, ("a@x", "planted@x"), (), ())
    rig.actions[row.session.id] = {"a@x": "ride"}
    _, out, _ = rig.main(capsys)
    assert "CLOSE" not in out and "unread mail woke it: <planted@x>" in out


def test_unread_mail_with_no_message_id_counts_as_woke(rig, capsys):
    row = rig.seat()
    rig.parked(row, ended_min_ago=51, mail=park.FAIL)
    rig.unread[row.session.id] = park.Unread(None, (), ("1.M2.host",), ("1.M2.host",))
    _, out, _ = rig.main(capsys)
    assert "CLOSE" not in out and "unread mail woke it: 1.M2.host" in out


def test_a_box_that_cannot_be_read_is_not_parked(rig, capsys):
    row = rig.seat()
    rig.parked(row, ended_min_ago=51, mail=park.UNKNOWN)
    rig.unread[row.session.id] = park.Unread(None, unknowns=("x unreadable (OSError)",))
    _, out, _ = rig.main(capsys)
    assert "CLOSE" not in out and "parked, mail unreadable" in out


@pytest.mark.parametrize("name", ["tree", "work", "claim", "promises"])
def test_any_other_check_not_at_pass_is_not_parked(rig, capsys, name):
    row = rig.seat()
    rig.parked(row, ended_min_ago=51, **{name: park.UNKNOWN})
    _, out, _ = rig.main(capsys)
    assert "CLOSE" not in out and f"parked, not clean ({name} UNKNOWN)" in out


def test_woke_reads_the_pagers_verdicts_last_line_wins():
    d = Path(os.environ["SESSIONS_DIR"]) / "v1" / "mail"
    d.mkdir(parents=True)
    (d / "verdicts").write_text(
        '{"message_id":"a@x","action":"wake"}\nnot json\n{"message_id":"<b@x>","action":"ride"}\n'
        '{"message_id":"a@x","action":"ride"}\n{"action":"wake"}\n')
    assert idle.woke("v1", os.environ) == {"a@x": "ride", "b@x": "ride"}
    assert idle.woke("none", os.environ) == {}


# --- not parked: the nudge ------------------------------------------------------------

def test_under_nudge_min_is_kept(rig, capsys):
    rig.seat(idle_min=39)
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and "KEEP" in out and "nudge at" in out and rig.sent == []


def test_a_dry_run_lists_the_nudge_and_sends_and_writes_nothing(rig, capsys):
    row = rig.seat(idle_min=41)
    rc, out, _ = rig.main(capsys)
    assert rc == 0 and "NUDGE" in out and "dry run: 0 would close, 1 to nudge, 0 kept" in out
    assert rig.sent == [] and rig.state(row) is None and log_lines() == []


def test_yes_alone_never_mails(rig, capsys):
    row = rig.seat(idle_min=41)
    rc, _, _ = rig.main(capsys, "--yes")
    assert rc == 0 and rig.sent == [] and rig.state(row) is None and rig.act.closed == []


def test_nudge_mails_the_session_box_once_and_records_the_idle_start(rig, capsys):
    row = rig.seat(idle_min=41)
    sid = row.session.id
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and f"nudged {row.short}" in out
    [(to, subject, body)] = rig.sent
    assert to == sid and subject == idle.NUDGE_SUBJECT and "session park" in body
    assert rig.senders == ["foobar+maintainer"]            # the seat it is about
    assert rig.state(row) == idle.State(NOW - 41 * MIN, NOW, None)
    assert log_lines()[0].split("\t")[5] == "nudged"
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")          # the next tick
    assert rc == 0 and len(rig.sent) == 1 and "closes at" in out


def test_a_nudge_that_cannot_be_sent_is_a_failure(rig, capsys):
    rig.seat(idle_min=41)
    rig.send_ok = (False, "message send exit 3")
    rc, out, _ = rig.main(capsys, "--nudge")
    assert rc == 1 and "nudge not sent: message send exit 3" in out


def test_a_seat_is_never_closed_un_nudged(rig, capsys):
    """A tick that began late: idle past close_min, never nudged."""
    rig.seat(idle_min=90)
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and rig.act.closed == [] and len(rig.sent) == 1 and "NUDGE" in out


# --- not parked: the close ------------------------------------------------------------

def nudged(rig, row, *, start_min_ago: float, nudged_min_ago: float, told: bool = False):
    idle.write_state(row.session.id, idle.State(NOW - start_min_ago * MIN,
                                                NOW - nudged_min_ago * MIN,
                                                NOW - MIN if told else None), os.environ)


def test_never_parked_closes_at_close_min_from_the_recorded_idle_start(rig, capsys):
    """The nudge's own turn does not count: the sidecar says idle 2 minutes
    (the nudge's turn just ended), the record says the spell began 51 ago."""
    row = rig.seat(idle_min=2, pane="%7", socket="st146-x")
    nudged(rig, row, start_min_ago=51, nudged_min_ago=10)
    rig.never_parked(row, turns=[NOW - 10 * MIN + 1])
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and rig.act.closed == [("st146-x", "%7")]
    assert "never parked, close_min 50 reached; tree and work clean" in out and rig.sent == []


def test_never_parked_is_kept_until_close_min(rig, capsys):
    row = rig.seat(idle_min=2)
    nudged(rig, row, start_min_ago=49, nudged_min_ago=9)
    rig.never_parked(row, turns=[NOW - 9 * MIN + 1])
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and rig.act.closed == [] and rig.sent == [] and "closes at" in out


def test_a_turn_of_its_own_after_the_nudge_starts_a_new_spell(rig, capsys):
    """Two turns since the nudge: its own, and one more. The old record is
    spent, so the seat is not closed on a spell that ended."""
    row = rig.seat(idle_min=2)
    nudged(rig, row, start_min_ago=120, nudged_min_ago=80)
    rig.never_parked(row, turns=[NOW - 80 * MIN + 1, NOW - 5 * MIN])
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and rig.act.closed == [] and rig.sent == [] and "nudge at" in out


def test_a_transcript_that_cannot_be_read_spends_the_record(rig, capsys):
    row = rig.seat(idle_min=2)
    nudged(rig, row, start_min_ago=120, nudged_min_ago=80)
    sid = row.session.id
    rig.parks[sid] = (None, "never parked", None, checks())
    rc, _out, _ = rig.main(capsys, "--yes")
    assert rc == 0 and rig.act.closed == []


@pytest.mark.parametrize("name", ["tree", "work"])
@pytest.mark.parametrize("word", [park.FAIL, park.UNKNOWN])
def test_unsaved_work_keeps_the_seat_and_tells_the_turner_on_once(rig, capsys, name, word):
    row = rig.seat(idle_min=2)
    nudged(rig, row, start_min_ago=51, nudged_min_ago=10)
    rig.never_parked(row, turns=[NOW - 10 * MIN + 1], **{name: word})
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and rig.act.closed == []
    [(to, subject, body)] = rig.sent
    assert to == "tess" and "foobar+maintainer" in subject
    assert rig.senders == ["foobar+maintainer"]            # the seat it is about
    assert f"{name} {word}: {name} why" in body, "the check's own line"
    assert f"told {row.short}" in out and rig.state(row).told_at == NOW
    rc, _, _ = rig.main(capsys, "--yes", "--nudge")            # the next tick
    assert rc == 0 and len(rig.sent) == 1, "once a spell"


def test_unparked_keep_keeps_a_clean_seat_and_tells(rig, capsys):
    row = rig.seat(idle_min=2, times=idle.Times(50, 40, "keep", "tess"))
    nudged(rig, row, start_min_ago=51, nudged_min_ago=10)
    rig.never_parked(row, turns=[NOW - 10 * MIN + 1])
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and rig.act.closed == [] and "unparked is keep" in out
    assert [to for to, _s, _b in rig.sent] == ["tess"]


def test_with_no_keep_mail_to_the_keep_goes_to_the_stores_box(rig, capsys):
    row = rig.seat(idle_min=2, times=idle.Times(50, 40, "keep", None))
    nudged(rig, row, start_min_ago=51, nudged_min_ago=10)
    rig.never_parked(row, turns=[NOW - 10 * MIN + 1])
    rc, out, _ = rig.main(capsys, "--nudge")
    assert rc == 0 and [to for to, _s, _b in rig.sent] == ["foobar"]
    assert "to foobar (no idle.keep_mail_to: the store's box)" in out


def test_a_keep_with_nowhere_to_go_is_a_failure_not_silence(rig, capsys):
    rig.times.clear()
    row = rig.seat("loner", idle_min=2, times=idle.Times(50, 40, "keep", None))
    nudged(rig, row, start_min_ago=51, nudged_min_ago=10)
    rig.never_parked(row, turns=[NOW - 10 * MIN + 1])
    rc, out, _ = rig.main(capsys, "--nudge")
    assert rc == 1 and rig.sent == [] and "KEEP not mailed: no idle.keep_mail_to" in out


def test_with_no_nudge_min_a_never_parked_seat_closes_at_close_min(rig, capsys):
    rig.seat(idle_min=51, times=idle.Times(50, None, "close", None))
    rc, _out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and len(rig.act.closed) == 1 and rig.sent == []


def test_parking_spends_the_nudges_record(rig, capsys):
    row = rig.seat(idle_min=2)
    nudged(rig, row, start_min_ago=45, nudged_min_ago=5)
    rig.parked(row, ended_min_ago=6)
    rc, _, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and rig.state(row) is None


# --- the gates it shares with the task class, and the act -------------------------------

def test_a_seat_running_work_is_kept(rig, capsys):
    row = rig.seat(under="make test")
    rig.parked(row, ended_min_ago=51)
    rc, out, _ = rig.main(capsys, "--yes")
    assert rc == 0 and "seat BUSY (work: make test)" in out and rig.act.closed == []


def test_a_seat_with_no_pane_is_kept(rig, capsys):
    row = rig.seat(pane=None)
    rig.parked(row, ended_min_ago=51)
    _, out, _ = rig.main(capsys)
    assert "no pane (nothing to close by id)" in out


def test_the_act_judges_again_a_seat_that_woke_since_the_list_is_kept(rig, capsys):
    row = rig.seat()
    rig.parked(row, ended_min_ago=51)
    rig.act.after_list = lambda: rig.never_parked(row)
    rc, out, _ = rig.main(capsys, "--yes")
    assert rc == 1 and rig.act.closed == [] and f"kept {row.short}" in out


def test_the_last_pane_on_a_server_is_kept_as_in_the_task_class(rig, capsys):
    row = rig.seat()
    rig.parked(row, ended_min_ago=51)
    rig.act.other_panes = []
    rc, out, _ = rig.main(capsys, "--yes")
    assert rc == 1 and "is the last on" in out and rig.act.closed == []


# --- --now ----------------------------------------------------------------------------

def test_now_closes_a_clean_seat_whatever_its_idle_time(rig, capsys):
    row = rig.seat(idle_min=0.2, pane="%7", socket="st146-x")
    rc, out, _ = rig.main(capsys, "--now", "--yes", row.short)
    assert rc == 0 and rig.act.closed == [("st146-x", "%7")]
    assert "--now: tree and work clean" in out


def test_now_keeps_a_seat_with_unsaved_work_naming_the_trees_line(rig, capsys):
    row = rig.seat(idle_min=0.2)
    rig.never_parked(row, tree=park.FAIL)
    rc, out, _ = rig.main(capsys, "--now", "--yes", row.short)
    assert rc == 1 and rig.act.closed == [] and "--now: tree FAIL: tree why" in out


def test_now_keeps_a_busy_seat_and_names_it(rig, capsys):
    row = rig.seat(status="busy")
    rc, out, _ = rig.main(capsys, "--now", "--yes", row.short)
    assert rc == 1 and rig.act.closed == [] and "seat BUSY" in out


def test_now_without_yes_is_a_dry_run(rig, capsys):
    row = rig.seat(idle_min=0.2)
    rc, out, _ = rig.main(capsys, "--now", row.short)
    assert rc == 0 and "CLOSE" in out and rig.act.closed == []


def test_now_never_takes_a_seat_outside_the_class(rig, capsys):
    row = rig.seat("pat", times=None)
    with pytest.raises(SystemExit) as e:
        rig.main(capsys, "--now", "--yes", row.short)
    assert e.value.code == 2 and "names no listed seat" in capsys.readouterr().err
    assert rig.act.closed == []


@pytest.mark.parametrize("argv, words", [
    (["--nudge"], "--nudge and --now go with --class idle"),
    (["--now", "abc"], "--nudge and --now go with --class idle"),
    (["--class", "idle", "--now"], "--now takes exactly one SHORT"),
    (["--class", "idle", "--now", "a", "b"], "--now takes exactly one SHORT"),
    (["--class", "idle", "--idle", "5m"], "--idle is the task class's limit"),
])
def test_usage_is_refused_in_its_own_words(rig, capsys, argv, words):
    with pytest.raises(SystemExit) as e:
        reap.main(argv, world=rig.act.world)
    assert e.value.code == 2 and words in capsys.readouterr().err


def test_without_the_flag_reap_is_the_task_class(rig, capsys):
    row = rig.seat(idle_min=120)
    rig.parked(row, ended_min_ago=51)
    rc, out, _ = rig.act.main(["--yes"], capsys)
    assert rc == 0 and rig.act.closed == [] and "no task" in out


def test_json_carries_the_verdict_and_the_act(rig, capsys):
    row = rig.seat(idle_min=41)
    _rc, out, _ = rig.main(capsys, "--nudge", "--json")
    [one] = json.loads(out)
    assert one["verdict"] == "NUDGE" and one["act"]["outcome"] == "nudged"
    assert one["short"] == row.short


def test_the_keys_are_role_settings_own():
    assert role_settings.KEEP_MAIL_TO == "keep_mail_to"
    assert role_settings.ASK_MIN == "ask_min"
    assert reap.NUDGE == idle.NUDGE
    assert reap.ASK == idle.ASK
    assert idle.RODE == "ride"


def test_keep_until_does_not_hold_off_the_close(rig, capsys):
    """park records the request and "nothing acts on it": a parked seat is
    closed inside its limit whatever it asked."""
    row = rig.seat()
    rig.parked(row, ended_min_ago=51)
    rec, why, facts, cs = rig.parks[row.session.id]
    import dataclasses
    rig.parks[row.session.id] = (dataclasses.replace(rec, keep_until=NOW + 86400,
                                                     keep_why="waiting"), why, facts, cs)
    _, out, _ = rig.main(capsys)
    assert "CLOSE" in out


# --- park's real reads, in a temp world (test_park_verb's `Home`) -----------------------

def real_parked(home, env=None):
    from test_park_verb import SID
    row = next(r for r in home.rows if r.session.id == SID)
    return idle.parked(row.session, home.table, None, idle.Reads(env=env or home.env))


def deliver(home, mid: str, action: str | None):
    from test_park_verb import SID
    box = home.mail / SID
    for sub in ("new", "cur"):
        (box / sub).mkdir(parents=True, exist_ok=True)
    (box / "new" / f"1.{mid}.h").write_text(f"Message-ID: <{mid}@h>\n\nhi\n")
    if action is not None:
        d = home.sessions / SID / "mail"
        d.mkdir(exist_ok=True)
        with open(d / "verdicts", "a") as fh:
            fh.write(json.dumps({"message_id": f"{mid}@h", "action": action}) + "\n")


def test_a_real_clean_park_reads_parked(tmp_path, capsys):
    from test_park_verb import Home
    home = Home(tmp_path)
    assert home.run("--no-promises", capsys=capsys)[0] == park.EXIT_CLEAN
    got = real_parked(home)
    assert got.parked and got.why == "parked clean" and got.record is not None
    assert idle.tree_and_work(got) == (True, "tree and work clean")


def test_a_seat_never_parked_reads_not_parked_with_its_checks(tmp_path, capsys):
    from test_park_verb import Home
    home = Home(tmp_path)
    home.run("--check", capsys=capsys)                         # writes the transcripts
    got = real_parked(home)
    assert not got.parked and got.why == "not parked (never parked)"
    assert got.check("tree").word == park.PASS


def test_a_maintainer_parked_while_subscribed_is_parked(tmp_path, capsys):
    """Its own park reads mail UNKNOWN (it hears its project's box), so
    `park --check` exits 1 for good: the class's rule is what parks it."""
    from test_park_verb import Home
    home = Home(tmp_path)
    env = {**home.env, "SESSIONMAIL_SUBSCRIBE": "foobar,foobar+maintainer"}
    assert home.run("--no-promises", env=env, capsys=capsys)[0] == park.EXIT_NOT_CLEAN
    got = real_parked(home)
    assert got.parked and got.why == "parked"
    deliver(home, "rode", "ride")
    got = real_parked(home)
    assert got.parked and got.why == "parked; 1 unread rode in"
    deliver(home, "ask", "start")
    got = real_parked(home)
    assert not got.parked and got.why == "parked, but unread mail woke it: <ask@h>"


def test_real_mail_with_no_verdict_line_undoes_a_real_park(tmp_path, capsys):
    from test_park_verb import Home
    home = Home(tmp_path)
    assert home.run("--no-promises", capsys=capsys)[0] == park.EXIT_CLEAN
    deliver(home, "planted", None)
    got = real_parked(home)
    assert not got.parked and "<planted@h>" in got.why


# ---------- the mail, for real -------------------------------------------------

#: A stand-in for `message`: a line of its sender and argv to $LOG, the body
#: file to $BODY. No sender in the environment is exit 2, as message send's
#: is: the usage line first, the reason last. A subject of `late` is exit 3.
MESSAGE = """#!/bin/sh
printf '%s|%s\\n' "${CLAUDE_CODE_AGENT-}" "$*" >> "$LOG"
if [ -z "${CLAUDE_CODE_AGENT-}" ] || [ "$4" = refused ]; then
  echo 'Usage: message send TO -s SUBJECT' >&2
  echo 'message send: no seat in the environment to send From' >&2
  exit 2
fi
if [ "$4" = late ]; then echo 'one' >&2; echo 'the MTA did not take it' >&2; exit 3; fi
/bin/cat "$6" > "$BODY"
"""


@pytest.fixture
def post(tmp_path):
    """An environment that names no seat, a `message` on its PATH, and what
    that message saw: `.runs()` is (sender, argv) for each run."""
    folder = tmp_path / "bin"
    folder.mkdir()
    message = folder / "message"
    message.write_text(MESSAGE)
    message.chmod(0o755)
    log, body = tmp_path / "log", tmp_path / "body"
    env = {"HOME": str(tmp_path), "PATH": f"{folder}:/usr/bin:/bin", "LOG": str(log),
           "BODY": str(body)}

    def runs() -> list[tuple[str, list[str]]]:
        lines = log.read_text().splitlines() if log.exists() else []
        return [(line.split("|", 1)[0], line.split("|", 1)[1].split(" ")) for line in lines]
    return type("Post", (), {"env": env, "runs": staticmethod(runs), "body": body,
                             "folder": folder})


def test_a_job_with_no_seat_sends_as_the_seat_the_mail_is_about(post):
    assert idle.send("alice", "word", "the body\n", "foobar+maintainer", post.env) == (True, "")
    first, second = post.runs()
    assert (first[0], second[0]) == ("", "foobar+maintainer")
    assert first[1] == second[1]                           # the same line, sent again
    assert first[1][:5] == ["send", "alice", "-s", "word", "-f"]
    assert post.body.read_text() == "the body\n"
    assert not os.path.exists(first[1][5])                 # the body file is gone


def test_a_seat_sends_as_itself_and_once(post):
    env = {**post.env, idle.SENDER_VAR: "bob"}
    assert idle.send("alice", "word", "body\n", "foobar+maintainer", env) == (True, "")
    assert [sender for sender, _argv in post.runs()] == ["bob"]


def test_an_empty_seat_variable_names_no_seat(post):
    env = {**post.env, idle.SENDER_VAR: ""}
    assert idle.send("alice", "word", "body\n", "foobar+maintainer", env) == (True, "")
    assert [sender for sender, _argv in post.runs()] == ["", "foobar+maintainer"]


def test_a_seats_refused_mail_is_never_sent_as_another(post):
    env = {**post.env, idle.SENDER_VAR: "bob"}
    assert idle.send("alice", "refused", "body\n", "foobar+maintainer", env) == (
        False, "message send exit 2: message send: no seat in the environment to send From")
    assert [sender for sender, _argv in post.runs()] == ["bob"]


def test_no_seat_and_no_sender_is_not_sent_and_the_why_is_the_last_line(post):
    assert idle.send("alice", "word", "body\n", None, post.env) == (
        False, "message send exit 2: message send: no seat in the environment to send From")
    assert len(post.runs()) == 1
    assert not post.body.exists()


def test_only_a_refusal_is_sent_again(post):
    """Exit 3 is the MTA's no: message had a sender, and a second send
    could be a second mail."""
    script = post.folder / "message"
    script.write_text(MESSAGE.replace('if [ -z "${CLAUDE_CODE_AGENT-}" ] ||', 'if'))
    assert idle.send("alice", "late", "body\n", "foobar+maintainer", post.env) == (
        False, "message send exit 3: the MTA did not take it")
    assert [sender for sender, _argv in post.runs()] == [""]


def test_a_send_as_the_seat_that_fails_says_its_own_last_line(post):
    """The first run is refused for no seat; the second, as the seat, is
    exit 3: that is the one reported."""
    script = post.folder / "message"
    script.write_text(MESSAGE.replace('[ "$4" = late ]', '[ -n "$CLAUDE_CODE_AGENT" ]'))
    assert idle.send("alice", "word", "body\n", "foobar+maintainer", post.env) == (
        False, "message send exit 3: the MTA did not take it")
    assert [sender for sender, _argv in post.runs()] == ["", "foobar+maintainer"]


def test_with_no_env_given_it_is_this_processs(post, monkeypatch):
    for name, value in post.env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv(idle.SENDER_VAR, raising=False)
    assert idle.send("alice", "word", "body\n", "foobar+maintainer") == (True, "")
    assert [sender for sender, _argv in post.runs()] == ["", "foobar+maintainer"]


@pytest.mark.parametrize("error,name", [
    (FileNotFoundError("message"), "FileNotFoundError"),
    (subprocess.TimeoutExpired("message", 30), "TimeoutExpired"),
])
def test_a_message_that_is_not_there_or_hangs_is_not_sent(post, monkeypatch, error, name):
    seen = []
    real = subprocess.run

    def run(argv, **kw):
        if argv[:2] != ["message", "send"]:
            return real(argv, **kw)                        # a fixture's own command
        seen.append((argv[5], kw["timeout"], kw["stdin"]))
        raise error
    monkeypatch.setattr(idle.subprocess, "run", run)
    assert idle.send("alice", "word", "body\n", "foobar+maintainer", post.env) == (
        False, f"message send failed ({name})")
    [(path, timeout, stdin)] = seen
    assert (timeout, stdin) == (idle.SEND_SECONDS, subprocess.DEVNULL)
    assert not os.path.exists(path)


# --- settled: a park with no turn since (idle seats v6) ------

def settled(rig, row, *, parked_min_ago: float, turns=(), context=None, **words):
    """A park record that is not clean (every kin park fails `tree`), turns after it, a context."""
    sid = row.session.id
    at = NOW - parked_min_ago * MIN
    cs = checks(**({"tree": park.FAIL} | words))
    rec = park.Record(sid, at, at, "last work: x", cs, promises={"declared": "none"})
    rig.parks[sid] = (rec, "", park.Facts(turns=[park.TurnStart(t, "human") for t in turns]), cs)
    rig.cls.reads.context = lambda s: context
    return at


def test_a_settled_seat_is_not_nudged_whatever_tree_says(rig, capsys):
    row = rig.seat(idle_min=41)
    at = settled(rig, row, parked_min_ago=41, context=90_000)
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and rig.sent == [] and "NUDGE" not in out
    assert f"settled, parked {idle._hhmm(at)}" in out


def test_a_settled_seat_with_an_unknown_context_is_not_nudged(rig, capsys):
    row = rig.seat(idle_min=41)
    settled(rig, row, parked_min_ago=41, context=None)
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and rig.sent == [] and "settled, parked" in out


def test_a_settled_seat_over_150k_gets_the_backstop_nudge_at_nudge_min(rig, capsys):
    early = rig.seat(name="early+maintainer", idle_min=39)
    late = rig.seat(name="late+maintainer", idle_min=41)
    settled(rig, early, parked_min_ago=39)
    settled(rig, late, parked_min_ago=41, context=150_001)   # one context seam for both: over
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and "settled" not in out
    assert [to for to, _, _ in rig.sent] == [late.session.id]   # nudged at nudge_min, not before


def test_one_turn_after_the_park_ends_the_settled_state(rig, capsys):
    row = rig.seat(idle_min=41)
    settled(rig, row, parked_min_ago=50, turns=(NOW - 45 * MIN,), context=90_000)
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and "settled" not in out and [to for to, _, _ in rig.sent] == [row.session.id]


# --- the ask at 10 min (idle seats v6, packet 2) ---------------

A = idle.Times(close_min=50, nudge_min=40, unparked="close", mail_to="tess", ask_min=10)


def asking(rig, week=30.0):
    """The 7-day seam: WEEK percent, counted in rig.week_reads."""
    rig.week_reads = 0

    def read():
        rig.week_reads += 1
        return week
    rig.cls.reads.week = read


def asked(rig, row, *, start_min_ago: float, asked_min_ago: float, turns=()):
    idle.write_state(row.session.id, idle.State(NOW - start_min_ago * MIN, None, None,
                                                NOW - asked_min_ago * MIN), os.environ)
    rig.never_parked(row, turns=turns)


def test_under_ask_min_is_kept_with_ask_at(rig, capsys):
    asking(rig)
    rig.seat(idle_min=9, times=A)
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and "KEEP" in out and f"ask at {idle._hhmm(NOW + MIN)}" in out
    assert rig.sent == []


def test_at_ask_min_a_seat_is_asked_once(rig, capsys):
    asking(rig)
    row = rig.seat(idle_min=11, times=A)
    sid = row.session.id
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and f"asked {row.short}" in out and "ask_min 10" in out
    [(to, subject, body)] = rig.sent
    assert to == sid and subject == idle.ASK_SUBJECT.format(10) and rig.senders == ["foobar+maintainer"]
    assert body.startswith("Idle 10 min. Run `atom asks --next`.") and "could not" not in body
    assert rig.state(row) == idle.State(NOW - 11 * MIN, None, None, NOW)
    assert log_lines()[0].split("\t")[5] == "asked"
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")          # the next tick
    assert rc == 0 and len(rig.sent) == 1 and "nudge at" in out


def test_the_asks_own_turn_does_not_ask_again(rig, capsys):
    """The sidecar's idle start moved with the ask's turn; the record holds."""
    asking(rig)
    row = rig.seat(idle_min=2, times=A)
    asked(rig, row, start_min_ago=15, asked_min_ago=5, turns=[NOW - 5 * MIN + 1])
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and rig.sent == []
    assert f"nudge at {idle._hhmm(NOW + 25 * MIN)}" in out     # the stretch's start + 40


def test_after_the_ask_the_nudge_follows_at_nudge_min_from_the_stretch_start(rig, capsys):
    asking(rig)
    row = rig.seat(idle_min=2, times=A)
    asked(rig, row, start_min_ago=41, asked_min_ago=31, turns=[NOW - 31 * MIN + 1])
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and f"nudged {row.short}" in out
    assert [s for _, s, _ in rig.sent] == [idle.NUDGE_SUBJECT]
    assert rig.state(row).idle_start == NOW - 41 * MIN


def test_two_turns_after_the_ask_start_a_new_stretch_and_ask_again(rig, capsys):
    asking(rig)
    row = rig.seat(idle_min=11, times=A)
    asked(rig, row, start_min_ago=60, asked_min_ago=50,
          turns=[NOW - 50 * MIN + 1, NOW - 11 * MIN])
    rc, _out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and [s for _, s, _ in rig.sent] == [idle.ASK_SUBJECT.format(10)]
    assert rig.state(row) == idle.State(NOW - 11 * MIN, None, None, NOW)


@pytest.mark.parametrize("week, ask", [(71.0, False), (70.0, True), (70.5, False)])
def test_no_ask_above_70_percent_of_the_7_day_limit(rig, capsys, week, ask):
    asking(rig, week)
    row = rig.seat(idle_min=11, times=A)
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0
    if ask:
        assert [s for _, s, _ in rig.sent] == [idle.ASK_SUBJECT.format(10)]
    else:
        assert rig.sent == [] and rig.state(row) is None
        assert f"no ask: 7-day at {week:g}%; nudge at" in out


def test_a_7_day_limit_that_cannot_be_read_still_asks_and_says_so(rig, capsys):
    asking(rig, None)
    rig.seat(idle_min=11, times=A)
    rc, _out, _ = rig.main(capsys, "--yes", "--nudge")
    [(_to, subject, body)] = rig.sent
    assert rc == 0 and subject == idle.ASK_SUBJECT.format(10)
    assert body.endswith("\nThe 7-day limit could not be read.\n")


def test_the_ask_reads_the_7_day_limit_once_a_tick_and_only_for_an_ask(rig, capsys):
    asking(rig)
    rig.seat(name="a+maintainer", idle_min=11, times=A)
    rig.seat(name="b+maintainer", idle_min=11, times=A)
    rig.seat(name="c+maintainer", idle_min=41)                   # no ask_min
    rc, _out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and len(rig.sent) == 3 and rig.week_reads == 1
    lone = Idle(Fleet())
    asking(lone)
    lone.seat(idle_min=41)
    lone.main(capsys, "--yes", "--nudge")
    assert lone.week_reads == 0


def test_a_dry_run_counts_the_ask(rig, capsys):
    asking(rig)
    row = rig.seat(idle_min=11, times=A)
    rc, out, _ = rig.main(capsys)
    assert rc == 0 and "ASK" in out and "dry run: 0 would close, 1 to ask, 0 kept" in out
    assert rig.sent == [] and rig.state(row) is None


def test_an_ask_that_cannot_be_sent_is_a_failure(rig, capsys):
    asking(rig)
    rig.seat(idle_min=11, times=A)
    rig.send_ok = (False, "message send exit 3")
    rc, out, _ = rig.main(capsys, "--nudge")
    assert rc == 1 and "ask not sent: message send exit 3" in out


def test_a_v1_record_without_asked_at_reads_and_asked_at_round_trips():
    d = Path(os.environ["SESSIONS_DIR"]) / "r1"
    d.mkdir(parents=True)
    (d / idle.STATE).write_text(json.dumps({"v": 1, "idle_start": 100.0, "nudged_at": 200.0,
                                            "told_at": None}))
    assert idle.read_state("r1", os.environ) == idle.State(100.0, 200.0, None, None)
    idle.write_state("r1", idle.State(100.0, None, None, 150.0), os.environ)
    assert json.loads((d / idle.STATE).read_text())["asked_at"] == 150.0
    assert idle.read_state("r1", os.environ) == idle.State(100.0, None, None, 150.0)
    (d / idle.STATE).write_text(json.dumps({"v": 1, "idle_start": 100.0, "asked_at": "x"}))
    assert idle.read_state("r1", os.environ) is None


def test_times_reads_ask_min_as_nudge_min_is():
    session_layer("a1", {"idle": {"close_min": 50, "nudge_min": 40, "ask_min": 10}})
    assert idle.times("a1", os.environ) == idle.Times(50, 40, "keep", None, 10)
    session_layer("a2", {"idle": {"close_min": 50, "ask_min": True}})
    assert idle.times("a2", os.environ).ask_min is None


def test_the_ask_gate_reads_the_highest_live_7_day_window(monkeypatch):
    from sessiontools.account import limits
    from sessiontools.account import status as st
    W = st.Window
    monkeypatch.setattr(st, "load_config", lambda *a, **k: st.Config())
    usage = st.Usage("u", (W("7d", "a", 40.0), W("7d", "b", 60.0), W("5h", "a", 95.0),
                           W("7d", "c", None, 1.0, expired=True)))
    monkeypatch.setattr(st, "usage_of", lambda *a, **k: usage)
    assert idle.week_percent({}) == 60.0
    usage = st.Usage("u", (W("5h", "a", 95.0),))
    assert idle.week_percent({}) is None
    usage = st.Usage("u", unavailable="no exporter")
    monkeypatch.setattr(limits, "fallback", lambda u, *a, **k: u)
    assert idle.week_percent({}) is None
    monkeypatch.setattr(limits, "fallback",
                        lambda u, *a, **k: st.Usage(None, (W("7d", None, 72.0),)))
    assert idle.week_percent({}) == 72.0

    def boom(*a, **k):
        raise OSError("down")
    monkeypatch.setattr(st, "usage_of", boom)
    assert idle.week_percent({}) is None


def test_settled_counts_from_parked_at_not_work_ended_at(rig, capsys):
    """v6's line: work ended, a turn began, then the park ran inside it. No turn after
    the park: settled. Counted from work_ended_at, that turn would end it."""
    row = rig.seat(idle_min=41)
    sid = row.session.id
    ended, turn, at = NOW - 60 * MIN, NOW - 50 * MIN, NOW - 45 * MIN
    cs = checks(tree=park.FAIL)
    rec = park.Record(sid, at, ended, "last work: x", cs, promises={"declared": "none"})
    rig.parks[sid] = (rec, "", park.Facts(turns=[park.TurnStart(turn, "human")]), cs)
    rig.cls.reads.context = lambda s: 90_000
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and rig.sent == [] and "settled, parked" in out


def test_exactly_150k_reads_as_under(rig, capsys):
    row = rig.seat(idle_min=41)
    settled(rig, row, parked_min_ago=41, context=150_000)
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and rig.sent == [] and "settled, parked" in out


def test_the_context_is_read_only_for_a_settled_seat(rig, capsys):
    asked = []
    row = rig.seat(idle_min=41)                      # never parked: not settled
    rig.cls.reads.context = lambda s: asked.append(s.id) or 200_000
    rig.main(capsys)
    assert asked == []
    settled(rig, row, parked_min_ago=41)
    rig.cls.reads.context = lambda s: asked.append(s.id) or 90_000
    rig.main(capsys)
    assert asked == [row.session.id]


def test_a_settled_seat_over_150k_is_never_asked_only_nudged_at_nudge_min(rig, capsys):
    """v6 gives a settled seat over 150K the backstop nudge alone."""
    rig.cls.week = lambda: 50.0
    early = rig.seat(name="early+maintainer", idle_min=11, times=A)
    late = rig.seat(name="late+maintainer", idle_min=41, times=A)
    settled(rig, early, parked_min_ago=11)
    settled(rig, late, parked_min_ago=41, context=200_000)   # one seam: both over
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and "ASK " not in out and "nudge at" in out
    assert [(to, s) for to, s, _ in rig.sent] == [(late.session.id, idle.NUDGE_SUBJECT)]


def test_the_ask_subject_names_the_seats_ask_min(rig, capsys):
    rig.cls.week = lambda: 50.0
    t = idle.Times(close_min=50, nudge_min=40, unparked="close", mail_to="tess", ask_min=7)
    row = rig.seat(idle_min=8, times=t)
    rc, _, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and [(to, s) for to, s, _ in rig.sent] == [(row.session.id, "Idle 7 min: work your top ask, or park")]


# --- ask only, and the asks by rank (packet 3) ------------

K = idle.Times(close_min=None, nudge_min=None, unparked="keep", mail_to=None, ask_min=10)
ONE_ASK = "- x <a0@h>  Take this · custodian x · do"
ROWS = ["- doctor <a1@h>  Fix the gate · custodian doctor · do",
        "- doctor <a2@h>  Rule on the define · custodian doctor · define · luke",
        "- new  <a3@h>  Measure the wake · custodian none · claim or reject",
        "- doctor <a4@h>  Review the slice · custodian doctor · review",
        "- doctor <a5@h>  Lay the egg · custodian doctor · do"]


def test_ask_min_alone_puts_a_seat_in_the_class_ask_only():
    session_layer("s5", {"idle": {"ask_min": 10}})
    assert idle.times("s5", os.environ) == K
    session_layer("s6", {"idle": {"ask_min": 10, "nudge_min": 40, "unparked": "close"}})
    assert idle.times("s6", os.environ) == K, "no close_min: no nudge and no close word"
    session_layer("s7", {"idle": {"nudge_min": 40}})
    assert idle.times("s7", os.environ) is None, "neither close_min nor ask_min: not in it"


def test_an_ask_only_seat_is_asked_at_ask_min(rig, capsys):
    asking(rig)
    row = rig.seat("doctor-0a", idle_min=11, times=K)
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and f"asked {row.short}" in out and "ask_min 10" in out
    [(to, subject, _body)] = rig.sent
    assert to == row.session.id and subject == idle.ASK_SUBJECT.format(10)


def test_an_ask_only_seat_is_never_nudged_or_closed_after_its_ask(rig, capsys):
    asking(rig)
    row = rig.seat("doctor-0a", idle_min=300, times=K)
    asked(rig, row, start_min_ago=300, asked_min_ago=290, turns=[NOW - 290 * MIN + 1])
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and "ask only: never nudged or closed" in out
    assert rig.sent == [] and rig.act.closed == []


def test_a_parked_ask_only_seat_is_never_closed(rig, capsys):
    row = rig.seat("doctor-0a", idle_min=300, times=K)
    rig.parked(row, ended_min_ago=300)
    rig.cls.key = lambda sid: True                    # park_close on: still no close
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and "ask only: never closed" in out
    assert rig.act.closed == [] and rig.sent == []


def test_a_seat_whose_own_job_runs_is_not_asked(rig, capsys):
    """No ask while a seat waits on its own test. A Bash call still
    running under it (a background job) reads BUSY, the shared gate."""
    asking(rig)
    rig.seat("doctor-0a", idle_min=30, times=K, under="uv run pytest tests/test_x.py")
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and "seat BUSY (work: uv run pytest tests/test_x.py)" in out
    assert rig.sent == []


def test_a_listener_is_not_a_job_and_the_seat_is_asked(rig, capsys):
    asking(rig)
    row = rig.seat("doctor-0a", idle_min=11, times=K, under="pager listen")
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and f"asked {row.short}" in out and len(rig.sent) == 1


def test_the_ask_names_the_top_three_asks_by_rank_leaving_out_lukes(rig, capsys):
    """Read by the seat's word: `atom asks --on SID` lists nothing for a live
    seat, so the fake answers the seat
    only and prints nothing for the session id."""
    asking(rig)
    row = rig.seat("doctor-0a", idle_min=11, times=K)
    rig.seats[row.session.id] = "doctor"
    rig.asks[row.session.id] = []
    rig.asks["doctor"] = idle.asks_to_do("x", {"AGENT_OPERATOR_ADDR": "luke@h"}, run=lambda *a, **k: subprocess.CompletedProcess(
        a, 0, "\n".join(ROWS) + "\n", ""))
    rc, _, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and rig.ask_reads == ["doctor"]
    [(_, _, body)] = rig.sent
    assert "4 open asks are yours to do, not waiting on the user. The top 3 by rank:" in body
    named = [line for line in body.splitlines() if line.startswith("- ")]
    assert named == [ROWS[0], ROWS[2], ROWS[3]], "rank kept, the user's row out, three named"


def test_a_seat_with_no_ask_to_take_is_not_asked_and_read_once_a_stretch(rig, capsys):
    """Design check 3: 0 asks to take, no ask. The record
    is written, so the next tick neither asks nor reads again."""
    asking(rig)
    row = rig.seat("doctor-0a", idle_min=11, times=K)
    rig.seats[row.session.id] = "doctor"
    rig.asks["doctor"] = []
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and rig.sent == []
    assert f"kept {row.short} (doctor-0a): not asked: no ask to take" in out
    assert rig.state(row).asked_at == NOW and rig.ask_reads == ["doctor"]
    rc, out, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and rig.sent == [] and rig.ask_reads == ["doctor"]
    assert "ask only: never nudged or closed" in out


def test_a_session_no_seat_holds_is_asked_and_the_mail_says_why(rig, capsys):
    asking(rig)
    row = rig.seat("doctor-0a", idle_min=11, times=K)
    rig.seats[row.session.id] = None
    rc, _, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0 and rig.ask_reads == []
    [(_, _, body)] = rig.sent
    assert "Your asks could not be read (no seat holds this session)." in body


def test_the_seat_word_is_the_live_claims_by_default(monkeypatch):
    from sessiontools import listing
    seen = []

    def seats(found, env=None):
        seen.append([r.session.id for r in found])
        return {"sid-1": "doctor"}
    monkeypatch.setattr(listing, "seats", seats)
    row = SimpleNamespace(session=SimpleNamespace(id="sid-1", name="doctor-0a"))
    assert idle.Class(reads=idle.Reads(env={})).seat_of(row) == "doctor"
    assert seen == [["sid-1"]]


def test_asks_that_cannot_be_read_are_said_and_the_ask_still_goes(rig, capsys):
    asking(rig)
    row = rig.seat("doctor-0a", idle_min=11, times=K)
    rig.asks[row.session.name] = subprocess.TimeoutExpired("atom", 120)
    rc, _, _ = rig.main(capsys, "--yes", "--nudge")
    assert rc == 0
    [(_, _, body)] = rig.sent
    assert "Your asks could not be read (TimeoutExpired)." in body


def test_asks_to_do_runs_atom_asks_on_the_seat_and_refuses_a_failed_read():
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "3 on me\n" + "\n".join(ROWS[:2]) + "\n", "")
    env = {"PATH": "/nowhere", "AGENT_OPERATOR_ADDR": "luke@h"}
    assert idle.asks_to_do("doctor", env, run=run) == [ROWS[0]]
    # Nobody set an operator: no row is known to be the user's, so none is left out.
    assert idle.asks_to_do("doctor", {"PATH": "/nowhere"}, run=run) == ROWS[:2]
    assert calls[0][1:] == ["asks", "--on", "doctor", "--next"]
    with pytest.raises(RuntimeError):
        idle.asks_to_do("sid-1", {"PATH": "/nowhere"},
                        run=lambda argv, **kw: subprocess.CompletedProcess(argv, 2, "", "boom"))
