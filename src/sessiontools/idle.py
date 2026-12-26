"""`session reap --class idle`: close a role seat when it is done idling.

The task class (`reap`, with no `--class`) closes a seat whose TASK is done.
A role seat (a store's maintainer) has no task: it answers asks, parks, and
waits. This module is its class. A seat is in it only when a layer of its
OWN (its agent file, its seat or its session) sets `idle.close_min`
(`role_settings`), or `idle.ask_min` alone: then it is asked and never
nudged or closed (packet 3); the template and host layers do not count, so no host
default can pull every seat in. Then, each tick:

- PARKED (`parked`): `session park --check`, read as another seat, exits 0;
  or exits 1 with `mail` the only check not at PASS and no unread mail the
  pager WOKE for. The pager writes what it did with each mail to
  `<session dir>/mail/verdicts` (`message_id`, `action`). Only an unread
  id whose action is `ride` rode in (an ask for another seat, a finding
  heard on the project's box) and does not undo a park. Every other
  action (`wake`, `start`, a word this code has never seen) counts as
  woke, and so does an unread id with NO verdict line: nothing says
  either rode.
  A parked seat CLOSEs once `work_ended_at` is `idle.close_min` old.
- ASK (v6): at `idle.ask_min` idle, a seat not parked and not settled is
  ASKed, once a stretch: one mail to its session box, "work your top ask,
  or park". `asked_at` goes in `idle.json`; the ask's own turn does not
  restart the stretch. No ask while the 7-day limit reads above ASK_LIMIT
  percent (`week_percent`); a limit that cannot be read is said in the mail.
  The mail names the seat's top asks, read by its seat word after the
  record (`Class.asks_of`); a seat with none to take, each open ask
  waiting on the user, is not asked (packet 3).
- NOT PARKED: at `idle.nudge_min` idle it is NUDGEd, once: one mail to its
  session box, "Settle now". The nudge, and the idle start it saw, go in
  `<session dir>/idle.json`. At `idle.close_min` from that idle start (the
  nudge's own turn not counting), `idle.unparked: close` CLOSEs it when
  park's `tree` and `work` checks pass, else KEEPs it; `keep` KEEPs it.
  A KEEP is mailed once, to `idle.keep_mail_to`, else the store's box.
  Both mails are From the session they are about, by its name, when the
  tick's own environment names no seat (`send`).
- `--now SHORT` (`now_verdict`): CLOSE that seat now when `tree` and `work`
  pass, else KEEP with the tree check's line. `atom store maintainer off` calls it.

Every gate can only KEEP, as in the task class: an unreadable setting, an
unreadable record or a check that is not PASS keeps the seat. The close
itself is the task class's `reap.act`, every gate re-read at the act.
Nothing here sends or writes without `--nudge` (mail) or `--yes` (close).
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sessiontools import operator, park, role_settings
from sessiontools.claude_code import PANE_FREE, pane_reading

#: The verdict that mails a seat to settle. CLOSE and KEEP are reap's.
NUDGE = "NUDGE"
#: The verdict that mails a seat to work its top ask, or park (v6).
ASK = "ASK"

#: The per-seat record, in its session dir.
STATE = "idle.json"
STATE_VERSION = 1
#: Over this many tokens a settled seat still gets the backstop nudge (v6).
SETTLED_MAX = 150_000

#: The one pager ACTION that lets a park stand: the mail rode in. The
#: verdicts file holds actions (sessionmail's `rules.Action`: `start`,
#: `wake`, `ride`), not rule verbs. Every other word is read as woke, so
#: an action added later fails safe.
RODE = "ride"

#: The nudge's words.
NUDGE_SUBJECT = "Settle now: write your letter and park"
#: The nudge of a park_close seat found unclean after a clean park. It asks
#: for a park and nothing else: that park, finding the tree unclean, sends the
#: store the seat's signed note. Told to "save or remove it" first, one probe
#: seat deleted a file it had not written and parked clean, and the store
#: heard nothing (s12, 13 Dec).
UNCLEAN_SUBJECT = "Not clean since your park: park again, change nothing"
#: The ask's words.
ASK_SUBJECT = "Idle {} min: work your top ask, or park"
#: No ask while the 7-day limit reads above this percent.
ASK_LIMIT = 70.0
#: How many of the seat's asks the ask mail names, top first (packet 3:
#: the page names the next ask by rank).
ASK_ROWS = 3
#: The usage window the ask's gate reads.
WEEK_WINDOW = "7d"

#: How long one `message send` may take.
SEND_SECONDS = 30.0

#: The variable that names the sender to `message send`: it reads its From
#: in the environment, and has no --from.
SENDER_VAR = "CLAUDE_CODE_AGENT"

#: `message send`'s exit for a mail it refused before it sent a byte. An
#: environment that names no sender is one such refusal.
REFUSED = 2

#: The layers that may put a seat in the class: its own.
OWN_LAYERS = ("agent", "seat", "session")


# --- the settings -----------------------------------------------------------------

@dataclass(frozen=True)
class Times:
    """A seat's idle settings, in minutes. CLOSE_MIN puts it in the class;
    NUDGE_MIN None is no nudge; UNPARKED is `close` or `keep` (unset or
    unknown: keep, the side that closes less); MAIL_TO None is the store box;
    ASK_MIN None is no ask. ASK_MIN alone puts it in the class too (packet
    3): CLOSE_MIN None is ask only, never nudged
    and never closed."""

    close_min: int | None
    nudge_min: int | None
    unparked: str
    mail_to: str | None
    ask_min: int | None = None


def _minutes(value: Any) -> int | None:
    """VALUE as whole minutes above zero, else None. A boolean is not one."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None
    return value


def times(sid: str, env: Mapping[str, str] | None = None) -> Times | None:
    """SID's idle settings from its own layers, or None: not in the class.
    The agent and seat are the session record's (`settings.identity`). A
    layer that cannot be read raises (settings.SettingsError, OSError):
    the caller keeps the seat."""
    from sessiontools import settings
    agent, seat = settings.identity(sid, env)
    srcs = [s for s in settings.sources(role_settings.TOOL, sid, agent, seat, env)
            if s.layer in OWN_LAYERS]
    merged = settings.merge(srcs)[0]
    block = merged.get(role_settings.IDLE)
    if not isinstance(block, dict):
        return None
    close = _minutes(block.get(role_settings.CLOSE_MIN))
    ask = _minutes(block.get(role_settings.ASK_MIN))
    mail_to = block.get(role_settings.KEEP_MAIL_TO)
    mail_to = mail_to.strip() if isinstance(mail_to, str) and mail_to.strip() else None
    if close is None:
        # Ask only (packet 3): the ask, and no nudge, close or unparked word.
        return Times(None, None, role_settings.KEEP, mail_to, ask) if ask is not None else None
    unparked = block.get(role_settings.UNPARKED)
    return Times(close, _minutes(block.get(role_settings.NUDGE_MIN)),
                 unparked if unparked in role_settings.UNPARKED_VALUES else role_settings.KEEP,
                 mail_to, ask)


def park_close(sid: str, env: Mapping[str, str] | None = None) -> bool:
    """True only when SID's own layers hold `idle.park_close` as the boolean
    True. A layer that cannot be read raises, as in `times`."""
    from sessiontools import settings
    agent, seat = settings.identity(sid, env)
    srcs = [s for s in settings.sources(role_settings.TOOL, sid, agent, seat, env)
            if s.layer in OWN_LAYERS]
    block = settings.merge(srcs)[0].get(role_settings.IDLE)
    return isinstance(block, dict) and block.get(role_settings.PARK_CLOSE) is True


def store_box(name: str | None) -> str | None:
    """The store a role seat serves: its name's part before `+`
    (`foobar+maintainer` -> `foobar`). None when there is no `+`."""
    if not name or "+" not in name:
        return None
    head = name.split("+", 1)[0].strip()
    return head or None


# --- parked -----------------------------------------------------------------------

def woke(sid: str, env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Message-ID (bare) -> the pager's action, from SID's verdicts file; the
    last line for an id wins. No file: {}. A line that is not a verdict is
    passed over. Raises OSError when the file is there and cannot be read."""
    from sessiontools import settings
    path = settings.session_dir(sid, env) / "mail" / "verdicts"
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return {}
    out: dict[str, str] = {}
    for line in text.splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and isinstance(rec.get("message_id"), str) \
                and isinstance(rec.get("action"), str):
            out[rec["message_id"].strip().strip("<>")] = rec["action"]
    return out


def woke_unread(unread: park.Unread, actions: Mapping[str, str]) -> list[str]:
    """The unread mail the pager put before the seat: every id whose action
    is not RODE (a wake, a start, an unknown word, or no verdict line at
    all: nothing says it rode), and a file with no Message-ID (it can be
    looked up nowhere). Shown as a check names them."""
    out = [f"<{m}>" for m in unread.ids if actions.get(m) != RODE]
    return out + list(unread.nameless)


@dataclass(frozen=True)
class Parked:
    """A seat's park, read from another seat. PARKED is the class's rule;
    WHY says which way and why; RECORD and CHECKS are park's own reads."""

    parked: bool
    why: str
    record: park.Record | None
    checks: tuple[park.Check, ...]
    facts: park.Facts | None = None
    stands: bool = False

    def check(self, name: str) -> park.Check | None:
        return next((c for c in self.checks if c.name == name), None)


@dataclass
class Reads:
    """What judging one seat reads, each a seam for tests. CHECKS runs park's
    five checks as another seat, returning (record, read_why, facts,
    checks); UNREAD the session box's unread mail; ACTIONS the verdicts;
    CONTEXT the seat's context in tokens (None: unknown); WEEK the 7-day
    limit's percent (None: unread; default `week_percent`); ASKS the seat's
    asks to do, by rank, given its seat word (default `asks_to_do`); SEAT the
    seat word of a listed row (default `listing.seats`; None: no seat)."""

    checks: Callable[[Any, dict, object], tuple] | None = None
    context: Callable[[Any], int | None] | None = None
    week: Callable[[], float | None] | None = None
    unread: Callable[[str], park.Unread] | None = None
    actions: Callable[[str], Mapping[str, str]] | None = None
    asks: Callable[[str], list[str]] | None = None
    seat: Callable[[Any], str | None] | None = None
    env: Mapping[str, str] = field(default_factory=lambda: dict(os.environ))


def _park_checks(session: Any, table: dict, listeners: object,
                 env: Mapping[str, str]) -> tuple:
    """`session park --check SEAT`'s reads, in process: the record, the
    transcript and the four live checks, read as ANOTHER seat (no own pid,
    no subscriptions known), then park's own mail proof rule."""
    sid = session.id
    record, read_why = park.read(park.record_path(sid, env), sid)
    facts = park.read_transcript(sid, session.cwd, env)
    world = park.World(sid, session, table, facts, env, None, listeners, [], None)
    checks = park.run_checks(world, record.promises if record else None)
    return record, read_why, facts, park._other_seat_mail(checks, record)


def parked(session: Any, table: dict, listeners: object, reads: Reads) -> Parked:
    """The class's parked rule for SESSION (module docstring)."""
    env = reads.env
    run = reads.checks or (lambda s, t, ls: _park_checks(s, t, ls, env))
    record, read_why, facts, checks = run(session, table, listeners)
    rep = park.report(session.id, session.name, record, read_why, facts, session, checks)
    code = rep.exit_code()
    stands = code in (park.EXIT_CLEAN, park.EXIT_NOT_CLEAN)
    if code == park.EXIT_CLEAN:
        return Parked(True, "parked clean", record, checks, facts, stands)
    if code != park.EXIT_NOT_CLEAN:
        return Parked(False, f"not parked ({rep.why_not_parked})", record, checks, facts)
    others = [c for c in checks if c.word != park.PASS]
    if any(c.name != "mail" for c in others):
        named = ", ".join(f"{c.name} {c.word}" for c in others if c.name != "mail")
        return Parked(False, f"parked, not clean ({named})", record, checks, facts, True)
    unread = (reads.unread or (lambda sid: park.unread_mail(sid, env)))(session.id)
    if unread.verdict is not None and unread.verdict.word != park.PASS:
        return Parked(False, f"parked, mail {unread.verdict.word} ({unread.verdict.why})",
                      record, checks, facts, True)
    if unread.unknowns or unread.refused:
        return Parked(False, f"parked, mail unreadable ({'; '.join(unread.unknowns) or 'refused supersede'})",
                      record, checks, facts, True)
    actions = (reads.actions or (lambda sid: woke(sid, env)))(session.id)
    before = woke_unread(unread, actions)
    if before:
        return Parked(False, f"parked, but unread mail woke it: {park._count(before)}",
                      record, checks, facts, True)
    rode = len(unread.ids)
    return Parked(True, f"parked; {rode} unread rode in" if rode else "parked", record, checks, facts, True)


# --- the record of a nudge ----------------------------------------------------------

@dataclass(frozen=True)
class State:
    """`<session dir>/idle.json`: the idle start the nudge saw, when it was
    sent, when a KEEP was mailed, and when the ask was sent. Times are epoch
    seconds."""

    idle_start: float
    nudged_at: float | None = None
    told_at: float | None = None
    asked_at: float | None = None
    nudge_digest: str | None = None

    def to_dict(self) -> dict:
        return {"v": STATE_VERSION, "idle_start": self.idle_start,
                "nudged_at": self.nudged_at, "told_at": self.told_at,
                "asked_at": self.asked_at,
                "nudge_digest": self.nudge_digest}


def state_path(sid: str, env: Mapping[str, str] | None = None) -> Path:
    from sessiontools import settings
    return settings.session_dir(sid, env) / STATE


def _time(value: Any) -> float | None:
    return park._number(value)


def read_state(sid: str, env: Mapping[str, str] | None = None) -> State | None:
    """SID's record, or None: no file, or not a whole v1 record (read as no
    record: the next tick nudges again, the side that closes less)."""
    try:
        data = json.loads(state_path(sid, env).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("v") != STATE_VERSION:
        return None
    start = _time(data.get("idle_start"))
    if start is None:
        return None
    nudged, told, asked = data.get("nudged_at"), data.get("told_at"), data.get("asked_at")
    if any(v is not None and _time(v) is None for v in (nudged, told, asked)):
        return None
    digest = data.get("nudge_digest")
    if digest is not None and not isinstance(digest, str):
        return None
    return State(start, _time(nudged), _time(told), _time(asked), digest)


def write_state(sid: str, state: State, env: Mapping[str, str] | None = None) -> None:
    """STATE to SID's record, atomically (a temp file, then rename). The
    session dir must exist. Raises OSError."""
    path = state_path(sid, env)
    if not path.parent.is_dir():
        raise FileNotFoundError(str(path.parent))
    fd, tmp = tempfile.mkstemp(prefix=f".{STATE}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(state.to_dict()) + "\n")
        os.replace(tmp, path)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def clear_state(sid: str, env: Mapping[str, str] | None = None) -> None:
    """A parked seat's record is spent: the next idle spell starts fresh."""
    with contextlib.suppress(OSError):
        state_path(sid, env).unlink()


def turns_since(facts: park.Facts | None, at: float) -> int:
    """How many turns started after AT. None facts: unknown, read as many."""
    if facts is None:
        return math.inf  # type: ignore[return-value]
    return sum(1 for t in facts.turns if t.at > at)


# --- the verdict ------------------------------------------------------------------

@dataclass(frozen=True)
class Judged:
    """One idle-class verdict: WORD (CLOSE, KEEP or NUDGE) and WHY, with
    what the act needs: TELL (a KEEP to mail, once), STATE (the record as
    it should stand), PARKED (park's reads)."""

    word: str
    why: str
    tell: bool = False
    state: State | None = None
    parked: Parked | None = None
    unclean: str | None = None


def _hhmm(at: float) -> str:
    return park.clock(at)[:5]


def tree_and_work(p: Parked) -> tuple[bool, str]:
    """(both PASS, the line that says why not): park's `tree` and `work`."""
    tree, work = p.check("tree"), p.check("work")
    bad = [c for c in (tree, work) if c is None or c.word != park.PASS]
    if not bad:
        return True, "tree and work clean"
    return False, "; ".join(f"{c.name} {c.word}: {c.why}" if c else "a check is missing"
                            for c in bad)


def settled_at(p: Parked, facts_turns: Callable[[float], int]) -> float | None:
    """When P's seat settled: its park record's `parked_at`, when no turn has
    started since (idle seats v6, "The settled signal"); else None. Counted
    from parked_at, not work_ended_at: the park runs inside a turn that began
    before it, so a clean settle has no turn after its own park."""
    rec = p.record
    if rec is None or rec.parked_at is None:
        return None
    return rec.parked_at if facts_turns(rec.parked_at) == 0 else None


def park_stands(p: Parked, facts_turns: Callable[[float], int]) -> bool:
    """True when P's park reads parked at all and no turn of its own followed."""
    return p.stands and settled_at(p, facts_turns) is not None


def unclean_digest(line: str) -> str:
    """The sha256 hex of LINE: which failing line a nudge named."""
    import hashlib
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


def parked_clean(rec: park.Record | None) -> bool:
    """True when REC is a record that `park.parked_clean` reads clean: its
    `tree` and `work` both PASS, a missing one not. Read by
    `_park_close_verdict` and by the starter."""
    return rec is not None and park.parked_clean(rec.checks)


def _park_close_verdict(p: Parked, idle_start: float, now: float,
                        state: State | None) -> Judged:
    """decide's rule for a standing park under the `park_close` key."""
    from sessiontools import reap
    rec = p.record
    assert rec is not None and rec.parked_at is not None
    at = rec.parked_at
    ok, line = tree_and_work(p)
    if not parked_clean(rec):
        # Unclean at the park is KEEP whatever it reads now: that seat still
        # hears, and its next park, clean, is the one the tick closes. A lean
        # worker's end is no mail, so a close here could lose its commit.
        told = "its store told" if rec.note_digest is not None else "its store not told"
        return Judged(reap.KEEP, f"parked {park.clock(at)} unclean, {told}; "
                                 f"{line + ' now' if ok else line}", parked=p)
    if ok:
        return Judged(reap.CLOSE, f"parked {park.clock(at)}; tree and work clean; "
                                  "park_close", parked=p)
    until = rec.hearing_until
    if until is not None and until > now:
        return Judged(reap.KEEP, f"parked {park.clock(at)}; unclean since, asleep until "
                                 f"{park.clock(until)}; {line}", parked=p)
    digest = unclean_digest(line)
    if state is not None and state.nudge_digest == digest:
        when = _hhmm(state.nudged_at) if state.nudged_at is not None else "earlier"
        return Judged(reap.KEEP, f"parked {park.clock(at)}; unclean since, nudged {when}; "
                                 f"{line}", state=state, parked=p)
    return Judged(NUDGE, f"parked {park.clock(at)}; unclean since: {line}",
                  state=State(idle_start, now, None, None, digest), parked=p, unclean=line)


def decide(t: Times, p: Parked, idle_start: float, now: float,
           state: State | None, facts_turns: Callable[[float], int],
           context: int | None = None, week: float | None = None,
           park_close: bool = False) -> Judged:
    """The class's rule for one seat that reads FREE, from its times T, its
    park P, the idle start its sidecar gives, NOW, its record, its CONTEXT
    (tokens; None unknown) and WEEK (the 7-day limit's percent; None unread).
    Pure but for FACTS_TURNS (turns since a time)."""
    from sessiontools import reap
    if t.close_min is not None and park_close and park_stands(p, facts_turns):
        return _park_close_verdict(p, idle_start, now, state)
    if p.parked and t.close_min is None:
        return Judged(reap.KEEP, f"{p.why}; ask only: never closed", parked=p)
    if p.parked:
        rec = p.record
        ended = rec.work_ended_at if rec and rec.work_ended_at is not None else (
            rec.parked_at if rec else now)
        due = ended + t.close_min * 60
        if now >= due:
            return Judged(reap.CLOSE, f"{p.why}; work ended {_hhmm(ended)}, "
                                      f"close_min {t.close_min} reached", parked=p)
        return Judged(reap.KEEP, f"{p.why}; closes at {_hhmm(due)}", parked=p)

    # Settled (idle seats v6): a park with no turn
    # since is KEEP, no nudge, whatever `tree` says. Over SETTLED_MAX it still
    # gets the backstop nudge at its nudge_min: its next wake would be cold at
    # full size. An unknown context reads as under: the side that nudges less.
    at = settled_at(p, facts_turns)
    if at is not None and not (context is not None and context > SETTLED_MAX):
        return Judged(reap.KEEP, f"{p.why}; settled, parked {_hhmm(at)}", state=state, parked=p)

    # Not parked. A record from an earlier spell (the seat has had a turn of
    # its own since the last mail's: the nudge's, else the ask's) is spent:
    # this spell starts at its own start. The ask's own turn does not count.
    mailed = None if state is None else (
        state.nudged_at if state.nudged_at is not None else state.asked_at)
    if mailed is not None and facts_turns(mailed) > 1:
        state = None
    if state is not None and state.nudged_at is None and state.asked_at is None \
            and idle_start > state.idle_start:
        state = None
    since = state.idle_start if state is not None else idle_start
    idle = now - since
    why = p.why
    # The ask (v6): once a stretch, before the nudge; none above ASK_LIMIT.
    # A settled seat (here only when over SETTLED_MAX) gets the backstop nudge, never the ask (v6).
    if t.ask_min is not None and at is None and (state is None or (state.asked_at is None
                                                    and state.nudged_at is None)):
        if idle < t.ask_min * 60:
            return Judged(reap.KEEP, f"{p.why}; ask at {_hhmm(since + t.ask_min * 60)}",
                          state=state, parked=p)
        if week is not None and week > ASK_LIMIT:
            why = f"{p.why}; no ask: 7-day at {week:g}%"
        else:
            return Judged(ASK, f"{p.why}; idle {int(idle // 60)} min, ask_min {t.ask_min}",
                          state=State(since, None, None, now), parked=p)
    if t.nudge_min is not None and t.close_min is not None and (
            state is None or state.nudged_at is None):
        if idle < t.nudge_min * 60:
            return Judged(reap.KEEP, f"{why}; nudge at {_hhmm(since + t.nudge_min * 60)}",
                          state=state, parked=p)
        # Never closed un-nudged: a tick that began late nudges first, and
        # the close waits for the nudge's own turn to end (the pane reads BUSY).
        return Judged(NUDGE, f"{why}; idle {int(idle // 60)} min, nudge_min "
                             f"{t.nudge_min}", state=State(since, now), parked=p)
    if t.close_min is None:
        return Judged(reap.KEEP, f"{why}; ask only: never nudged or closed",
                      state=state, parked=p)
    due = since + t.close_min * 60
    if now < due:
        return Judged(reap.KEEP, f"{p.why}; closes at {_hhmm(due)}", state=state, parked=p)
    told = state is not None and state.told_at is not None
    if t.unparked == role_settings.CLOSE:
        ok, line = tree_and_work(p)
        if ok:
            return Judged(reap.CLOSE, f"{p.why}; never parked, close_min {t.close_min} "
                                      f"reached; {line}", state=state, parked=p)
        return Judged(reap.KEEP, f"{p.why}; never parked; {line}", tell=not told,
                      state=state or State(since), parked=p)
    return Judged(reap.KEEP, f"{p.why}; never parked; unparked is keep", tell=not told,
                  state=state or State(since), parked=p)


def now_verdict(p: Parked) -> Judged:
    """`--now SHORT`: CLOSE when park's `tree` and `work` checks pass, else
    KEEP with the tree check's line."""
    from sessiontools import reap
    ok, line = tree_and_work(p)
    return Judged(reap.CLOSE if ok else reap.KEEP, f"--now: {line}", parked=p)


@dataclass
class Class:
    """What `reap` hands the idle class: NOW (the `--now` flag), READS
    (park's reads), TIMES (a seam: `times`), STATE_OF (a seam: `read_state`),
    TURNS (turns since a time, from the seat's transcript)."""

    now: bool = False
    reads: Reads = field(default_factory=Reads)
    times: Callable[[str], Times | None] | None = None
    state_of: Callable[[str], State | None] | None = None
    judged: dict[str, Judged] = field(default_factory=dict)
    key: Callable[[str], bool] | None = None
    members: dict[str, Times] = field(default_factory=dict)
    _week: Any = field(default=None, repr=False)
    _week_read: bool = field(default=False, repr=False)

    def week(self) -> float | None:
        """The 7-day limit's percent, read once per Class (`Reads.week`, else
        `week_percent`); None when it cannot be read."""
        if not self._week_read:
            self._week_read = True
            try:
                self._week = (self.reads.week or (lambda: week_percent(self.reads.env)))()
            except Exception:  # noqa: BLE001 - unread: the ask goes, and says so
                self._week = None
        return self._week

    def context_of(self, s: Any) -> int | None:
        """The seat's context in tokens, from its transcript's last usage
        (`window.of`, what `session list` shows); None when unread."""
        try:
            if self.reads.context is not None:
                return self.reads.context(s)
            from sessiontools import window
            return window.of(s.id, s.cwd, dict(self.reads.env)).used
        except Exception:  # noqa: BLE001 - unknown reads as under: no nudge
            return None

    def seat_of(self, row: Any) -> str | None:
        """ROW's seat word: `Reads.seat`, else the live claim `session list`
        reads its SEAT column from (`listing.seats`). None: no seat."""
        if self.reads.seat is not None:
            return self.reads.seat(row)
        from sessiontools import listing
        return listing.seats([row], dict(self.reads.env)).get(row.session.id)

    def asks_of(self, row: Any) -> tuple[list[str] | None, str | None]:
        """(the seat's asks to do by rank, None) or (None, why they were not
        read): `Reads.asks`, else `asks_to_do`, on the SEAT's word, never the
        session id: `atom asks --on SID` lists nothing for a live seat.
        Read only at an ask's act, never in a listing: by seat it took 31 to
        61 s (measured), so a tick that asks two seats is late; launchd
        never overlaps runs, so it is not doubled."""
        try:
            seat = self.seat_of(row)
        except Exception as e:  # noqa: BLE001 - the ask still goes, and says so
            return None, f"no seat read: {type(e).__name__}"
        if not seat:
            return None, "no seat holds this session"
        try:
            return (self.reads.asks or (lambda who: asks_to_do(who, self.reads.env)))(seat), None
        except Exception as e:  # noqa: BLE001 - the ask still goes, and says so
            return None, type(e).__name__

    def park_close_of(self, sid: str) -> bool:
        """The `idle.park_close` key: the seam, else the seat's own layers;
        a read that raises is False."""
        try:
            return bool((self.key or (lambda s: park_close(s, self.reads.env)))(sid))
        except Exception:  # noqa: BLE001 - an unreadable key is off
            return False

    def times_for(self, sid: str) -> Times | None:
        return (self.times or (lambda s: times(s, self.reads.env)))(sid)

    def member(self, row: Any) -> tuple[bool, str | None]:
        """(in the class, a reason to KEEP it when its settings cannot be read)."""
        sid = row.session.id
        try:
            t = self.times_for(sid)
        except Exception as e:  # noqa: BLE001 - an unreadable layer keeps the seat
            return True, f"idle settings unreadable ({type(e).__name__})"
        if t is None:
            return False, None
        self.members[sid] = t
        return True, None

    def judge(self, row: Any, table: dict, now: float, listeners: object,
              shared: tuple[str, ...] = ()) -> Any:
        """reap's judge for the idle class: its gates 1 to 3 (a pane, not
        shared, the pane signal FREE), then this class's rule."""
        from sessiontools import reap
        s = row.session
        idle = int(s.idle_seconds(now))

        def verdict(word: str, why: str, reading: Any = None) -> Any:
            return reap.Verdict(row, idle, word, why, reading)

        if not row.tmux_pane or not row.tmux_socket:
            return verdict(reap.KEEP, "no pane (nothing to close by id)")
        if shared:
            return verdict(reap.KEEP, f"pane shared with {', '.join(shared)}")
        reading = pane_reading(s, table, listeners)
        if reading.word != PANE_FREE:
            return verdict(reap.KEEP, f"seat {reading.word} ({reading.why})", reading)
        _inside, problem = self.member(row)
        if problem:
            return verdict(reap.KEEP, problem, reading)
        t = self.members.get(s.id)
        if t is None:
            return verdict(reap.KEEP, "not in the idle class (no idle.close_min or "
                                      "idle.ask_min of its own)", reading)
        try:
            p = parked(s, table, listeners, self.reads)
        except Exception as e:  # noqa: BLE001 - a read that fails keeps the seat
            return verdict(reap.KEEP, f"park unreadable ({type(e).__name__})", reading)
        if self.now:
            j = now_verdict(p)
        else:
            try:
                state = (self.state_of or (lambda sid: read_state(sid, self.reads.env)))(s.id)
            except Exception:  # noqa: BLE001 - no record is the side that nudges again
                state = None
            turns = (lambda at: turns_since(p.facts, at))
            # The context is a transcript fold: read it only for a settled seat,
            # the one case decide() asks it of.
            ctx = self.context_of(s) if settled_at(p, turns) is not None else None
            j = decide(t, p, now - s.idle_seconds(now), now, state, turns, ctx,
                       self.week() if t.ask_min is not None else None,
                       park_close=self.park_close_of(s.id))
        self.judged[s.id] = j
        return verdict(j.word, j.why, reading)


# --- the mail ---------------------------------------------------------------------

Send = Callable[..., tuple[bool, str]]


def send(to: str, subject: str, body: str, sender: str | None = None,
         env: Mapping[str, str] | None = None) -> tuple[bool, str]:
    """`message send TO -s SUBJECT -f BODYFILE`: (sent, why not).

    A seat that runs this sends as itself. A job's environment (launchd's,
    the mail post-new runner's) names no seat, and `message send` refuses
    the mail, exit 2. Then it is sent once more as SENDER, named in
    SENDER_VAR: the caller's name for whom the mail is about (reap gives
    the session's name, the starter the store's seat). An environment
    whose SENDER_VAR names a seat never sends as another. ENV is where
    `message` is found and what it runs in; None is this process's. The
    why is the LAST line of message's stderr: its first is the usage line."""
    base = os.environ if env is None else env
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as fh:
        fh.write(body)
        path = fh.name

    def run(environ: Mapping[str, str]) -> subprocess.CompletedProcess:
        return subprocess.run(["message", "send", to, "-s", subject, "-f", path],
                              capture_output=True, text=True, timeout=SEND_SECONDS,
                              stdin=subprocess.DEVNULL, check=False, env=dict(environ))
    try:
        done = run(base)
        if done.returncode == REFUSED and sender and not (base.get(SENDER_VAR) or "").strip():
            done = run({**base, SENDER_VAR: sender})
    except (OSError, subprocess.SubprocessError) as e:
        return False, f"message send failed ({type(e).__name__})"
    finally:
        with contextlib.suppress(OSError):
            os.unlink(path)
    if done.returncode != 0:
        last = (done.stderr or "").strip().splitlines()[-1:]
        return False, f"message send exit {done.returncode}{': ' + last[0] if last else ''}"
    return True, ""


def nudge_body(name: str | None, t: Times) -> str:
    return (f"{name or 'This seat'} has been idle {t.nudge_min} minutes and has not parked.\n\n"
            "Write your letter, mark what you have read, then run `session park "
            "--no-promises --letter LETTER-ID` as a call of its own (or `--promise TEXT` "
            f"for each promise you hold). Not parked {t.close_min} minutes after the idle "
            "start, the seat is closed when its tree and work are clean, and kept and "
            "reported otherwise.\n")


def unclean_body(name: str | None, line: str) -> str:
    return (f"{name or 'This seat'} parked clean and is not clean now:\n\n{line}\n\n"
            "Change no file for this mail: do not save, move or remove anything. "
            "Park again as it is, as a call of its own: `session park --no-promises "
            "--letter LETTER-ID` (or `--promise TEXT` for each promise you hold). "
            "That park tells your store what is not clean, and whoever looks after "
            "the store decides about it.\n")


def ask_body(name: str | None, t: Times, week: float | None,
             asks: list[str] | None = None, asks_unread: str | None = None) -> str:
    """The ask's mail, idle seats v6's words. WEEK None: the 7-day limit
    could not be read, and the mail says so. ASKS (packet 3): the seat's
    asks to do by rank, the top ASK_ROWS named; ASKS_UNREAD why they could
    not be read; both None or empty, no list. A seat with no ask to take is
    not asked at all (the act's rule), so the mail never
    says there is none. NAME is the seat's (unused by the words today; kept
    beside nudge_body's)."""
    body = (f"Idle {t.ask_min} min. Run `atom asks --next`. Take the top ask that is "
            "yours to do now, alone, with no ruling from the user: claim it and work it. "
            "If there is none: over 150K, settle; otherwise `session park`.\n")
    if asks_unread is not None:
        body += f"\nYour asks could not be read ({asks_unread}).\n"
    elif asks:
        body += (f"\n{len(asks)} open asks are yours to do, not waiting on the user. "
                 f"The top {min(len(asks), ASK_ROWS)} by rank:\n"
                 + "".join(f"{row}\n" for row in asks[:ASK_ROWS]))
    if week is None:
        body += "\nThe 7-day limit could not be read.\n"
    return body


def users_row(env: Mapping[str, str]) -> str:
    """How a row of `atom asks --next` ends when the next step is the user's:
    their name, as their address has it. "" when the settings name no user."""
    name = (operator.read_operator(env).address or "").partition("@")[0]
    return f"· {name}" if name else ""


def asks_to_do(who: str, env: Mapping[str, str] | None = None,
               run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> list[str]:
    """WHO's open root asks that are its own to do now, by rank: the rows of
    `atom asks --on WHO --next` (WHO a seat's word: a session id lists none),
    less those whose next action is the user's (users_row). A failed read
    raises."""
    env = dict(env if env is not None else os.environ)
    atom = shutil.which("atom", path=env.get("PATH")) or str(Path.home() / ".local/bin/atom")
    r = run([atom, "asks", "--on", who, "--next"], capture_output=True, text=True,
            timeout=120, env=env)
    if r.returncode != 0:
        raise RuntimeError(f"atom asks exited {r.returncode}")
    rows = [line.rstrip() for line in r.stdout.splitlines() if line.startswith("- ")]
    end = users_row(env)
    return [row for row in rows if not end or not row.endswith(end)]


def week_percent(env: Mapping[str, str] | None = None) -> float | None:
    """The highest live (not expired) 7-day percent the account status reads:
    the exporter, else the limits file (`account.status.gather`'s order).
    Any failure, or no live 7d window: None."""
    try:
        import time

        from sessiontools.account import limits
        from sessiontools.account import status as st
        now = time.time()
        usage = st.usage_of(st.load_config().usage_url, now=now)
        if usage.unavailable is not None:
            usage = limits.fallback(usage, now, os.environ if env is None else env)
        if usage.unavailable is not None:
            return None
        live = [w.percent for w in usage.windows
                if w.window == WEEK_WINDOW and not w.expired and w.percent is not None]
        return max(live) if live else None
    except Exception:  # noqa: BLE001 - any failure reads as unread
        return None


def keep_body(name: str | None, short: str, why: str) -> str:
    return (f"Seat {name or short} ({short}) did not park and is kept by `session reap "
            f"--class idle`:\n\n{why}\n\nIt burns on until someone settles or closes it: "
            f"`session reap --class idle --now --yes {short}` closes it once its tree and "
            "work are clean. This mail is sent once a spell.\n")
