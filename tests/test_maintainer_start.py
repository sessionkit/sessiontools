"""`session maintainer start [--dry-run]`: the judge, its dry run, the run.

The world is test_maintainer_changed's: HOME and the state dir under
tmp_path, foobar set up in a real worktree and trusted. `run_atom`,
`run_session` and `tmux_up` are fakes that log their calls, and so is
`seat_status.live_seat`; `trust.trusted` is the real one, logged. So are
`window_dead`, `close_window`, `turned_on_by` and `send`, and a call of
one that a test did not expect fails it. The seams themselves run once
each for real, against sh files on a PATH of the test's own.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_maintainer_changed import FOUR, STORE, _agent, _set_up, _trust, env, pager

from sessiontools import procs, role_settings, settings, tmux
from sessiontools.maintainer import changed, fence, seat_status, start, switch, trust
from sessiontools.start import holders, parent

__all__ = ["env", "pager"]  # fixtures, imported so pytest finds them here

SEAT = "foobar+maintainer"
NOW = 2_000_000_000
WAKE = "Wake read: run atom store maintainer asks."
#: tmux's global PATH, as the fake `parts.pane_path` reads it.
PANE_PATH = "/pane/bin:/usr/bin:/bin"


# ---------- the world ----------------------------------------------------------

@pytest.fixture(autouse=True)
def _switch_on(env):
    """The host's starter is on, so these tests run as they did."""
    switch.write(True, "a test", env)


#: A seam's answer that no test expects: calling it fails the test.
NO = object()


def _expected(answer, name, *args):
    assert answer is not NO, f"{name}{args!r} was not expected"
    return answer


#: What the fake fetch_clone says; a launch of a store with a repo says it
#: before session start runs.
FETCH = "FETCH (the fake fetch_clone)"


def _launched(out: list[str]) -> list[str]:
    """ACT's lines with the one fetch line taken out, which comes before
    any start line."""
    assert out.count(FETCH) == 1, out
    return [t for t in out if t != FETCH]


@pytest.fixture
def seams(monkeypatch):
    """The seams, live_seat and trust, logged. `waits` is what atom
    answers (store -> asks); `row` is the live seat live_seat returns.
    `session_answer` may be a function of the argv. `dead`, `closes`, `by`
    and `sent` answer window_dead, close_window, turned_on_by and send;
    left NO, a call fails the test. `by` is None by default: the judge
    asks it for every line it builds. `senders` is each send's sender and
    environment."""
    log = SimpleNamespace(atom=[], session=[], tmux=0, trust=[], live=[], waits={},
                          atom_answer=None, session_answer=(0, "", ""), up=True, row=None,
                          dead=NO, closes=NO, by=None, sent=NO,
                          asked=[], closed=[], whose=[], mails=[], senders=[], fetched=[])

    def fetch(folder, repo, env):
        log.fetched.append((Path(folder), Path(repo)))
        return FETCH
    # The real fetch is pinned in test_maintainer_clone_fetch.py.
    monkeypatch.setattr(start, "fetch_clone", fetch)

    def atom(args, env):
        log.atom.append(list(args))
        if log.atom_answer is not None:
            return log.atom_answer
        return 0, json.dumps([{"store": s, "asks": a} for s, a in log.waits.items()]), ""

    def session(args, env):
        log.session.append(list(args))
        answer = log.session_answer
        return answer(args) if callable(answer) else answer

    def dead(window, env):
        log.asked.append(window)
        return _expected(log.dead, "window_dead", window)

    def close(window, env):
        log.closed.append(window)
        return _expected(log.closes, "close_window", window)

    def by(store, env):
        log.whose.append(store)
        return _expected(log.by, "turned_on_by", store)

    def send(to, subject, body, sender, env):
        log.mails.append((to, subject, body))
        log.senders.append((sender, env))
        return _expected(log.sent, "send", to)
    monkeypatch.setattr(start, "window_dead", dead)
    monkeypatch.setattr(start, "close_window", close)
    monkeypatch.setattr(start, "turned_on_by", by)
    # No test runs the real `message`; a seat with no address adds nothing.
    monkeypatch.setattr(parent, "seat_address", lambda seat, env: "")
    monkeypatch.setattr(start, "send", send)

    def up(env):
        log.tmux += 1
        return log.up

    def live(store, env=None):
        log.live.append(store)
        return log.row

    real_trusted = trust.trusted

    def trusted(folder, env=None):
        log.trust.append(folder)
        return real_trusted(folder, env)
    monkeypatch.setattr(start, "run_atom", atom)
    monkeypatch.setattr(start, "run_session", session)
    monkeypatch.setattr(start, "tmux_up", up)
    from sessiontools.maintainer import parts
    monkeypatch.setattr(parts, "pane_path", lambda env: PANE_PATH)   # no real tmux
    monkeypatch.setattr(seat_status, "live_seat", live)
    monkeypatch.setattr(trust, "trusted", trusted)
    return log


@pytest.fixture
def world(tmp_path, env, pager, seams):
    """foobar set up and trusted; (its repo, its folder)."""
    repo, _record = _set_up(tmp_path, env)
    seams.trust.clear()                                  # `on`'s own trust check
    return SimpleNamespace(repo=repo, folder=changed.folder_for(STORE, repo, env))


def _one(env, now=NOW) -> start.Row:
    rows = start.plan(env, dry_run=True, now=now)
    assert [r.store for r in rows] == [STORE]
    return rows[0]


def _claim(env, **data) -> None:
    path = holders.claim_paths(SEAT, env)[1]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def _live_claim(env, monkeypatch, claimed: int | None = None) -> int:
    """A claim naming this process, taken at CLAIMED when given. Where `ps`
    is refused (a sandbox), the table is empty; then it is a table of this
    one process."""
    pid = os.getpid()
    table = procs.table()
    if pid not in table:
        table = {pid: procs.Proc(pid, os.getppid(), float(int(time.time())))}
        monkeypatch.setattr(procs, "table", lambda commands=False: table)
    when = {} if claimed is None else {"claimedAt": _iso(claimed)}
    _claim(env, pid=pid, procStart=holders.proc_start_of(pid, table), **when)
    return pid


def _iso(at: int) -> str:
    return datetime.fromtimestamp(at).astimezone().isoformat(timespec="seconds")


def _gone_claim(env, claimed: int) -> None:
    """A claim taken at CLAIMED whose holder is gone."""
    _claim(env, pid=os.getpid(), procStart="Thu Jan  1 00:00:00 1970", claimedAt=_iso(claimed))


def _start_file(env, store=STORE, **data) -> Path:
    path = start.start_path(store, env)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    return path


def _host(env, block: dict) -> None:
    folder = settings.host_dir(role_settings.TOOL, env)[0]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "session.json").write_text(json.dumps({"maintainer": block}))


def _fence_file(folder) -> Path:
    """foobar's fence, for the world's FOLDER (a clone under the agent home,
    under tmp_path/home): under the env fixture's state dir, tmp_path/state."""
    root = next(p for p in Path(folder).parents
                if (p / "state").is_dir() and (p / "home").is_dir())
    return root / "state" / fence.FENCE_DIR / f"{STORE}.json"


def _line(folder, *extra, agent="maintainer") -> list[str]:
    return ["start", "--in-tmux", "--tmux-target", "foobar:maintainer", "--no-switch",
            "--seat", SEAT, "--key-label", SEAT, "--subscribe", STORE, "--subscribe", SEAT,
            "--directory", str(folder), agent, *extra,
            "--settings", str(_fence_file(folder)), WAKE]


def _fenced(env, store: str, folder: Path) -> Path:
    """STORE's fence for FOLDER, as `on` writes it, for a store whose
    record a test wrote by hand."""
    fence.write(store, fence.render(fence.load_template("maintainer", env), folder), env)
    return fence.path(store, env)


def _again(world) -> str:
    return f"atom store maintainer on foobar -- --repo {world.repo}"


# ---------- no store: nothing runs ---------------------------------------------

def test_no_record_is_no_rows_and_nothing_runs(env, seams, monkeypatch, capsys):
    def no(*a, **k):
        raise AssertionError("no settings are read")
    monkeypatch.setattr(settings, "resolve", no)
    assert start.stores(env) == []
    assert start.plan(env, dry_run=True) == []
    assert start.main(["--dry-run"], env) == 0
    assert capsys.readouterr() == ("no store is set up here\n", "")
    assert (seams.atom, seams.session, seams.tmux, seams.live) == ([], [], 0, [])


def test_stores_are_the_records_stems_sorted(tmp_path, env):
    folder = tmp_path / "state" / "maintainer"
    folder.mkdir(parents=True)
    for name in ("foobar.json", "alpha.json", ".foobar.json.x1", ".hidden.json", "notes.txt"):
        (folder / name).write_text("{}")
    assert start.stores(env) == ["alpha", "foobar"]


# ---------- step 2: nothing waits ----------------------------------------------

def test_a_record_and_nothing_waiting_is_nothing(world, env, seams, monkeypatch):
    def no(*a, **k):
        raise AssertionError("no claim is read")
    monkeypatch.setattr(holders, "read_claim", no)
    row = _one(env)
    assert (row.verdict, row.why, row.holder, row.start) == (
        "NOTHING", "nothing waits", "not read", "not read")
    assert seams.atom == [["store", "maintainer", "waiting", "--format", "json", "--dry-run"]]
    assert (seams.tmux, seams.live, seams.trust) == (0, [], [])


# ---------- step 1: the record -------------------------------------------------

@pytest.mark.parametrize("text,why", [
    ("[1]", "not a JSON object"),
    ('{"agent": 3}', "its agent is not text"),
])
def test_a_broken_record_is_skip(world, env, seams, text, why):
    path = changed.record_path(STORE, env)
    path.write_text(text)
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.verdict, row.why, row.holder, row.start) == (
        "SKIP", f"its record {path} cannot be read ({why}); mend it or move it away",
        "not read", "not read")
    assert (seams.live, seams.tmux) == ([], 0)


def _unread(why: str, err: str = "") -> tuple[int, str, str]:
    """atom's answer when it could not read foobar: exit 3 and its row."""
    return 3, json.dumps([{"store": STORE, "waiting": None, "asks": [], "not_read": why}]), err


def test_a_store_atom_could_not_read_is_skip(world, env, seams, monkeypatch, capsys):
    def no(*a, **k):
        raise AssertionError("no claim is read")
    monkeypatch.setattr(holders, "read_claim", no)
    capsys.readouterr()
    seams.atom_answer = _unread("its index does not map Origin",
                                "atom: error: maintainer: foobar: its index does not map Origin\n")
    row = _one(env)
    why = "atom could not read its asks (its index does not map Origin)"
    assert (row.verdict, row.why, row.holder, row.start) == ("SKIP", why, "not read", "not read")
    assert (seams.live, seams.tmux) == ([], 0)
    assert start.show(row, env) == [
        "foobar",
        "  waiting     not read",
        "  holder      not read",
        "  start file  not read",
        f"  verdict     SKIP: {why}"]
    assert capsys.readouterr().err == (
        "atom: error: maintainer: foobar: its index does not map Origin\n")


def test_a_broken_record_is_said_before_a_store_atom_could_not_read(world, env, seams):
    path = changed.record_path(STORE, env)
    path.write_text("[1]")
    seams.atom_answer = _unread("boom")
    assert _one(env).why == (f"its record {path} cannot be read (not a JSON object); "
                             "mend it or move it away")


# ---------- step 3: the holder -------------------------------------------------

def test_a_live_seat_is_nothing(world, env, seams, monkeypatch):
    def no(*a, **k):
        raise AssertionError("no claim is read")
    monkeypatch.setattr(holders, "read_claim", no)
    seams.waits = {STORE: ["ask-1"]}
    seams.row = SimpleNamespace(to_dict=lambda now: {"short": "3f2a9c1b"})
    row = _one(env)
    assert (row.verdict, row.why, row.holder, row.start) == (
        "NOTHING", "its seat is live (3f2a9c1b)", "live 3f2a9c1b", "not read")
    assert seams.live == [STORE] and seams.tmux == 0


def test_an_unreadable_claim_is_skip(world, env, seams):
    path = holders.claim_paths(SEAT, env)[1]
    path.mkdir(parents=True)
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert row.verdict == "SKIP"
    assert row.why.startswith(f"the claim {path} could not be read (")
    assert (row.holder, row.start, seams.tmux) == ("not read", "not read", 0)


@pytest.mark.parametrize("claimed", [None, NOW - 599, NOW + 5])
def test_a_live_claim_is_nothing(world, env, seams, monkeypatch, claimed):
    """One second under start_min, a claim with no time to read, a clock set
    back: a launch holds its claim, and that is all."""
    pid = _live_claim(env, monkeypatch, claimed)
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.verdict, row.why, row.holder, row.start, row.held) == (
        "NOTHING", f"a launch holds its claim (pid {pid})", f"claim pid {pid}", "none", None)
    assert seams.trust == [] and seams.tmux == 0
    _start_file(env, at=NOW - 700, attempt=2)
    row = _one(env)
    assert (row.verdict, row.why, row.start, row.held) == (
        "NOTHING", f"a launch holds its claim (pid {pid})", "700 s old", None)


@pytest.mark.parametrize("file", [True, False])
def test_a_launch_holding_its_claim_start_min_is_held(world, env, seams, monkeypatch, file):
    """At start_min from its claim, not from the file: with a file or none."""
    pid = _live_claim(env, monkeypatch, NOW - 600)
    if file:
        _start_file(env, at=NOW - 603, attempt=1)
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.verdict, row.holder, row.start, row.held) == (
        "NOTHING", f"claim pid {pid}", "603 s old" if file else "none", 600)
    assert row.why == (f"a launch has held its claim 600 s and no seat is live (pid {pid}); "
                       "start_min 10")
    assert seams.trust == [] and seams.tmux == 0


def test_a_launch_is_judged_after_its_settings_and_its_start_file(world, env, seams,
                                                                  monkeypatch):
    """Steps 4 and 5 run for it: start_min is theirs to read."""
    _live_claim(env, monkeypatch, NOW - 600)
    seams.waits = {STORE: ["ask-1"]}
    path = _start_file(env, at=NOW - 603, attempt=0)
    row = _one(env)
    assert (row.verdict, row.start, row.held) == ("SKIP", "unreadable", None)
    assert row.why == (f"its start file {path} cannot be read (its attempt is not a whole "
                       "number of 1 or more); move it away")
    _agent(env, FOUR.replace("  session.maintainer.start_min: 10\n", ""))
    row = _one(env)
    assert (row.verdict, row.start) == ("SKIP", "not read")
    assert "does not set session.maintainer.start_min" in row.why


# ---------- step 4: the agent's settings ---------------------------------------

def test_an_agent_file_without_its_times_is_skip(world, env, seams):
    where = _agent(env, FOUR.replace("  session.idle.close_min: 120\n", ""))
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.verdict, row.why, row.holder, row.start) == (
        "SKIP", (f"foobar: {where} does not set session.idle.close_min; add it to its "
                 "settings: block, then the next arrival starts it"), "none", "not read")
    assert seams.trust == [] and seams.tmux == 0


def test_settings_that_cannot_be_read_are_skip(world, env, seams, monkeypatch):
    def broken(*a, **k):
        raise settings.SettingsError("first line\nsecond line")
    monkeypatch.setattr(settings, "resolve", broken)
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.verdict, row.why, row.holder, row.start) == ("SKIP", "first line", "none",
                                                             "not read")
    assert seams.trust == [] and seams.tmux == 0


@pytest.mark.parametrize("block,shown", [
    (3, "None"), ({}, "None"), ({"start_min": "ten"}, "'ten'"),
    ({"start_min": True}, "True"), ({"start_min": 0}, "0"), ({"start_min": 2.5}, "2.5"),
])
def test_a_start_min_that_is_not_whole_minutes_is_skip(world, env, seams, monkeypatch, block,
                                                       shown):
    """A resolve lists a value its schema refuses and still hands it over."""
    monkeypatch.setattr(settings, "resolve",
                        lambda *a, **k: SimpleNamespace(values={"maintainer": block}))
    _start_file(env, at=NOW - 5, attempt=1)
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.verdict, row.why, row.holder, row.start) == (
        "SKIP", f"maintainer.start_min is {shown}: not whole minutes above 0", "none", "not read")
    assert seams.trust == [] and seams.tmux == 0


def test_the_records_agent_is_the_one_read_and_started(world, env, seams):
    path = changed.record_path(STORE, env)
    path.write_text(json.dumps({**json.loads(path.read_text()), "agent": "keeper"}))
    keeper = settings.agent_config("keeper", env)
    keeper.parent.mkdir(parents=True, exist_ok=True)
    keeper.write_text(FOUR.replace("name: maintainer", "name: keeper").replace(
        "---\nbody", "  session.maintainer.model: sonnet\n---\nbody"))
    seams.waits = {STORE: ["ask-1"]}
    assert _one(env).line == _line(world.folder, "--model", "sonnet", agent="keeper")
    _start_file(env, at=NOW - 600, attempt=2)
    assert _one(env).why == f"two starts failed; {_again(world)} --agent keeper clears it"


# ---------- step 5: the start file ---------------------------------------------

def test_no_start_file_is_none(world, env, seams):
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.start, row.verdict, row.attempt) == ("none", "START", 1)


@pytest.mark.parametrize("after", [0, 2])
def test_a_claim_since_a_file_start_min_old_spends_it(world, env, seams, after):
    """A claim in the file's own second spends it, as a later one does."""
    at = NOW - 600
    _start_file(env, at=at, attempt=1)
    _gone_claim(env, at + after)
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.holder, row.start, row.verdict, row.attempt, row.gone) == (
        "none", "spent", "START", 1, None)


@pytest.mark.parametrize("after", [0, 2])
def test_a_claimant_gone_inside_start_min_is_a_failed_start(world, env, seams, after):
    """One second under start_min: the claim was taken and nobody holds it."""
    at = NOW - 599
    _start_file(env, at=at, attempt=1)
    _gone_claim(env, at + after)
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.holder, row.start, row.verdict, row.attempt, row.gone) == (
        "none", "failed (attempt 1)", "START", 2, at + after)
    assert row.why == "1 ask waits and no seat holds foobar+maintainer; start 2, the first failed"


def test_a_second_claimant_gone_inside_start_min_is_two_failed_starts(world, env, seams):
    at = NOW - 5
    _start_file(env, at=at, attempt=2)
    _gone_claim(env, at + 2)
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.start, row.verdict, row.why, row.gone) == (
        "failed (attempt 2)", "NOTHING", f"two starts failed; {_again(world)} clears it", at + 2)
    assert seams.trust == [] and seams.tmux == 0


@pytest.mark.parametrize("attempt,verdict,goes", [(1, "START", 2), (2, "NOTHING", 1)])
def test_a_start_counted_as_failed_is_not_spent_at_start_min(world, env, seams, attempt,
                                                              verdict, goes):
    """The file says whose holder was seen gone: that claim spends nothing."""
    at = NOW - 600
    _start_file(env, at=at, attempt=attempt, gone=at + 2)
    _gone_claim(env, at + 2)
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.start, row.verdict, row.attempt, row.gone) == (
        f"failed (attempt {attempt})", verdict, goes, at + 2)


def test_a_newer_claim_spends_a_start_counted_as_failed(world, env, seams):
    """A seat started since, by hand: its claim is not the one seen gone."""
    at = NOW - 600
    _start_file(env, at=at, attempt=2, mailed=True, gone=at + 2)
    _gone_claim(env, at + 3)
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.start, row.verdict, row.attempt, row.gone) == ("spent", "START", 1, None)


def test_a_start_counted_as_failed_stays_so_with_no_claim_to_read(world, env, seams):
    _start_file(env, at=NOW - 5, attempt=2, gone=NOW - 4)
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.start, row.verdict, row.gone) == ("failed (attempt 2)", "NOTHING", NOW - 4)


def test_a_claim_one_second_before_the_file_does_not_spend_it(world, env, seams):
    at = NOW - 5
    _start_file(env, at=at, attempt=1)
    _claim(env, pid=os.getpid(), procStart="Thu Jan  1 00:00:00 1970", claimedAt=_iso(at - 1))
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.start, row.verdict, row.why) == (
        "young (5 s)", "NOTHING", "a start is under way: 5 s old, start_min 10")


@pytest.mark.parametrize("claimed", [{"claimedAt": "yesterday"}, {"claimedAt": 5}, {}])
def test_a_claim_with_no_time_to_read_spends_nothing(world, env, seams, claimed):
    _start_file(env, at=NOW - 5, attempt=1)
    _claim(env, pid=os.getpid(), procStart="Thu Jan  1 00:00:00 1970", **claimed)
    seams.waits = {STORE: ["ask-1"]}
    assert _one(env).start == "young (5 s)"


def test_plan_reads_the_clock_when_it_is_given_no_now(world, env, seams):
    _start_file(env, at=int(time.time()) - 5, attempt=1)
    seams.waits = {STORE: ["ask-1"]}
    [row] = start.plan(env, dry_run=True)
    assert row.start in {f"young ({n} s)" for n in range(5, 60)}


def test_a_start_under_start_min_is_young(world, env, seams):
    _start_file(env, at=NOW - 599, attempt=1)
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.holder, row.start, row.verdict, row.why) == (
        "none", "young (599 s)", "NOTHING", "a start is under way: 599 s old, start_min 10")
    assert seams.trust == [] and seams.tmux == 0


def test_a_first_start_at_start_min_failed_and_the_second_goes_on(world, env, seams):
    _start_file(env, at=NOW - 600, attempt=1)
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.start, row.verdict, row.attempt) == ("failed (attempt 1)", "START", 2)
    assert row.why == "1 ask waits and no seat holds foobar+maintainer; start 2, the first failed"


def test_two_failed_starts_are_nothing(world, env, seams):
    _start_file(env, at=NOW - 600, attempt=2)
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.start, row.verdict, row.why) == (
        "failed (attempt 2)", "NOTHING", f"two starts failed; {_again(world)} clears it")
    assert seams.trust == [] and seams.tmux == 0


@pytest.mark.parametrize("text,why", [
    ("nope", "not JSON: Expecting value: line 1 column 1 (char 0)"),
    ("[1]", "not a JSON object"),
    ('{"at": true, "attempt": 1}', "its at is not a whole number of 0 or more"),
    ('{"at": 5, "attempt": 0}', "its attempt is not a whole number of 1 or more"),
    (None, "No such file or directory"),
])
def test_a_broken_start_file_is_skip(world, env, seams, tmp_path, text, why):
    path = start.start_path(STORE, env)
    path.parent.mkdir(parents=True)
    if text is None:
        path.symlink_to(tmp_path / "gone.json")
    else:
        path.write_text(text)
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.holder, row.start, row.verdict, row.why) == (
        "none", "unreadable", "SKIP", f"its start file {path} cannot be read ({why}); move it away")
    assert seams.trust == [] and seams.tmux == 0


def test_read_start_reads_the_five_fields(env):
    assert start.read_start(STORE, env) is None
    _start_file(env, at=7, attempt=1, window="foobar:maintainer", mailed=True, gone=9)
    assert start.read_start(STORE, env) == start.StartFile(7, 1, "foobar:maintainer", True, 9)
    _start_file(env, at=7, attempt=2, window=3, mailed="yes", gone=0)
    assert start.read_start(STORE, env) == start.StartFile(7, 2, None, False, 0)


@pytest.mark.parametrize("gone", ["9", True, -1, 9.5, None])
def test_a_gone_that_is_not_a_whole_second_is_none(env, gone):
    _start_file(env, at=7, attempt=1, gone=gone)
    assert start.read_start(STORE, env) == start.StartFile(7, 1, None, False, None)
    _start_file(env, at=7, attempt=1)                      # a file written before the key
    assert start.read_start(STORE, env) == start.StartFile(7, 1, None, False, None)


# ---------- steps 6 to 9 -------------------------------------------------------

def test_a_fable_model_is_skip(world, env, seams):
    _agent(env, FOUR.replace("---\nbody", "  session.maintainer.model: Fable-2\n---\nbody"))
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.holder, row.start, row.verdict, row.why) == (
        "none", "none", "SKIP", "maintainer.model is Fable-2: no seat is launched on Fable")
    assert seams.trust == [] and seams.tmux == 0


@pytest.mark.parametrize("model", [3, ""])
def test_a_model_that_is_not_text_is_not_passed(world, env, seams, monkeypatch, model):
    monkeypatch.setattr(settings, "resolve", lambda *a, **k: SimpleNamespace(
        values={"maintainer": {"start_min": 10, "model": model}}))
    seams.waits = {STORE: ["ask-1"]}
    assert _one(env).line == _line(world.folder)


def test_a_record_with_no_folder_takes_the_one_on_would_make(env, seams):
    _agent(env)
    record = changed.record_path("alpha", env)
    record.parent.mkdir(parents=True)
    record.write_text("{}")
    seams.waits = {"alpha": ["ask-1"]}
    folder = changed.folder_for("alpha", None, env)
    [row] = start.plan(env, dry_run=True, now=NOW)
    assert (row.verdict, row.why) == (
        "SKIP", f"its folder {folder} is not there; run atom store maintainer on alpha again")
    folder.mkdir(parents=True)
    _trust(env, folder)
    _fenced(env, "alpha", folder)
    [row] = start.plan(env, dry_run=True, now=NOW)
    assert row.verdict == "START"
    assert row.line[row.line.index("--directory") + 1] == str(folder)


def test_a_folder_that_is_gone_is_skip(world, env, seams, tmp_path):
    path = changed.record_path(STORE, env)
    record = json.loads(path.read_text())
    gone = tmp_path / "gone"
    path.write_text(json.dumps({**record, "folder": str(gone)}))
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.verdict, row.why) == (
        "SKIP", f"its folder {gone} is not there; run {_again(world)} again")
    assert seams.trust == [] and seams.tmux == 0


def test_a_start_line_passes_the_fence_as_settings_before_the_wake_words(world, env, seams):
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert row.verdict == "START"
    at = row.line.index("--settings")
    assert row.line[at + 1] == str(fence.path(STORE, env))
    assert row.line[at + 2:] == [WAKE]


def test_a_start_line_labels_the_key_with_the_seat(world, env, seams):
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert row.line.count("--key-label") == 1
    at = row.line.index("--key-label")
    assert row.line[at + 1] == SEAT
    assert row.line[at - 2:at] == ["--seat", SEAT]


def test_a_store_with_no_fence_is_skip_naming_the_file_and_on(world, env, seams):
    path = fence.path(STORE, env)
    path.unlink()
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.verdict, row.why, row.line) == (
        "SKIP", f"{path} is not there; run {_again(world)} again", [])
    assert seams.trust == [] and seams.tmux == 0


def test_a_fence_with_the_sandbox_off_is_skip(world, env, seams):
    path = fence.path(STORE, env)
    data = json.loads(path.read_text())
    data["sandbox"]["enabled"] = False
    path.write_text(json.dumps(data))
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert row.verdict == "SKIP"
    assert row.why.startswith(f"{path}: sandbox.enabled is False")
    assert row.why.endswith(f"; run {_again(world)} again")
    assert seams.trust == [] and seams.tmux == 0


def test_a_fence_that_writes_outside_its_folder_is_skip(world, env, seams):
    path = fence.path(STORE, env)
    data = json.loads(path.read_text())
    data["sandbox"]["filesystem"].setdefault("allowWrite", []).append("/tmp/elsewhere")
    path.write_text(json.dumps(data))
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert row.verdict == "SKIP"
    assert row.why.startswith(f"{path}: sandbox.filesystem.allowWrite holds '/tmp/elsewhere'")
    assert row.why.endswith(f"; run {_again(world)} again")
    assert seams.trust == []


def test_the_judge_writes_no_fence(world, env, seams):
    path = fence.path(STORE, env)
    before = path.read_bytes()
    seams.waits = {STORE: ["ask-1"]}
    assert _one(env).verdict == "START"
    assert path.read_bytes() == before
    path.unlink()
    assert _one(env).verdict == "SKIP"
    assert not os.path.lexists(path)
    assert sorted(p.name for p in path.parent.iterdir()) == []


def test_an_untrusted_folder_is_start_with_the_trust_flag(world, env, seams):
    _trust(env)
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert row.verdict == "START" and row.line[:2] == ["start", "--trust"]
    assert seams.trust == [world.folder] and seams.tmux == 1


def test_no_tmux_server_is_skip(world, env, seams):
    seams.up = False
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.verdict, row.why, row.line) == (
        "SKIP", "no tmux server; none is born from here", [])
    assert seams.tmux == 1


# ---------- step 10: start -----------------------------------------------------

def test_start_with_no_model(world, env, seams):
    seams.waits = {STORE: ["ask-1", "ask-2"]}
    row = _one(env)
    assert (row.holder, row.start, row.verdict, row.why) == (
        "none", "none", "START", "2 asks wait and no seat holds foobar+maintainer")
    assert row.line == _line(world.folder)
    assert seams.tmux == 1 and seams.session == []


def test_start_with_the_agents_model(world, env, seams):
    _agent(env, FOUR.replace("---\nbody", "  session.maintainer.model: sonnet\n---\nbody"))
    seams.waits = {STORE: ["ask-1"]}
    assert _one(env).line == _line(world.folder, "--model", "sonnet")


def test_start_with_the_hosts_plugin_dirs(world, env, seams):
    _host(env, {"plugin_dirs": ["/p/one", "/p/two"]})
    seams.waits = {STORE: ["ask-1"]}
    assert _one(env).line == _line(world.folder, "--plugin-dir", "/p/one",
                                   "--plugin-dir", "/p/two")


@pytest.mark.parametrize("value,passed", [
    (["/p/one", 3, "/p/two"], ["--plugin-dir", "/p/one", "--plugin-dir", "/p/two"]),
    ("/p", []), (None, []),
])
def test_only_a_list_of_text_is_passed_as_plugin_dirs(world, env, seams, monkeypatch, value,
                                                      passed):
    monkeypatch.setattr(start, "host", lambda env: {"plugin_dirs": value})
    seams.waits = {STORE: ["ask-1"]}
    assert _one(env).line == _line(world.folder, *passed)


def test_a_hosts_layer_that_cannot_be_read_at_the_last_step_is_skip(world, env, seams,
                                                                    monkeypatch):
    def broken(env):
        raise settings.SettingsError("first line\nsecond line")
    monkeypatch.setattr(start, "host", broken)
    seams.waits = {STORE: ["ask-1"]}
    row = _one(env)
    assert (row.verdict, row.why, row.line, seams.tmux) == ("SKIP", "first line", [], 1)


def test_a_dotted_store_names_its_tmux_session_with_underscores(tmp_path, env, seams):
    _agent(env)
    folder = tmp_path / "fm"
    folder.mkdir()
    _trust(env, folder)
    record = changed.record_path("fm.internal", env)
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"store": "fm.internal", "folder": str(folder), "repo": None,
                                  "agent": "maintainer"}))
    _fenced(env, "fm.internal", folder)
    seams.waits = {"fm.internal": ["ask-1"]}
    [row] = start.plan(env, dry_run=True, now=NOW)
    assert row.verdict == "START"
    assert row.line[:4] == ["start", "--in-tmux", "--tmux-target", "fm_internal:maintainer"]
    assert start.session_name("a.b:c") == "a_b_c"
    assert ("  window      fm_internal:maintainer, on the default tmux server"
            in start.show(row, env))                     # the dry run names it so too


def test_two_stores_in_name_order_and_tmux_asked_once(world, env, seams, tmp_path):
    for name in ("alpha", "beta"):
        folder = tmp_path / name
        folder.mkdir()
        changed.record_path(name, env).write_text(json.dumps({"folder": str(folder)}))
        _fenced(env, name, folder)
    _trust(env, world.repo, world.folder, tmp_path / "beta")
    seams.waits = {STORE: ["ask-1"], "beta": ["ask-2"]}
    rows = start.plan(env, dry_run=True, now=NOW)
    assert [(r.store, r.verdict) for r in rows] == [
        ("alpha", "NOTHING"), ("beta", "START"), ("foobar", "START")]
    assert seams.tmux == 1 and len(seams.atom) == 1


# ---------- waiting ------------------------------------------------------------

def test_waiting_exit_3_keeps_its_stdout_and_passes_stderr_on(env, seams, capsys):
    seams.atom_answer = (3, json.dumps([{"store": STORE, "asks": ["ask-1"]}]),
                         "atom: bar: cannot read\n")
    assert start.waiting(env, dry_run=False) == ({STORE: ["ask-1"]}, {})
    assert seams.atom == [["store", "maintainer", "waiting", "--format", "json"]]
    assert capsys.readouterr().err == "atom: bar: cannot read\n"


def test_waiting_passes_atoms_stderr_on_at_exit_0_too(env, seams, capsys):
    note = "atom: foobar: 1 open and unsigned: not waited for\n"
    seams.atom_answer = (0, "[]", note)
    assert start.waiting(env, dry_run=True) == ({}, {})
    assert capsys.readouterr().err == note


def test_waiting_passes_stderr_on_before_it_judges_stdout(env, seams, capsys):
    seams.atom_answer = (3, "nope", "atom: error: maintainer: foobar: boom\n")
    with pytest.raises(start.AtomFailed):
        start.waiting(env, dry_run=True)
    assert capsys.readouterr().err == "atom: error: maintainer: foobar: boom\n"


def test_waiting_names_each_store_atom_could_not_read(env, seams):
    seams.atom_answer = (3, json.dumps([
        {"store": "alpha", "waiting": 1, "asks": ["ask-1"]},
        {"store": "beta", "waiting": None, "asks": [], "not_read": ""},
        {"store": STORE, "waiting": None, "asks": [], "not_read": "boom\nmore\n"}]), "")
    assert start.waiting(env, dry_run=True) == (
        {"alpha": ["ask-1"]}, {"beta": "no reason given", STORE: "boom"})


@pytest.mark.parametrize("code", [1, 2, 124, 127])
def test_waiting_at_any_other_exit_raises_with_its_last_line(env, seams, capsys, code):
    seams.atom_answer = (code, "[]", "one\ntwo\n")
    with pytest.raises(start.AtomFailed) as e:
        start.waiting(env, dry_run=True)
    assert str(e.value) == f"atom store maintainer waiting: exit {code}: two"
    assert capsys.readouterr().err == "", "the line is the caller's to print"


@pytest.mark.parametrize("out", ["{}", json.dumps([{"store": STORE}]), "nope", "[1]",
                                 json.dumps([{"store": STORE, "asks": [1]}]),
                                 json.dumps([{"store": STORE, "asks": "ask-1"}]),
                                 json.dumps([{"store": 1, "asks": []}]),
                                 json.dumps([{"store": STORE, "asks": [], "not_read": 3}])])
def test_waiting_that_is_not_the_promised_json_raises(env, seams, out):
    seams.atom_answer = (0, out, "")
    with pytest.raises(start.AtomFailed) as e:
        start.waiting(env, dry_run=True)
    assert str(e.value) == "atom store maintainer waiting: not the JSON it promises"


@pytest.mark.parametrize("err", ["", "\n"])
def test_waiting_that_fails_and_says_nothing_names_the_exit_alone(env, seams, err):
    seams.atom_answer = (2, "", err)
    with pytest.raises(start.AtomFailed) as e:
        start.waiting(env, dry_run=True)
    assert str(e.value) == "atom store maintainer waiting: exit 2"


# ---------- main and the dry run -----------------------------------------------

def test_inside_an_atom_hook_is_exit_2_before_anything(world, env, seams, capsys):
    capsys.readouterr()
    assert start.main(["--dry-run"], {**env, "ATOM_HOOK": "x"}) == 2
    assert capsys.readouterr() == (
        "", "session maintainer start: not run from inside an atom hook (ATOM_HOOK=x)\n")
    assert (seams.atom, seams.live, seams.tmux) == ([], [], 0)


def test_an_empty_atom_hook_is_not_a_hook(world, env, seams):
    assert start.main(["--dry-run"], {**env, "ATOM_HOOK": ""}) == 0
    assert len(seams.atom) == 1


def test_atom_failed_is_exit_1_and_one_line(world, env, seams, capsys):
    capsys.readouterr()
    seams.atom_answer = (2, "", "boom\n")
    assert start.main(["--dry-run"], env) == 1
    assert capsys.readouterr() == (
        "", "session maintainer start: atom store maintainer waiting: exit 2: boom\n")


def test_the_dry_run_asks_atom_for_its_dry_run(world, env, seams):
    """Asked without --dry-run, a real atom writes its waiting state."""
    assert start.main(["--dry-run"], env) == 0
    assert seams.atom == [["store", "maintainer", "waiting", "--format", "json", "--dry-run"]]


def test_the_dry_run_of_a_nothing_row(world, env, seams, capsys):
    capsys.readouterr()
    assert start.main(["--dry-run"], env) == 0
    assert capsys.readouterr().out == (
        "foobar\n"
        "  waiting     0\n"
        "  holder      not read\n"
        "  start file  not read\n"
        "  verdict     NOTHING: nothing waits\n")
    assert seams.session == []


def test_the_dry_run_of_a_start_row(world, env, seams, capsys):
    capsys.readouterr()
    seams.waits = {STORE: ["ask-1", "ask-2"]}
    seams.session_answer = (0, "one\ntwo\n", "")
    assert start.main(["--dry-run"], env) == 0
    line = _line(world.folder)
    sha = subprocess.run(["git", "-C", str(world.repo), "rev-parse", "main"], check=True,
                         capture_output=True, text=True, env=env).stdout.strip()
    assert capsys.readouterr().out == (
        "foobar\n"
        "  waiting     2  <ask-1> <ask-2>\n"
        "  holder      none\n"
        "  start file  none\n"
        "  trust       yes\n"
        "  verdict     START: 2 asks wait and no seat holds foobar+maintainer\n"
        "  window      foobar:maintainer, on the default tmux server\n"
        f"  line        session {shlex.join(line)}\n"
        f"  pane PATH   {PANE_PATH}\n"
        f"  fetch       {world.repo} main at {sha[:7]}; the clone's origin/main at {sha[:7]}\n"
        "  session start --dry-run prints:\n"
        "    one\n"
        "    two\n")
    assert seams.session == [["start", "--dry-run"] + line[1:]]
    assert seams.fetched == []                           # no fetch in a dry run


def test_a_session_dry_run_that_fails_prints_the_failed_block(world, env, seams):
    seams.waits = {STORE: ["ask-1"]}
    seams.session_answer = (1, "", "bad agent\nsee above\n")
    row = _one(env)
    assert start.show(row, env)[-4:] == [
        "  session start --dry-run prints:",
        "  session start --dry-run failed (exit 1):",
        "    bad agent",
        "    see above"]


def test_session_maintainer_start_is_a_sub_verb():
    from sessiontools.maintainer import cli
    assert list(cli.SUBS)[-3:] == ["wake", "start", "starter"]
    assert cli.SUBS["start"] == "sessiontools.maintainer.start:build_parser"
    epilog = start.build_parser().epilog
    assert "Exit 0" in epilog and "Exit 1" in epilog and "Exit 2" in epilog


# ---------- the start file's writer --------------------------------------------

def test_write_start_then_read_start_gives_the_same_back(env, tmp_path):
    file = start.StartFile(NOW, 2, "@7", True, NOW + 2)
    start.write_start(STORE, file, env)
    assert start.read_start(STORE, env) == file
    text = start.start_path(STORE, env).read_text()
    assert text.endswith("}\n")
    assert json.loads(text) == {"at": NOW, "attempt": 2, "window": "@7", "mailed": True,
                                "gone": NOW + 2}
    start.write_start(STORE, start.StartFile(NOW, 1, None, False), env)
    assert start.read_start(STORE, env) == start.StartFile(NOW, 1, None, False)
    assert start.remove_start(STORE, env) is True
    assert start.remove_start(STORE, env) is False
    assert not os.path.lexists(start.start_path(STORE, env))
    start.start_path(STORE, env).symlink_to(tmp_path / "gone.json")
    assert start.remove_start(STORE, env) is True
    assert not os.path.lexists(start.start_path(STORE, env))


def test_the_start_file_is_its_five_keys_two_spaces_in(env):
    start.write_start(STORE, start.StartFile(5, 1, None, False), env)
    assert start.start_path(STORE, env).read_text() == (
        '{\n  "at": 5,\n  "attempt": 1,\n  "window": null,\n  "mailed": false,\n'
        '  "gone": null\n}\n')


# ---------- act ----------------------------------------------------------------

RECEIPT = ("session start: placed foobar+maintainer in tmux window 'maintainer' (@7) of "
           "session 'foobar' (created) -- session id minted in the pane; attach: tmux attach "
           "-t foobar\n")


def _row(env) -> start.Row:
    rows = start.plan(env, dry_run=False, now=NOW)
    assert [r.store for r in rows] == [STORE]
    return rows[0]


def _read(env):
    return start.read_start(STORE, env)


@pytest.mark.parametrize("age", [5, 600])
def test_act_with_a_live_seat_leaves_the_start_file(world, env, seams, age):
    """The holder may yet be gone inside start_min: the file is what counts it."""
    path = _start_file(env, at=NOW - age, attempt=1)
    before = path.read_bytes()
    seams.waits = {STORE: ["ask-1"]}
    seams.row = SimpleNamespace(to_dict=lambda now: {"short": "3f2a9c1b"})
    row = _row(env)
    assert row.holder == "live 3f2a9c1b"
    assert start.act(row, env, now=NOW) == []
    assert path.read_bytes() == before
    assert seams.session == []


def _held(world, pid: int, window="@4") -> str:
    where = "foobar:maintainer" + (f" ({window})" if window else "")
    return (f"A launch of foobar+maintainer has held its claim 600 s and no seat is live "
            f"(claim pid {pid}).\n"
            "\n"
            f"Window: {where}, on the default tmux server\n"
            "Waiting: 2\n"
            "  <ask-1>\n"
            "  <ask-2>\n"
            "\n"
            "Nothing more starts for foobar while it holds the claim. Its window is left as "
            "it is: it may wait at a prompt.\n")


@pytest.mark.parametrize("by,to", [("alice", "alice"), (None, STORE)])
def test_a_held_launch_is_mailed_once_and_its_window_left_alone(world, env, seams,
                                                                monkeypatch, by, to):
    pid = _live_claim(env, monkeypatch, NOW - 600)
    _start_file(env, at=NOW - 603, attempt=2, window="@4", gone=7)
    seams.waits = {STORE: ["ask-1", "ask-2"]}
    seams.by, seams.sent = by, (True, "")
    assert start.act(_row(env), env, now=NOW) == [
        f"mailed {to}: a launch holds its claim and no seat is live"]
    assert seams.mails == [(to, "foobar's maintainer launch has not come up",
                            _held(world, pid))]
    assert seams.senders == [("foobar+maintainer", env)]
    assert _read(env) == start.StartFile(NOW - 603, 2, "@4", True, 7)
    assert start.act(_row(env), env, now=NOW) == []                   # mailed: no more
    assert len(seams.mails) == 1
    assert (seams.session, seams.asked, seams.closed) == ([], [], [])


def test_a_held_launch_with_no_window_kept_names_none(world, env, seams, monkeypatch):
    pid = _live_claim(env, monkeypatch, NOW - 600)
    _start_file(env, at=NOW - 603, attempt=1)
    seams.waits = {STORE: ["ask-1", "ask-2"]}
    seams.by, seams.sent = "alice", (True, "")
    start.act(_row(env), env, now=NOW)
    assert seams.mails[0][2] == _held(world, pid, None)


def test_a_held_launch_whose_mail_was_not_sent_is_tried_again(world, env, seams, monkeypatch):
    _live_claim(env, monkeypatch, NOW - 600)
    path = _start_file(env, at=NOW - 603, attempt=1, window="@4")
    before = path.read_bytes()
    seams.waits = {STORE: ["ask-1"]}
    seams.by, seams.sent = "alice", (False, "message send exit 1: boom")
    for _ in range(2):
        assert start.act(_row(env), env, now=NOW) == [
            "could not mail alice (message send exit 1: boom)"]
    assert path.read_bytes() == before and len(seams.mails) == 2


def test_a_held_launch_the_starter_did_not_start_is_mailed_to_nobody(world, env, seams,
                                                                     monkeypatch):
    """No start file: nowhere to keep that the mail went. Started by hand."""
    _live_claim(env, monkeypatch, NOW - 600)
    seams.waits = {STORE: ["ask-1"]}
    row = _row(env)
    assert row.held == 600
    assert start.act(row, env, now=NOW) == []
    assert (seams.mails, seams.whose) == ([], [])
    assert not os.path.lexists(start.start_path(STORE, env))


def test_a_launch_not_yet_held_is_mailed_to_nobody(world, env, seams, monkeypatch):
    _live_claim(env, monkeypatch, NOW - 599)
    path = _start_file(env, at=NOW - 700, attempt=2, window="@4")
    before = path.read_bytes()
    seams.waits = {STORE: ["ask-1"]}
    assert start.act(_row(env), env, now=NOW) == []
    assert path.read_bytes() == before and (seams.mails, seams.whose) == ([], [])


def test_the_dry_run_of_a_held_launch(world, env, seams, monkeypatch, capsys):
    now = int(time.time())                               # main reads the clock
    pid = _live_claim(env, monkeypatch, now - 6000)
    path = _start_file(env, at=now - 6000, attempt=1, window="@4")
    before = path.read_bytes()
    seams.waits = {STORE: ["ask-1"]}
    capsys.readouterr()
    assert start.main(["--dry-run"], env) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[:3] == ["foobar", "  waiting     1  <ask-1>", f"  holder      claim pid {pid}"]
    assert out[3].startswith("  start file  60") and out[3].endswith(" s old")
    assert out[4].startswith("  verdict     NOTHING: a launch has held its claim 60")
    assert out[4].endswith(f" s and no seat is live (pid {pid}); start_min 10")
    assert len(out) == 5 and path.read_bytes() == before and seams.mails == []


def test_act_with_a_live_claim_leaves_the_start_file(world, env, seams, monkeypatch):
    _live_claim(env, monkeypatch)
    path = _start_file(env, at=NOW - 5, attempt=1)
    before = path.read_bytes()
    seams.waits = {STORE: ["ask-1"]}
    row = _row(env)
    assert row.holder.startswith("claim pid ")
    assert start.act(row, env, now=NOW) == []
    assert path.read_bytes() == before
    assert seams.session == []


@pytest.mark.parametrize("holder", ["live 3f2a9c1b", "claim pid 7"])
def test_a_live_holder_stops_act_whatever_else_the_row_says(world, env, seams, holder):
    """The judge makes no such row; act must still stop at a live holder."""
    path = _start_file(env, at=NOW - 5, attempt=2)
    before = path.read_bytes()
    file = start.read_start(STORE, env)
    for said in ("spent", "failed (attempt 2)"):
        for verdict in ("START", "NOTHING"):
            row = start.Row(STORE, ["ask-1"], holder=holder, start=said, verdict=verdict,
                            line=["start"], started=file, gone=NOW - 4)
            assert start.act(row, env, now=NOW) == []
            mailed = file._replace(mailed=True)             # held, and told before
            assert start.act(start.Row(STORE, ["ask-1"], holder=holder, start=said,
                                       verdict=verdict, line=["start"], started=mailed,
                                       held=600), env, now=NOW) == []
    assert path.read_bytes() == before
    assert (seams.session, seams.mails) == ([], [])


def test_a_spent_file_is_removed_then_written_and_the_seat_started(world, env, seams,
                                                                    monkeypatch):
    at = NOW - 600
    _start_file(env, at=at, attempt=1, window="@3")
    _gone_claim(env, at)
    seams.waits = {STORE: ["ask-1", "ask-2"]}
    events = []
    real_remove, real_write = start.remove_start, start.write_start

    def remove(store, env):
        events.append(("remove", store))
        return real_remove(store, env)

    def write(store, file, env):
        events.append(("write", file))
        real_write(store, file, env)
    monkeypatch.setattr(start, "remove_start", remove)
    monkeypatch.setattr(start, "write_start", write)
    seams.session_answer = lambda args: (events.append(("session",)) or (0, RECEIPT, ""))
    row = _row(env)
    assert (row.start, row.verdict) == ("spent", "START")
    assert _launched(start.act(row, env, now=NOW)) == [
        "removed its start file: spent",
        "started foobar+maintainer in foobar:maintainer (@7), start 1"]
    assert events == [("remove", STORE), ("write", start.StartFile(NOW, 1, None, False)),
                      ("session",), ("write", start.StartFile(NOW, 1, "@7", False))]
    assert seams.session == [_line(world.folder)]
    assert _read(env) == start.StartFile(NOW, 1, "@7", False)


def test_the_file_is_written_before_session_start_runs(world, env, seams):
    seams.waits = {STORE: ["ask-1"]}
    seen = []

    def session(args):
        seen.append(_read(env))
        return 0, "placed, with no window id\n", ""
    seams.session_answer = session
    assert _launched(start.act(_row(env), env, now=NOW)) == [
        "started foobar+maintainer in foobar:maintainer, start 1"]
    assert seen == [start.StartFile(NOW, 1, None, False)]
    assert _read(env) == start.StartFile(NOW, 1, None, False)


@pytest.mark.parametrize("err,said", [
    ("one\ntwo\n", "session start failed (exit 3): two; it counts as start 1"),
    ("", "session start failed (exit 3); it counts as start 1"),
])
def test_a_session_start_that_fails_leaves_the_file_counting_it(world, env, seams, err, said):
    seams.waits = {STORE: ["ask-1"]}
    seams.session_answer = (3, RECEIPT, err)
    assert _launched(start.act(_row(env), env, now=NOW)) == [said]
    assert _read(env) == start.StartFile(NOW, 1, None, False)


def test_the_second_start_closes_the_first_ones_dead_window(world, env, seams):
    _start_file(env, at=NOW - 600, attempt=1, window="@4")
    seams.waits = {STORE: ["ask-1"]}
    seams.dead, seams.closes = True, True
    seams.session_answer = (0, RECEIPT, "")
    row = _row(env)
    assert (row.verdict, row.attempt, row.started) == (
        "START", 2, start.StartFile(NOW - 600, 1, "@4", False))
    assert _launched(start.act(row, env, now=NOW)) == [
        "closed the first start's dead window (@4)",
        "started foobar+maintainer in foobar:maintainer (@7), start 2"]
    assert (seams.asked, seams.closed) == (["@4"], ["@4"])
    assert _read(env) == start.StartFile(NOW, 2, "@7", False)


@pytest.mark.parametrize("window,dead,closes,asked,closed", [
    ("@4", False, NO, ["@4"], []),            # live or gone: never closed
    ("@4", True, False, ["@4"], ["@4"]),      # kill-window refused: nothing said
    (None, NO, NO, [], []),                   # no window kept
])
def test_the_second_start_closes_no_window_that_is_not_dead(world, env, seams, window, dead,
                                                             closes, asked, closed):
    _start_file(env, at=NOW - 600, attempt=1, window=window)
    seams.waits = {STORE: ["ask-1"]}
    seams.dead, seams.closes = dead, closes
    seams.session_answer = (0, RECEIPT, "")
    assert _launched(start.act(_row(env), env, now=NOW)) == [
        "started foobar+maintainer in foobar:maintainer (@7), start 2"]
    assert (seams.asked, seams.closed) == (asked, closed)
    assert _read(env).attempt == 2


def _twice(world, window="@4") -> str:
    where = "foobar:maintainer" + (f" ({window})" if window else "")
    return ("foobar's maintainer was started twice and neither start left a seat running.\n"
            "\n"
            f"Window: {where}, on the default tmux server\n"
            "Waiting: 2\n"
            "  <ask-1>\n"
            "  <ask-2>\n"
            "\n"
            f"Nothing more starts for foobar until this runs: {_again(world)}\n")


@pytest.mark.parametrize("by,to", [("alice", "alice"), (None, STORE)])
def test_two_failed_starts_mail_the_seat_that_turned_it_on(world, env, seams, by, to):
    _start_file(env, at=NOW - 600, attempt=2, window="@4")
    seams.waits = {STORE: ["ask-1", "ask-2"]}
    seams.by, seams.sent = by, (True, "")
    row = _row(env)
    assert start.act(row, env, now=NOW) == [f"mailed {to}: two starts failed"]
    assert seams.whose == [STORE]
    assert seams.mails == [(to, "foobar's maintainer did not start, twice", _twice(world))]
    assert seams.senders == [("foobar+maintainer", env)]     # From, when the job names no seat
    assert _read(env) == start.StartFile(NOW - 600, 2, "@4", True)
    assert seams.session == [] and seams.closed == []


def test_the_mail_names_no_window_when_none_was_kept(world, env, seams):
    _start_file(env, at=NOW - 600, attempt=2)
    seams.waits = {STORE: ["ask-1", "ask-2"]}
    seams.by, seams.sent = "alice", (True, "")
    start.act(_row(env), env, now=NOW)
    assert seams.mails[0][2] == _twice(world, None)


def test_a_mail_not_sent_leaves_the_file_for_the_next_run(world, env, seams):
    path = _start_file(env, at=NOW - 600, attempt=2, window="@4")
    before = path.read_bytes()
    seams.waits = {STORE: ["ask-1", "ask-2"]}
    seams.by, seams.sent = "alice", (False, "message send exit 1: boom")
    assert start.act(_row(env), env, now=NOW) == [
        "could not mail alice (message send exit 1: boom)"]
    assert path.read_bytes() == before


def test_the_second_claimant_gone_is_counted_in_the_file_and_mailed(world, env, seams,
                                                                    monkeypatch):
    """Counted, the file is not spent at start_min: nothing more starts."""
    at = NOW - 5
    _start_file(env, at=at, attempt=2, window="@4")
    _gone_claim(env, at + 2)
    seams.waits = {STORE: ["ask-1", "ask-2"]}
    seams.by, seams.sent = "alice", (True, "")
    assert start.act(_row(env), env, now=NOW) == ["mailed alice: two starts failed"]
    assert seams.mails == [("alice", "foobar's maintainer did not start, twice", _twice(world))]
    assert _read(env) == start.StartFile(at, 2, "@4", True, at + 2)
    writes = []
    monkeypatch.setattr(start, "write_start", lambda *a: writes.append(a))
    for now in (NOW + 1, at + 600, at + 6000):
        row = start.plan(env, dry_run=False, now=now)[0]
        assert (row.start, row.verdict) == ("failed (attempt 2)", "NOTHING")
        assert start.act(row, env, now=now) == []
    assert writes == [] and len(seams.mails) == 1 and seams.session == []


def test_a_claimant_gone_is_counted_though_the_mail_was_not_sent(world, env, seams):
    at = NOW - 5
    _start_file(env, at=at, attempt=2, window="@4")
    _gone_claim(env, at + 2)
    seams.waits = {STORE: ["ask-1"]}
    seams.by, seams.sent = "alice", (False, "message send exit 1: boom")
    assert start.act(_row(env), env, now=NOW) == [
        "could not mail alice (message send exit 1: boom)"]
    assert _read(env) == start.StartFile(at, 2, "@4", False, at + 2)
    seams.sent = (True, "")
    row = start.plan(env, dry_run=False, now=at + 600)[0]         # at start_min: still failed
    assert start.act(row, env, now=at + 600) == ["mailed alice: two starts failed"]
    assert _read(env) == start.StartFile(at, 2, "@4", True, at + 2)


def test_a_first_claimant_gone_on_a_store_that_is_skipped_is_counted(world, env, seams):
    """No tmux: start 2 cannot run. The count holds until it can."""
    at = NOW - 5
    _start_file(env, at=at, attempt=1, window="@4")
    _gone_claim(env, at + 2)
    seams.waits = {STORE: ["ask-1"]}
    seams.up = False
    row = _row(env)
    assert (row.verdict, row.start) == ("SKIP", "failed (attempt 1)")
    assert start.act(row, env, now=NOW) == []
    assert _read(env) == start.StartFile(at, 1, "@4", False, at + 2)
    assert (seams.mails, seams.whose, seams.asked, seams.session) == ([], [], [], [])
    seams.up, seams.dead, seams.closes = True, True, True
    seams.session_answer = (0, RECEIPT, "")
    row = start.plan(env, dry_run=False, now=at + 600)[0]
    assert (row.start, row.verdict, row.attempt) == ("failed (attempt 1)", "START", 2)
    assert _launched(start.act(row, env, now=at + 600)) == [
        "closed the first start's dead window (@4)",
        "started foobar+maintainer in foobar:maintainer (@7), start 2"]
    assert _read(env) == start.StartFile(at + 600, 2, "@7", False, None)


def test_two_failed_starts_already_mailed_are_mailed_no_more(world, env, seams):
    _start_file(env, at=NOW - 600, attempt=2, window="@4", mailed=True)
    seams.waits = {STORE: ["ask-1"]}
    assert start.act(_row(env), env, now=NOW) == []
    assert (seams.mails, seams.whose) == ([], [])


def test_a_start_under_way_is_left_alone_and_nobody_is_mailed(world, env, seams):
    """A young file is NOTHING and not mailed, as two failed starts are:
    only the failed ones mail."""
    path = _start_file(env, at=NOW - 5, attempt=2, window="@4")
    before = path.read_bytes()
    seams.waits = {STORE: ["ask-1"]}
    row = _row(env)
    assert (row.verdict, row.start) == ("NOTHING", "young (5 s)")
    assert start.act(row, env, now=NOW) == []
    assert path.read_bytes() == before
    assert (seams.mails, seams.whose, seams.session) == ([], [], [])


def test_one_failed_start_on_a_store_that_is_skipped_mails_nobody(world, env, seams):
    """The first start failed and the second cannot run (no tmux): that is
    one failed start, not two."""
    path = _start_file(env, at=NOW - 600, attempt=1, window="@4")
    before = path.read_bytes()
    seams.waits = {STORE: ["ask-1"]}
    seams.up = False
    row = _row(env)
    assert (row.verdict, row.start) == ("SKIP", "failed (attempt 1)")
    assert start.act(row, env, now=NOW) == []
    assert path.read_bytes() == before
    assert (seams.mails, seams.whose, seams.asked, seams.session) == ([], [], [], [])


def test_a_second_start_that_fails_counts_as_start_2(world, env, seams):
    _start_file(env, at=NOW - 600, attempt=1)
    seams.waits = {STORE: ["ask-1"]}
    seams.session_answer = (3, "", "boom\n")
    assert _launched(start.act(_row(env), env, now=NOW)) == [
        "session start failed (exit 3): boom; it counts as start 2"]
    assert _read(env) == start.StartFile(NOW, 2, None, False)


@pytest.mark.parametrize("out", [
    "session start: placed x@1 in tmux window 'maintainer' (@7) of session 'foobar'\n",
    "session start: placed foobar+maintainer in window (@7), not (@9)\n",
])
def test_the_window_is_the_receipts_first_id_in_brackets(world, env, seams, out):
    seams.waits = {STORE: ["ask-1"]}
    seams.session_answer = (0, out, "")
    assert _launched(start.act(_row(env), env, now=NOW)) == [
        "started foobar+maintainer in foobar:maintainer (@7), start 1"]
    assert _read(env).window == "@7"


def test_a_row_whose_why_holds_no_on_line_is_mailed_the_plain_one(env, seams):
    """The judge's why for two failed starts always holds `on`'s line; a
    row built another way still names a line to run."""
    file = start.StartFile(NOW - 600, 2, None, False)
    start.write_start(STORE, file, env)
    row = start.Row(STORE, ["ask-1"], holder="none", start="failed (attempt 2)",
                    verdict="NOTHING", why="something else", started=file)
    seams.by, seams.sent = None, (True, "")
    assert start.act(row, env, now=NOW) == ["mailed foobar: two starts failed"]
    assert seams.mails[0][2].endswith(
        "\nNothing more starts for foobar until this runs: atom store maintainer on foobar\n")


# ---------- the plain run ------------------------------------------------------

def test_a_plain_run_with_no_store_prints_nothing(env, seams, capsys):
    capsys.readouterr()
    assert start.main([], env) == 0
    assert capsys.readouterr() == ("", "")
    assert (seams.atom, seams.session, seams.tmux, seams.live) == ([], [], 0, [])


def test_a_plain_run_launches_a_start_row(world, env, seams, capsys):
    seams.waits = {STORE: ["ask-1"]}
    seams.session_answer = (0, RECEIPT, "")
    capsys.readouterr()
    assert start.main([], env) == 0
    assert capsys.readouterr() == (
        (f"foobar: {FETCH}\n"
         "foobar: started foobar+maintainer in foobar:maintainer (@7), start 1\n"), "")
    assert seams.atom == [["store", "maintainer", "waiting", "--format", "json"]]
    assert seams.session == [_line(world.folder)]
    assert _read(env).window == "@7"


def test_a_plain_run_says_a_skip_on_stderr_and_exits_0(world, env, seams, capsys):
    seams.waits = {STORE: ["ask-1"]}
    seams.up = False
    capsys.readouterr()
    assert start.main([], env) == 0
    assert capsys.readouterr() == ("", "foobar: SKIP: no tmux server; none is born from here\n")
    assert seams.session == []


def test_a_plain_run_with_nothing_to_do_prints_nothing(world, env, seams, capsys):
    capsys.readouterr()
    assert start.main([], env) == 0
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("error,said", [
    (OSError(28, "No space left on device"), "[Errno 28] No space left on device"),
    (ValueError("boom"), "boom"),                    # an error of any kind, not the disk's alone
])
def test_one_stores_failure_is_said_and_the_next_still_starts(world, env, seams, tmp_path,
                                                             monkeypatch, capsys, error, said):
    folder = tmp_path / "beta"
    folder.mkdir()
    changed.record_path("beta", env).write_text(json.dumps({"folder": str(folder)}))
    _fenced(env, "beta", folder)
    _trust(env, world.repo, world.folder, folder)
    seams.waits = {"beta": ["ask-2"], STORE: ["ask-1"]}
    seams.session_answer = (0, RECEIPT, "")
    real = start.write_start

    def write(store, file, env):
        if store == "beta":
            raise error
        real(store, file, env)
    monkeypatch.setattr(start, "write_start", write)
    capsys.readouterr()
    assert start.main([], env) == 1
    assert capsys.readouterr() == (
        (f"foobar: {FETCH}\n"
         "foobar: started foobar+maintainer in foobar:maintainer (@7), start 1\n"),
        f"beta: failed: {said}\n")
    assert seams.session == [_line(world.folder)]            # beta never launched


def test_a_skipped_store_still_loses_its_spent_file(world, env, seams, capsys):
    at = int(time.time()) - 600                          # main reads the clock
    path = _start_file(env, at=at, attempt=1, window="@3")
    _gone_claim(env, at)
    seams.waits = {STORE: ["ask-1"]}
    seams.up = False
    capsys.readouterr()
    assert start.main([], env) == 0
    assert capsys.readouterr() == (
        "foobar: removed its start file: spent\n",
        "foobar: SKIP: no tmux server; none is born from here\n")
    assert not os.path.lexists(path)


def test_a_plain_run_judges_by_one_reading_of_the_clock(world, env, seams, monkeypatch, capsys):
    """A start 590 s old is under way at the run's first reading, with
    start_min 10; read again 1000 s on, it would be a failed one."""
    readings = []

    def clock():
        readings.append(NOW if not readings else NOW + 1000)
        return readings[-1]
    monkeypatch.setattr(start, "time", SimpleNamespace(time=clock))
    path = _start_file(env, at=NOW - 590, attempt=1)
    before = path.read_bytes()
    seams.waits = {STORE: ["ask-1"]}
    capsys.readouterr()
    assert start.main([], env) == 0
    assert capsys.readouterr() == ("", "")
    assert (path.read_bytes(), seams.session, readings) == (before, [], [NOW])


def test_a_plain_runs_start_is_dated_by_that_reading_in_whole_seconds(world, env, seams,
                                                                    monkeypatch):
    monkeypatch.setattr(start, "time", SimpleNamespace(time=lambda: NOW + 0.9))
    seams.waits = {STORE: ["ask-1"]}
    seams.session_answer = (0, RECEIPT, "")
    assert start.main([], env) == 0
    assert _read(env) == start.StartFile(NOW, 1, "@7", False)


def test_a_plain_run_inside_an_atom_hook_is_exit_2_before_anything(world, env, seams, capsys):
    capsys.readouterr()
    assert start.main([], {**env, "ATOM_HOOK": "x"}) == 2
    assert capsys.readouterr() == (
        "", "session maintainer start: not run from inside an atom hook (ATOM_HOOK=x)\n")
    assert (seams.atom, seams.live, seams.tmux, seams.session) == ([], [], 0, [])


def test_a_plain_run_where_atom_fails_is_exit_1_and_one_line(world, env, seams, capsys):
    capsys.readouterr()
    seams.atom_answer = (2, "", "boom\n")
    assert start.main([], env) == 1
    assert capsys.readouterr() == (
        "", "session maintainer start: atom store maintainer waiting: exit 2: boom\n")


@pytest.mark.parametrize("attempt", [1, 2])
def test_the_dry_run_writes_nothing_and_mails_nothing(world, env, seams, attempt):
    path = _start_file(env, at=int(time.time()) - 600, attempt=attempt, window="@4")
    before = path.read_bytes()                      # main reads the clock: a failed start
    seams.waits = {STORE: ["ask-1"]}
    seams.session_answer = (0, "dry\n", "")
    assert start.main(["--dry-run"], env) == 0
    assert path.read_bytes() == before
    assert seams.session == ([["start", "--dry-run"] + _line(world.folder)[1:]]
                             if attempt == 1 else [])
    assert (seams.mails, seams.asked, seams.closed) == ([], [], [])


# ---------- the seams, for real ------------------------------------------------

def _sh(folder: Path, name: str, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text("#!/bin/sh\n" + text + "\n")
    path.chmod(0o755)
    return path


def test_run_atom_finds_atom_on_envs_path_not_the_callers(tmp_path, env, monkeypatch):
    _sh(tmp_path / "theirs", "atom", 'echo "wrong"')
    monkeypatch.setenv("PATH", str(tmp_path / "theirs"))
    _sh(tmp_path / "bin", "atom", 'echo "argv: $*"; echo "err" >&2; exit 3')
    child = {**env, "PATH": str(tmp_path / "bin")}
    assert start.run_atom(["store", "maintainer", "waiting"], child) == (3, "argv: store maintainer waiting\n",
                                                                "err\n")


def test_run_atom_takes_the_hosts_atom_with_a_tilde(tmp_path, env):
    _sh(Path(env["HOME"]) / "tools", "atom", 'echo "mine $1"')
    _host(env, {"atom": "~/tools/atom"})
    child = {**env, "PATH": str(tmp_path / "empty")}
    assert start.run_atom(["x"], child) == (0, "mine x\n", "")


@pytest.mark.parametrize("value", [3, ""])
def test_a_hosts_atom_that_is_not_a_name_is_atom_on_path(tmp_path, env, monkeypatch, value):
    monkeypatch.setattr(start, "host", lambda env: {"atom": value})
    _sh(tmp_path / "bin", "atom", 'echo "on PATH"')
    assert start.run_atom(["x"], {**env, "PATH": str(tmp_path / "bin")}) == (0, "on PATH\n", "")


def test_run_atom_with_a_path_that_is_not_there_is_127(tmp_path, env):
    gone = tmp_path / "gone" / "atom"
    _host(env, {"atom": str(gone)})
    assert start.run_atom(["x"], env) == (
        127, "", f"atom: [Errno 2] No such file or directory: '{gone}'")


def test_run_atom_with_a_hosts_layer_that_cannot_be_read_is_2(env, monkeypatch):
    def broken(*a, **k):
        raise settings.SettingsError("first line\nsecond line")
    monkeypatch.setattr(settings, "resolve", broken)
    assert start.run_atom(["x"], env) == (
        2, "", "the host's maintainer.atom cannot be read: first line")


def _stand_in(monkeypatch, run) -> None:
    """Stand-ins for start's own two names: the real modules stay whole for
    every fixture that runs a command while the test is up."""
    monkeypatch.setattr(start, "shutil",
                        SimpleNamespace(which=lambda name, path=None: f"/bin/{name}"))
    monkeypatch.setattr(start, "subprocess", SimpleNamespace(
        run=run, DEVNULL=subprocess.DEVNULL, TimeoutExpired=subprocess.TimeoutExpired))


def test_a_seam_hands_its_child_envs_whole_environment_and_no_stdin(env, monkeypatch):
    """pytest puts /dev/null on fd 0 for every test, so what a real child
    reads there says nothing: read the call itself."""
    seen = []

    def spy(argv, **kw):
        seen.append({**kw, "argv": argv})
        return subprocess.CompletedProcess(argv, 5, "out", "err")
    _stand_in(monkeypatch, spy)
    child = {**env, "PATH": "/bin", "K": "v"}
    assert start.run_session(["start"], child) == (5, "out", "err")
    assert start.run_atom(["x"], child) == (5, "out", "err")
    assert [call["argv"] for call in seen] == [["/bin/session", "start"], ["/bin/atom", "x"]]
    for call in seen:
        assert call["env"] == child and call["stdin"] is subprocess.DEVNULL
        assert call["timeout"] == start.TIMEOUT_S
        assert call["capture_output"] is True and call["text"] is True


def test_a_child_that_does_not_answer_is_124(env, monkeypatch):
    def hang(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"])
    _stand_in(monkeypatch, hang)
    child = {**env, "PATH": "/bin"}
    assert start.run_session(["start"], child) == (124, "", "session did not answer in 120 s")
    assert start.run_atom(["x"], child) == (124, "", "atom did not answer in 120 s")


def test_run_atom_with_none_is_127(tmp_path, env):
    (tmp_path / "empty").mkdir()
    assert start.run_atom(["x"], {**env, "PATH": str(tmp_path / "empty")}) == (
        127, "", "no atom command (maintainer.atom, else atom on PATH)")


def test_run_session_finds_session_on_envs_path_not_the_callers(tmp_path, env, monkeypatch):
    _sh(tmp_path / "theirs", "session", 'echo "wrong"')
    monkeypatch.setenv("PATH", str(tmp_path / "theirs"))
    _sh(tmp_path / "bin", "session", 'echo "argv: $*"; exit 4')
    child = {**env, "PATH": str(tmp_path / "bin")}
    assert start.run_session(["start", "--dry-run"], child) == (4, "argv: start --dry-run\n", "")


def test_run_session_with_none_is_127(tmp_path, env):
    (tmp_path / "empty").mkdir()
    assert start.run_session(["x"], {**env, "PATH": str(tmp_path / "empty")}) == (
        127, "", "no session command on PATH")


def test_tmux_up_asks_the_ambient_server_with_a_timeout_and_no_venv(env, monkeypatch):
    calls = []
    answer = SimpleNamespace(returncode=0)

    def run(arguments, socket=None, env=None, timeout=None):
        calls.append((arguments, socket, env, timeout))
        return answer
    monkeypatch.setattr(tmux, "run", run)
    child = {**env, "VIRTUAL_ENV": "/venv", "PATH": "/venv/bin:/bin"}
    assert start.tmux_up(child) is True
    [(arguments, socket, passed, timeout)] = calls
    assert (arguments, socket, timeout) == (["list-sessions"], None, start.TMUX_TIMEOUT_S)
    assert "VIRTUAL_ENV" not in passed and passed["PATH"] == "/bin"
    answer.returncode = 1
    assert start.tmux_up(child) is False


@pytest.mark.parametrize("error", [OSError("no tmux"), subprocess.TimeoutExpired("tmux", 10)])
def test_tmux_up_is_false_when_tmux_is_not_there_or_hangs(env, monkeypatch, error):
    def gone(*a, **k):
        raise error
    monkeypatch.setattr(tmux, "run", gone)
    assert start.tmux_up(env) is False


def _tmux_answers(monkeypatch, code=0, out=""):
    calls = []

    def run(arguments, socket=None, env=None, timeout=None):
        calls.append((arguments, socket, env, timeout))
        return SimpleNamespace(returncode=code, stdout=out, stderr="")
    monkeypatch.setattr(tmux, "run", run)
    return calls


@pytest.mark.parametrize("code,out,dead", [
    (0, "1\n1\n", True), (0, "1\n", True), (0, "1\n0\n", False), (0, "", False),
    (1, "1\n", False),
])
def test_window_dead_is_every_pane_dead(env, monkeypatch, code, out, dead):
    calls = _tmux_answers(monkeypatch, code, out)
    child = {**env, "VIRTUAL_ENV": "/venv", "PATH": "/venv/bin:/bin"}
    assert start.window_dead("@4", child) is dead
    [(arguments, socket, passed, timeout)] = calls
    assert (arguments, socket, timeout) == (
        ["list-panes", "-t", "@4", "-F", "#{pane_dead}"], None, start.TMUX_TIMEOUT_S)
    assert "VIRTUAL_ENV" not in passed and passed["PATH"] == "/bin"


@pytest.mark.parametrize("code,closed", [(0, True), (1, False)])
def test_close_window_kills_it_through_tmux(env, monkeypatch, code, closed):
    calls = _tmux_answers(monkeypatch, code)
    child = {**env, "VIRTUAL_ENV": "/venv", "PATH": "/venv/bin:/bin"}
    assert start.close_window("@4", child) is closed
    [(arguments, socket, passed, timeout)] = calls
    assert (arguments, socket, timeout) == (["kill-window", "-t", "@4"], None,
                                            start.TMUX_TIMEOUT_S)
    assert "VIRTUAL_ENV" not in passed


@pytest.mark.parametrize("error", [OSError("no tmux"), subprocess.TimeoutExpired("tmux", 10)])
def test_window_seams_are_false_when_tmux_is_not_there_or_hangs(env, monkeypatch, error):
    def gone(*a, **k):
        raise error
    monkeypatch.setattr(tmux, "run", gone)
    assert start.window_dead("@4", env) is False
    assert start.close_window("@4", env) is False


@pytest.mark.parametrize("answer,by", [
    ((0, json.dumps([{"store": STORE, "by": "alice"}]), ""), "alice"),
    ((0, json.dumps([{"store": STORE, "by": None}]), ""), None),
    ((0, json.dumps([{"store": STORE, "by": ""}]), ""), None),
    ((0, json.dumps([{"store": STORE, "by": 3}]), ""), None),
    ((0, "[]", ""), None),
    ((0, "[1]", ""), None),
    ((0, json.dumps({"by": "alice"}), ""), None),
    ((2, json.dumps([{"store": STORE, "by": "alice"}]), "no store\n"), None),
    ((0, "not json", ""), None),
])
def test_turned_on_by_reads_atoms_status(env, monkeypatch, answer, by):
    calls = []

    def atom(args, env):
        calls.append(list(args))
        return answer
    monkeypatch.setattr(start, "run_atom", atom)
    assert start.turned_on_by(STORE, env) == by
    assert calls == [["store", "maintainer", "status", STORE, "--format", "json"]]


def test_send_is_idles_send():
    from sessiontools import idle
    assert start.send is idle.send


def test_a_start_line_names_the_seat_that_turned_it_on_as_parent(world, env, seams, monkeypatch):
    seams.waits, seams.by = {STORE: ["ask-1"]}, "alice"
    monkeypatch.setattr(parent, "seat_address", lambda seat, env: f"{seat}@h")
    line = _one(env).line
    assert line[line.index("--parent") + 1] == "alice@h"
