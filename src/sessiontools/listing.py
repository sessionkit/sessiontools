"""`session list`: the live sessions as rows, a table or JSON.

The rows are the library's `live()` sessions, each with its git repo and the
tmux pane it runs in. The JSON keys and the table columns are the ones the
callers were written against (`session-list` in the session repo,
retired 2030-06-09): some read `agent` and `status`,
voicemode reads `session_id`, `pid` and `tmux_pane`, seat-hearing reads the
table's first two columns after its two header lines.

CONTEXT is how full each seat's window is (`sessiontools.window`): the
table's last column, and five `context_*` JSON keys - the ones sessionview's
sidebar reads. It costs a transcript read per seat, so it is filled only by
`with_context()`, which `session list` calls unless `--no-context`; `get`,
`send` and `--pane` never pay for it.

The same read gives two more JSON keys, `last_request_at` and `cache_age_s`
(`sessiontools.window`'s cache clock), null when not known. No table
column: JSON only. `cache_age_s` is measured against the render's NOW, so a
row served from the snapshot never carries a stale age. Nothing here acts
on either key.

SEAT is the seat a session holds, or `-`: the column after NAME and a `seat`
JSON key (a word, else null) on every row. Every live claim under
`holders/` names one: the default seat's (`claude`), and a named agent's
that its hand launch took at the front door (`scout`). A spawner's `-n`
launch takes no claim, so it shows `-`. NAME is the sidecar's own name
(Claude Code derives one, e.g. `work-9d`), and `agent` is the agent TYPE, the
same for the holder and a second session of that agent; only the holder
claim (`start.holders`) says which session holds the seat, so the listing
reads it at render time (`seats`). NAME and the Row are unchanged: `match`,
`get`, `reap` and `park` read them, and the list snapshot carries no seat,
so a served snapshot never shows a stale one.

STATE is the seat's state in our words: `busy`, `idle with
children` (the harness says busy, but the turn is over and a background
agent runs) or `idle`. A column after STATUS and a `state` JSON key; STATUS
and `status` keep the harness's own word, as callers read it.

HAND is what the seat has said of its own work, in our words: `up` (it
raised its hand), `finished`, `settled` (parked clean) or `parked` (parked,
not clean), else `-`; never `waiting`. The column after STATUS, before
STATE, and the `hand` and `hand_why` JSON keys after `state` (null when
none). `up` and `finished` come from `<session dir>/hand.json`
(`{"v":1,"word":...,"why":TEXT|null,"at":EPOCH}`), `settled` and `parked`
from the seat's `park.json`; `up` stands whatever else is true, and of the
others the newer stands only while no turn has started since its time. Read
at render time (`hands`), as SEAT is: the snapshot carries no hand.

EMAIL is the address the session was launched with, `-` when none or when
its local part is the session's own id (SHORT says it): the column after
SEAT, as wide as its longest cell (5 to 40, a longer one cut with `…`), and the `address` and `parent` JSON keys (null when
none), both read from the session's launch record, `settings/session.json`
in its session dir.

NOT PORTED YET, and said so rather than faked: the per-session /recap
sub-line. Its JSON key is present and null (null is "not known", never
zero). `--no-recap` is accepted, so no caller breaks.
"""

from __future__ import annotations

import json
import math
import os
import stat
import time
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path

from sessiontools import procs as _procs
from sessiontools import tmux as _tmux
from sessiontools import window as _window
from sessiontools.claude_code import Session, live
from sessiontools.window import Fullness

NOT_PORTED_KEYS = ("recap",)
#: The EMAIL column's widest: a longer address is cut and ends in `…`.
EMAIL_MAX = 40
#: The seat's own word on its work, in its session dir.
HAND_FILE = "hand.json"
HAND_WORDS = ("up", "finished", "settled", "parked")
NO_HAND: tuple[str | None, str | None] = (None, None)


@cache
def repo_name(cwd: str) -> str:
    """The git repo the cwd is in, else the cwd's basename. A REPO, not a
    project: every taskmaster seat runs in the store checkout.

    Found in-process, with no git fork: one `git rev-parse --show-toplevel`
    per seat cwd was the largest fork source left in `session list`.
    The walk keeps rev-parse's answers: the toplevel is the first directory,
    from the cwd's real path up, holding a `.git` entry git would accept - a
    directory with a HEAD (a plain repo), or a `gitdir:` FILE whose target
    exists (a linked worktree, a submodule). A `.git` directory with no HEAD
    is passed over, as git does; a broken `.git` file stops the walk, as git
    fails there. A cwd that is gone or cannot be entered is no repo: git
    cannot `-C` into it."""
    top = _toplevel(cwd)
    return top.name if top is not None else (Path(cwd).name or cwd)


def _toplevel(cwd: str) -> Path | None:
    """The work tree root rev-parse would print for CWD, or None."""
    if not cwd or not os.path.isdir(cwd) or not os.access(cwd, os.X_OK):
        return None
    here = Path(os.path.realpath(cwd))
    for d in (here, *here.parents):
        dotgit = d / ".git"
        try:
            if dotgit.is_dir():
                if (dotgit / "HEAD").is_file():
                    return d
                continue
            if dotgit.is_file():
                return d if _gitfile_points_somewhere(dotgit) else None
        except OSError:
            continue
    return None


def _gitfile_points_somewhere(dotgit: Path) -> bool:
    """A `.git` FILE reads `gitdir: <path>`, relative to its own folder or
    absolute; git refuses one whose target is not a directory, or that it
    cannot stat. The stat is explicit: from 3.14 `Path.is_dir()` returns
    False there, and up to 3.13 it raised and the walk climbed on past the
    `.git` file, where git stops."""
    try:
        text = dotgit.read_text(errors="replace")
    except OSError:
        return False
    first = text.splitlines()[0] if text else ""
    if not first.startswith("gitdir:"):
        return False
    target = first[len("gitdir:"):].strip()
    if not target:
        return False
    try:
        return stat.S_ISDIR((dotgit.parent / target).stat().st_mode)
    except (OSError, ValueError):
        return False


def fmt_duration(seconds: float) -> str:
    """'45s', '58m', '10h46m', '1d10h'."""
    s = max(0, int(seconds))
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m"
    if s < 86400:
        return f"{s // 3600}h{(s % 3600) // 60:02d}m"
    return f"{s // 86400}d{(s % 86400) // 3600}h"


@dataclass(frozen=True)
class Row:
    session: Session
    repo: str
    tmux_socket: str | None
    tmux_pane: str | None
    started: float | None       # the process's start, epoch seconds
    fullness: Fullness | None = None  # None until with_context(): not asked
    address: str = ""           # the launch record's; "" when none
    parent: str = ""

    @property
    def short(self) -> str:
        return self.session.id[:8]

    @property
    def name(self) -> str:
        return self.session.name or self.session.agent or self.short

    def runtime_s(self, now: float) -> int:
        return int(now - self.started) if self.started is not None else 0

    def idle_s(self, now: float) -> int:
        """Since the state began - a busy seat's IDLE is how long it has been
        busy, as the table always showed it; an `idle with children` seat's
        is since its turn ended. (`session get idle` is the other number: 0
        while busy.)"""
        return max(0, int(now - self.session.since))

    def to_dict(self, now: float, seat: str | None = None,
                hand: tuple[str | None, str | None] = NO_HAND) -> dict:
        s = self.session
        row = {
            "session_id": s.id,
            "short": self.short,
            "pid": s.pid,
            "name": self.name,
            "seat": seat,
            "address": self.address or None,
            "parent": self.parent or None,
            "agent": s.agent,
            "status": s.raw_status,
            "state": s.state,
            "hand": hand[0],
            "hand_why": hand[1],
            "repo": self.repo,
            "project": self.repo,          # deprecated alias of repo; callers still read it
            "cwd": s.cwd,
            "version": s.version,
            "tmux_pane": self.tmux_pane,
            "tmux_socket": self.tmux_socket,
            "runtime_s": self.runtime_s(now),
            "idle_s": self.idle_s(now),
        }
        row.update(dict.fromkeys(NOT_PORTED_KEYS))
        row.update((self.fullness or _window.UNKNOWN).fields(now))
        return row


def _launch_record(sid: str, env) -> tuple[str, str]:
    """(address, parent) from SID's `settings/session.json`; "" for a key
    that is missing or not a string, both "" when the file cannot be read.
    It never costs the listing."""
    # Lazy, as in snapshot: only a listing with sessions needs settings.
    from sessiontools import settings
    try:
        path = settings.session_dir(sid, env) / "settings" / "session.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        found = [record.get(key) for key in ("address", "parent")]
    except Exception:  # noqa: BLE001 - a bad record never costs the listing
        return "", ""
    address, parent = (v if isinstance(v, str) else "" for v in found)
    return address, parent


def rows(env: dict[str, str] | None = None) -> list[Row]:
    """Every live session as a Row, newest status first."""
    table = _procs.table()
    index = _tmux.pane_index()
    found = []
    for s in live(env, procs=table):
        where = _tmux.locate(s.pid, table, index)
        proc = table.get(s.pid) if s.pid is not None else None
        address, parent = _launch_record(s.id, env)
        found.append(Row(session=s, repo=repo_name(s.cwd or ""),
                         address=address, parent=parent,
                         tmux_socket=where[0] if where else None,
                         tmux_pane=where[1] if where else None,
                         started=proc.started if proc else None))
    return found


def with_context(found: list[Row], env: dict[str, str] | None = None) -> list[Row]:
    """The rows with CONTEXT filled - one transcript read per seat. A seat
    that cannot be read is unknown; it never costs the listing."""
    return [replace(r, fullness=_window.of(r.session.id, r.session.cwd, env)) for r in found]


def seats(found: list[Row], env: dict[str, str] | None = None) -> dict[str, str]:
    """session id -> the seat word, for each listed session that holds a
    seat: a live claim under `holders.holders_dir`, the seat being the
    claim file's name. Reads only, and never fails the listing: a claim that
    is missing, does not parse or cannot be read names nobody.

    A claim names its session by `sessionId`, else (no id recorded yet) by
    `pid`, else by `pane`: the rule `default_seat._sidecar_id` uses. It is
    live when its pid and `procStart` are the listed session's own. A claim
    whose pid is not the session's (a pane's shell, with the session its
    child) is live when that pid runs, started when the claim says, and is
    an ancestor of the session: that one case reads the process table."""
    if not found:
        return {}
    # Lazy: holders imports fmt_duration from this module.
    from sessiontools.start import holders
    try:
        paths = sorted(holders.holders_dir(env).glob("*.json"))
    except OSError:
        return {}
    named: dict[str, str] = {}
    table: dict | None = None
    for path in paths:
        seat = path.stem
        try:
            claim = holders.read_claim(seat, env)
        except (OSError, ValueError):            # ClaimUnreadable, or a name no claim may have
            continue
        if claim is None:
            continue
        row = _claimed_row(claim, found, holders.pane_of)
        if row is None or row.session.id in named:
            continue
        if row.session.pid == claim["pid"]:
            live = _same_start(claim, row)
        else:
            if table is None:
                try:
                    table = _procs.table()
                except Exception:   # noqa: BLE001 - an unreadable table names nobody
                    table = {}
            live = (holders.claim_is_live(claim, table)
                    and claim["pid"] in _procs.ancestors(row.session.pid, table))
        if live:
            named[row.session.id] = seat
    return named


def read_hand(sid: str, env=None) -> tuple[str, str | None, float] | None:
    """(word, why, at) from SID's `hand.json`, else None: only `v` 1, a
    word `up` or `finished`, a why that is a string or null and an `at` that
    is a finite number (a bool is not). Never raises."""
    from sessiontools import settings
    try:
        data = json.loads((settings.session_dir(sid, env) / HAND_FILE).read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("v") != 1 or isinstance(data.get("v"), bool):
            return None
        word, why, at = data.get("word"), data.get("why"), data.get("at")
        if word not in ("up", "finished") or not (why is None or isinstance(why, str)):
            return None
        if isinstance(at, bool) or not isinstance(at, (int, float)) or not math.isfinite(at):
            return None
        return word, why, float(at)
    except Exception:  # noqa: BLE001 - a bad hand file is no hand
        return None


def hand_of(row: Row, env=None) -> tuple[str | None, str | None]:
    """ROW's (hand word, why). `up` stands whatever else is true; else the
    newer of `finished` (hand.json) and the park (`settled` when clean, else
    `parked`) stands while no turn has started since its time. The
    transcript's tail is read, only when there is a candidate. Never raises."""
    try:
        from sessiontools import park
        sid = row.session.id
        hand = read_hand(sid, env)
        if hand is not None and hand[0] == "up":
            return "up", hand[1]
        candidates = []
        if hand is not None:
            candidates.append((hand[2], "finished", hand[1]))
        record, _ = park.read(park.record_path(sid, env), sid)
        if record is not None:
            candidates.append((record.parked_at, "settled" if record.clean else "parked", None))
        if not candidates:
            return NO_HAND
        at, word, why = max(candidates, key=lambda c: c[0])
        if park.read_turn_after(sid, row.session.cwd, at, env) is not False:
            return NO_HAND  # a turn since, or no transcript: read as worked
        return word, why
    except Exception:  # noqa: BLE001 - a hand never costs the listing
        return NO_HAND


def hands(found: list[Row], env=None) -> dict[str, tuple[str | None, str | None]]:
    """session id -> (hand word, why) for each row."""
    return {r.session.id: hand_of(r, env) for r in found}


def _claimed_row(claim: dict, found: list[Row], pane_of) -> Row | None:
    """The listed row CLAIM names: by session id when it records one (and
    only by it), else by pid, else by pane."""
    sid = claim.get("sessionId")
    if isinstance(sid, str) and sid:
        return next((r for r in found if r.session.id == sid), None)
    by_pid = next((r for r in found if r.session.pid == claim["pid"]), None)
    if by_pid is not None:
        return by_pid
    pane = claim.get("pane")
    if not isinstance(pane, str) or not pane:
        return None
    return next((r for r in found
                 if pane in (pane_of(r.session.tmux), r.tmux_pane)), None)


def _same_start(claim: dict, row: Row) -> bool:
    """CLAIM's `procStart` is the row's own process start: the table's,
    else the sidecar's, within `procs.SAME_PROCESS_SECONDS`."""
    start = claim.get("procStart")
    claimed = _procs.parse_start(start if isinstance(start, str) else None)
    own = row.started if row.started is not None else _procs.parse_start(row.session.proc_start)
    return (claimed is not None and own is not None
            and abs(claimed - own) <= _procs.SAME_PROCESS_SECONDS)


def match(found: list[Row], query: str) -> Row | None:
    """The `session send` rule, first match wins: QUERY inside the name or
    the repo, or a prefix of the session id. Case-insensitive."""
    q = query.lower()
    for r in found:
        if q in r.name.lower() or q in r.repo.lower() or r.session.id.lower().startswith(q):
            return r
    return None


def match_id_first(found: list[Row], query: str) -> Row | None:
    """A session id prefix first, then `match`: `session context 50` is
    session 50c009c5 before it is the seat named alice-50."""
    q = query.lower()
    return next((r for r in found if r.session.id.lower().startswith(q)), None) or match(found, query)


def _email_cell(row: Row) -> str:
    """The address, cut to EMAIL_MAX; `-` for none, and for SID@host."""
    address = row.address
    if not address or address.partition("@")[0].startswith(row.short):
        return "-"
    return address if len(address) <= EMAIL_MAX else address[:EMAIL_MAX - 1] + "…"


def render_table(found: list[Row], now: float | None = None,
                 seat_of: dict[str, str] | None = None,
                 hand_of_row: dict[str, tuple[str | None, str | None]] | None = None) -> str:
    """The table; SEAT_OF is `seats(found)` and HAND_OF_ROW `hands(found)`
    unless given."""
    if not found:
        return "No running sessions found."
    now = time.time() if now is None else now
    seat_of = seats(found) if seat_of is None else seat_of
    hand_of_row = hands(found) if hand_of_row is None else hand_of_row
    emails = [_email_cell(r) for r in found]
    width = max(len("EMAIL"), *map(len, emails))
    header = (f"{'SHORT':10} {'NAME':28} {'SEAT':10} {'EMAIL':{width}} "
              f"{'STATUS':8} {'HAND':8} {'STATE':18} {'REPO':16} "
              f"{'PANE':6} {'RUNTIME':>8} {'IDLE':>8} {'CONTEXT':>7}")
    lines = [header, "-" * len(header)]
    for r, email in zip(found, emails):
        seat = seat_of.get(r.session.id) or "-"
        hand = hand_of_row.get(r.session.id, NO_HAND)[0] or "-"
        lines.append(f"{r.short:10} {r.name[:28]:28} {seat[:10]:10} "
                     f"{email:{width}} "
                     f"{(r.session.raw_status or '-'):8} {hand[:8]:8} "
                     f"{r.session.state:18} {r.repo[:16]:16} {(r.tmux_pane or '-'):6} "
                     f"{fmt_duration(r.runtime_s(now)):>8} {fmt_duration(r.idle_s(now)):>8} "
                     f"{_window.cell(r.fullness or _window.UNKNOWN):>7}")
    return "\n".join(lines)


def render_json(found: list[Row], now: float | None = None,
                seat_of: dict[str, str] | None = None,
                hand_of_row: dict[str, tuple[str | None, str | None]] | None = None) -> str:
    """The rows as JSON; SEAT_OF is `seats(found)` and HAND_OF_ROW
    `hands(found)` unless given."""
    now = time.time() if now is None else now
    seat_of = seats(found) if seat_of is None else seat_of
    hand_of_row = hands(found) if hand_of_row is None else hand_of_row
    return json.dumps([r.to_dict(now, seat_of.get(r.session.id),
                                 hand_of_row.get(r.session.id, NO_HAND)) for r in found],
                      indent=2)
