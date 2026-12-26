"""`session maintainer start [--dry-run]`: the starter.

For each store set up here (a record under the state dir's `maintainer/`),
the judge decides: START a seat, NOTHING to do, or SKIP, with why. A store
whose fence (`fence.py`, written by `on`) is missing or is not one is
SKIP: the seat is launched inside it, as `--settings`, or not at all. No store
set up here: nothing else runs, no atom, no tmux, no settings read (the
job that calls this fires hundreds of times an hour). Else one
`atom store maintainer waiting --format json`, each store's asks and moves, then each
store in name order. A clean park of the last seat (`idle.parked_clean`)
after the start spends it, and when every id waiting was in that park's
`shown`, nothing starts for them.

The dry run launches nothing, writes nothing and mails nothing. It
prints, a store: the waiting count, the moves when any wait, the holder,
the start file (spent, spent by a park, young or failed; its age while a
launch holds the claim), the verdict and why, and what
`session start --dry-run` prints for a START.

A plain run acts on each row (`act`): a spent start file is removed (one
spent by a park stays, and the next START writes over it); a
START writes the start file, then runs `session start`, and keeps the
window id from its receipt; a start whose claim's holder was gone inside
start_min is counted in the file; the second failed start mails the seat
that turned the store on, once, and so does a launch that has held its
claim start_min with no live seat (its window is left alone).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from sessiontools import idle, park, procs, role_settings, settings, snapshot, tmux
from sessiontools.maintainer import changed, fence, parts, seat_status, switch, trust
from sessiontools.tmux import session_name

# Nothing of `sessiontools.start` is imported up here: that package loads
# PyYAML, and building this verb's parser (help, completion) must not.

PROG = "session maintainer start"

#: Seconds a child command may take before it counts as no answer.
TIMEOUT_S = 120

#: Seconds `tmux list-sessions` may take: a live server answers at once.
TMUX_TIMEOUT_S = 10

#: Seconds the starter's fetch in the clone may take.
FETCH_TIMEOUT_S = 60

#: The start files' folder under the state dir.
START_DIR = "maintainer-start"

START = "START"
NOTHING = "NOTHING"
SKIP = "SKIP"

#: The words the seat is started with.
WAKE_READ = "Wake read: run atom store maintainer asks."

EPILOG = """\
Exit 0: done; no store set up here is exit 0 too, and nothing else runs.
A store skipped, or a session start that failed (its start file counts
it), is exit 0 as well.
Exit 1: atom store maintainer waiting failed, or acting on a store failed (one
line on stderr each).
Exit 2: a usage error, or run from inside an atom hook."""


class AtomFailed(Exception):
    """`atom store maintainer waiting` failed; the message is one line."""


class StartFileError(Exception):
    """A start file is there and is not the JSON object the starter writes."""


class StartFile(NamedTuple):
    at: int
    attempt: int
    window: str | None
    mailed: bool
    #: The second of the claim whose holder was seen gone inside start_min.
    gone: int | None = None


@dataclass
class Row:
    store: str
    asks: list[str]
    holder: str = "not read"
    start: str = "not read"
    verdict: str = ""
    why: str = ""
    line: list[str] = field(default_factory=list)
    attempt: int = 1
    #: atom's reason when it could not read STORE's asks, else "".
    unread: str = ""
    #: The start file as the judge read it, else None.
    started: StartFile | None = None
    #: The second of the claim whose holder is gone inside start_min, else None.
    gone: int | None = None
    #: Seconds a launch has held its claim, when start_min or more, else None.
    held: int | None = None
    #: The dry run's trust words, set at step 9 when the judge reaches it.
    trust: str = ""
    #: The folder the start line names, set at step 11.
    folder: str = ""
    #: The bare Message-IDs of the moves atom says wait.
    moves: list[str] = field(default_factory=list)
    #: The last seat's clean park, when it counts for this start, else None.
    parked: float | None = None
    #: The record's repository, else "".
    repo: str = ""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=PROG, epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter,
        description=("Judge each store set up here: start its maintainer seat, do "
                     "nothing, or skip it, and say why."))
    p.add_argument("--dry-run", action="store_true",
                   help="print each store's verdict and the start line; launch, write "
                        "and mail nothing")
    return p


# ---------- settings -----------------------------------------------------------

def host(env: Mapping[str, str]) -> dict:
    """The host's `maintainer` block (no agent, no seat), else {}."""
    block = settings.resolve(role_settings.TOOL, None, None, None, env).values.get(
        role_settings.MAINTAINER)
    return block if isinstance(block, dict) else {}


# ---------- the seams ----------------------------------------------------------

def _run(command: str, args: list[str], env: Mapping[str, str],
         name: str, stdin: str | None = None) -> tuple[int, str, str]:
    try:
        done = subprocess.run([command, *args], check=False, capture_output=True, text=True,
                              env=dict(env), timeout=TIMEOUT_S,
                              **({"stdin": subprocess.DEVNULL} if stdin is None else {"input": stdin}))
    except subprocess.TimeoutExpired:
        return 124, "", f"{name} did not answer in {TIMEOUT_S} s"
    except OSError as e:
        return 127, "", f"{name}: {e}"
    return done.returncode, done.stdout, done.stderr


def run_atom(args: list[str], env: Mapping[str, str],
             stdin: str | None = None) -> tuple[int, str, str]:
    """`atom ARGS...`: (exit, stdout, stderr). The atom is the host's
    `maintainer.atom`, else `atom` on ENV's PATH. The one place atom is run."""
    try:
        value = host(env).get(role_settings.ATOM)
    except settings.SettingsError as e:
        first = (str(e).splitlines() or [""])[0]
        return 2, "", f"the host's maintainer.atom cannot be read: {first}"
    value = value if isinstance(value, str) and value else "atom"
    if "/" in value:
        command: str | None = settings._expand_tilde(value, env)
    else:
        command = shutil.which(value, path=env.get("PATH") or "")  # ENV's PATH, never ours
    if command is None:
        return 127, "", "no atom command (maintainer.atom, else atom on PATH)"
    return _run(command, args, env, "atom", stdin)


def run_session(args: list[str], env: Mapping[str, str]) -> tuple[int, str, str]:
    """`session ARGS...` from ENV's PATH: (exit, stdout, stderr). The one
    place session is run."""
    command = shutil.which("session", path=env.get("PATH") or "")
    if command is None:
        return 127, "", "no session command on PATH"
    return _run(command, args, env, "session")


def tmux_up(env: Mapping[str, str]) -> bool:
    """A tmux server answers on the default socket."""
    from sessiontools.start.environment import host_environ
    try:
        return tmux.run(["list-sessions"], env=host_environ(env),
                        timeout=TMUX_TIMEOUT_S).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def window_dead(window: str, env: Mapping[str, str]) -> bool:
    """WINDOW is there and every pane of it is dead. A window that is gone,
    has a live pane, or no answer: False."""
    from sessiontools.start.environment import host_environ
    try:
        done = tmux.run(["list-panes", "-t", window, "-F", "#{pane_dead}"],
                        env=host_environ(env), timeout=TMUX_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return False
    lines = (done.stdout or "").splitlines()
    return done.returncode == 0 and bool(lines) and all(text == "1" for text in lines)


def close_window(window: str, env: Mapping[str, str]) -> bool:
    """`tmux kill-window -t WINDOW`; True when it exits 0."""
    from sessiontools.start.environment import host_environ
    try:
        return tmux.run(["kill-window", "-t", window], env=host_environ(env),
                        timeout=TMUX_TIMEOUT_S).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def turned_on_by(store: str, env: Mapping[str, str]) -> str | None:
    """The seat that turned STORE's maintainer on, from `atom store maintainer
    status STORE --format json`; None when atom cannot say."""
    code, out, _err = run_atom(["store", "maintainer", "status", store, "--format", "json"], env)
    if code != 0:
        return None
    try:
        data = json.loads(out)
    except ValueError:
        return None
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        return None
    by = data[0].get("by")
    return by if isinstance(by, str) and by else None


#: One mail: (sent, why not), as `send(to, subject, body, sender, env)`.
#: Called through this name, so a test fakes it.
send = idle.send


# ---------- what is set up and what waits --------------------------------------

def stores(env: Mapping[str, str]) -> list[str]:
    """The stores set up here: the record files' stems, sorted."""
    folder = snapshot.state_dir(env) / "maintainer"
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return sorted(n[:-len(".json")] for n in names
                  if n.endswith(".json") and not n.startswith("."))


def waiting(env: Mapping[str, str], *,
            dry_run: bool) -> tuple[dict[str, list[str]], dict[str, str]]:
    """(asks, unread): `waited` without the moves."""
    asks, _moves, unread = waited(env, dry_run=dry_run)
    return asks, unread


def _strs(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def waited(env: Mapping[str, str], *, dry_run: bool) -> tuple[
        dict[str, list[str]], dict[str, list[str]], dict[str, str]]:
    """(asks, moves, unread) from one `atom store maintainer waiting --format json`: {store: its
    asks}, and {store: why} for each store atom could not read (a row with
    a `not_read` text; atom exits 3 then, and the other stores stand), and
    {store: its moves} (a row with no `moves` has none). What
    atom wrote to stderr at exit 0 or 3 goes on to ours unchanged, before
    its stdout is judged: a note on an ask it did not wait for, or the
    store it could not read."""
    args = ["store", "maintainer", "waiting", "--format", "json"] + (["--dry-run"] if dry_run else [])
    code, out, err = run_atom(args, env)
    if code not in (0, 3):
        last = (err.strip().splitlines() or [""])[-1]
        raise AtomFailed(f"atom store maintainer waiting: exit {code}" + (f": {last}" if last else ""))
    sys.stderr.write(err)
    try:
        data = json.loads(out)
    except ValueError:
        data = None
    bad = AtomFailed("atom store maintainer waiting: not the JSON it promises")
    if not isinstance(data, list):
        raise bad
    found: dict[str, list[str]] = {}
    moved: dict[str, list[str]] = {}
    unread: dict[str, str] = {}
    for item in data:
        if not isinstance(item, dict):
            raise bad
        store, asks, why = item.get("store"), item.get("asks"), item.get("not_read")
        moves = item.get("moves", [])
        if not isinstance(store, str) or not _strs(asks) or not _strs(moves) \
                or not (why is None or isinstance(why, str)):
            raise bad
        if why is None:
            found[store] = list(asks)
            moved[store] = list(moves)
        else:
            unread[store] = (why.strip().splitlines() or ["no reason given"])[0]
    return found, moved, unread


# ---------- the start file -----------------------------------------------------

def start_path(store: str, env: Mapping[str, str]) -> Path:
    return snapshot.state_dir(env) / START_DIR / f"{store}.json"


def _whole(value: object, least: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= least


def read_start(store: str, env: Mapping[str, str]) -> StartFile | None:
    """STORE's start file; None when there is none. StartFileError when it
    is there (a dangling link too) and is not one the starter writes."""
    path = start_path(store, env)
    if not os.path.lexists(path):
        return None
    try:
        data = json.loads(path.read_text())
    except (OSError, UnicodeDecodeError) as e:
        raise StartFileError(getattr(e, "strerror", None) or str(e)) from None
    except ValueError as e:
        raise StartFileError(f"not JSON: {e}") from None
    if not isinstance(data, dict):
        raise StartFileError("not a JSON object")
    if not _whole(data.get("at"), 0):
        raise StartFileError("its at is not a whole number of 0 or more")
    if not _whole(data.get("attempt"), 1):
        raise StartFileError("its attempt is not a whole number of 1 or more")
    window, gone = data.get("window"), data.get("gone")
    return StartFile(data["at"], data["attempt"], window if isinstance(window, str) else None,
                     data.get("mailed") is True, gone if _whole(gone, 0) else None)


def write_start(store: str, file: StartFile, env: Mapping[str, str]) -> None:
    """FILE as STORE's start file, written whole or not at all."""
    text = json.dumps({"at": file.at, "attempt": file.attempt, "window": file.window,
                       "mailed": file.mailed, "gone": file.gone}, indent=2) + "\n"
    changed._write_atomic(start_path(store, env), text)


def remove_start(store: str, env: Mapping[str, str]) -> bool:
    """Remove STORE's start file (a dangling link too); True when one was
    there."""
    path = start_path(store, env)
    if not os.path.lexists(path):
        return False
    path.unlink()
    return True


# ---------- the line -----------------------------------------------------------

def line(store: str, folder: Path, agent: str, model: str | None,
         plugin_dirs: list[str], fence_file: Path,
         parent: str | None = None, trust: bool = False) -> list[str]:
    """`session`'s words to start STORE's seat, without `session`. The
    seat runs inside FENCE_FILE, passed as `--settings`. The key is
    labelled with the seat, so the seat's signature and its From agree.
    PARENT is the address recorded as the new session's parent. TRUST:
    `--trust` after `start`, so session start answers Claude's dialog."""
    seat = seat_status.seat_of(store)
    words = ["start", *(["--trust"] if trust else []), "--in-tmux", "--tmux-target", f"{session_name(store)}:maintainer",
             "--no-switch", "--seat", seat, "--key-label", seat, "--subscribe", store, "--subscribe", seat,
             "--directory", str(folder)]
    if parent:
        words += ["--parent", parent]
    words.append(agent)
    if model:
        words += ["--model", model]
    for d in plugin_dirs:
        words += ["--plugin-dir", d]
    return words + ["--settings", str(fence_file), WAKE_READ]


# ---------- the fetch ----------------------------------------------------------

def fetch_branch(repo: Path, env: Mapping[str, str]) -> str | None:
    """The branch REPO's `origin/HEAD` names, when REPO has that local
    branch; else REPO's current branch; else None."""
    head = changed._git(["-C", str(repo), "symbolic-ref", "-q", "--short",
                         "refs/remotes/origin/HEAD"], env)
    name = head.stdout.strip().removeprefix("origin/") if head.returncode == 0 else ""
    if name and changed._git(["-C", str(repo), "rev-parse", "--verify", "-q",
                              f"refs/heads/{name}"], env).returncode == 0:
        return name
    cur = changed._git(["-C", str(repo), "symbolic-ref", "-q", "--short", "HEAD"], env)
    name = cur.stdout.strip()
    return name if cur.returncode == 0 and name else None


def clone_ref(folder: Path, ref: str) -> str | None:
    """The sha of REF in FOLDER, read as files: `.git/REF`, else
    `.git/packed-refs`. No git."""
    dot = folder / ".git"
    try:
        text = (dot / ref).read_text().strip()
        if re.fullmatch(r"[0-9a-f]{40,64}", text):
            return text
    except (OSError, UnicodeDecodeError):
        pass
    try:
        packed = (dot / "packed-refs").read_text()
    except (OSError, UnicodeDecodeError):
        return None
    for text in packed.splitlines():
        parts_ = text.split()
        if len(parts_) == 2 and parts_[1] == ref and not text.startswith(("#", "^")):
            return parts_[0]
    return None


def _short(sha: str | None) -> str:
    return sha[:7] if sha else "none"


def fetch_clone(folder: Path, repo: Path, env: Mapping[str, str]) -> str:
    """Fetch REPO's branch into FOLDER's origin/B: one line, never raises."""
    try:
        # REPO first: a repository that is gone is a failed fetch, not an
        # unclean clone (unclean reads the config through REPO's git).
        probe = changed._git(["-C", str(repo), "rev-parse", "--git-dir"], env)
        if probe.returncode != 0:
            last = ((probe.stderr or "").strip().splitlines() or [""])[-1]
            return (f"fetch failed (exit {probe.returncode}): {last}; "
                    "the clone's origin is stale")
        dot = folder / ".git"
        why: list[str] | None = None
        if dot.is_symlink() or not dot.is_dir():
            why = [f"{dot} is not a directory"]
        else:
            why = changed.unclean(folder, repo, env) or None
        branch = fetch_branch(repo, env)
        stale = f"origin/{branch or '?'} is stale"
        if why:
            return f"no fetch: {folder} is not clean ({'; '.join(why)}); {stale}"
        if branch is None:
            return f"no fetch: {repo} has no branch to fetch"
        ref = f"refs/remotes/origin/{branch}"
        old = clone_ref(folder, ref)
        # REPO is the record's path, never `origin`: the fetch reads no
        # remote.origin.url, which is why that key may sit on the clean list.
        # --git-dir, never -C: -C lets git DISCOVER the repository, and a
        # .git that is not a git folder falls back to FOLDER itself as a bare
        # repo, whose FOLDER/config unclean never reads (Wren's probe).
        done = changed._git(["--git-dir", str(dot), "fetch", "--no-recurse-submodules",
                             "--no-auto-maintenance", "-q", str(repo),
                             f"+refs/heads/{branch}:{ref}"], env,
                            timeout=FETCH_TIMEOUT_S)
        if done.returncode != 0:
            last = ((done.stderr or "").strip().splitlines() or [""])[-1]
            return f"fetch failed (exit {done.returncode}): {last}; origin/{branch} is stale"
        new = clone_ref(folder, ref)
        if old == new:
            return f"origin/{branch} at {_short(new)}, nothing new"
        return f"fetched origin/{branch}: {_short(old)} to {_short(new)}"
    except Exception as e:  # noqa: BLE001 - the seat starts whatever this says
        return f"fetch failed (exit 1): {e}; the clone's origin is stale"


def fetch_plan(folder: Path, repo: Path, env: Mapping[str, str]) -> str:
    """The dry run's fetch line: no fetch."""
    branch = fetch_branch(repo, env)
    if branch is None:
        text = f"  fetch       {repo} has no branch to fetch"
    else:
        sha = changed._git(["-C", str(repo), "rev-parse", "--verify", "-q",
                            f"refs/heads/{branch}"], env).stdout.strip() or None
        mine = clone_ref(folder, f"refs/remotes/origin/{branch}")
        text = (f"  fetch       {repo} {branch} at {_short(sha)}; the clone's "
                f"origin/{branch} at {_short(mine)}")
    why = changed.unclean(folder, repo, env)
    return text + (f"; not clean: {'; '.join(why)}" if why else "")


# ---------- the judge ----------------------------------------------------------

def _claimed_at(claim: Mapping | None) -> int | None:
    value = claim.get("claimedAt") if claim else None
    if not isinstance(value, str):
        return None
    try:
        return int(datetime.fromisoformat(value).timestamp())
    except ValueError:
        return None


def _first_line(e: Exception) -> str:
    return (str(e).splitlines() or [""])[0]


def bare(mid: str) -> str:
    """MID without one leading `<` and one trailing `>`."""
    return mid.removeprefix("<").removesuffix(">")


def _hhmm(at: float) -> str:
    """AT as local `HH:MM`."""
    return datetime.fromtimestamp(at).astimezone().strftime("%H:%M")


def last_park(claim: Mapping | None, env: Mapping[str, str]) -> park.Record | None:
    """The clean park record of the session CLAIM names, else None (no
    claim, no `sessionId`, no record, one that does not parse, or one
    `idle.parked_clean` refuses). Never raises."""
    try:
        sid = claim.get("sessionId") if claim else None
        if not isinstance(sid, str) or not sid:
            return None
        rec = park.read(park.record_path(sid, env), sid)[0]
        return rec if idle.parked_clean(rec) else None
    except Exception:  # noqa: BLE001 - a record that cannot be read reads as none
        return None


def asleep(sid: str, now: int, env: Mapping[str, str]) -> str | None:
    """For a live seat's session SID: the words saying its seat parked and
    sleeps until its hearing returns, while that is after NOW; else None.
    They say the tick closes it only when `idle.parked_clean` reads the
    record clean. Never raises."""
    try:
        rec = park.read(park.record_path(sid, env), sid)[0]
        until = rec.hearing_until if rec is not None else None
        if isinstance(until, bool) or not isinstance(until, (int, float)) or until <= now:
            return None
        words = (f"its seat parked at {park.clock(rec.parked_at)}, asleep until "
                 f"{park.clock(until)}")
        # The tick closes only a clean park; an unclean one keeps the hearing
        # of the park before it, so its seat sleeps and is not closed.
        return words + ("; the tick closes it" if idle.parked_clean(rec) else "")
    except Exception:  # noqa: BLE001 - a record that cannot be read says nothing
        return None


def _live_sid(live: object) -> str | None:
    sid = getattr(getattr(live, "session", None), "id", None)
    return sid if isinstance(sid, str) and sid else None


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _waits(asks: int, moves: int) -> str:
    """What waits, as the START why says it."""
    if not moves:
        return f"{asks} asks wait" if asks != 1 else "1 ask waits"
    if not asks:
        return f"{moves} moves wait" if moves != 1 else "1 move waits"
    return f"{_plural(asks, 'ask', 'asks')} and {_plural(moves, 'move', 'moves')} wait"


def judge(store: str, asks: list[str], env: Mapping[str, str], *, now: int,
          tmux: Callable[[], bool], unread: str | None = None,
          moves: list[str] | None = None) -> Row:
    """STORE's verdict. The first step that holds decides; nothing after it
    is read. UNREAD is atom's reason when it could not read STORE's asks;
    MOVES are the moves that wait beside the asks."""
    from sessiontools.start import holders
    row = Row(store, list(asks), moves=list(moves or []))

    def done(verdict: str, why: str) -> Row:
        row.verdict, row.why = verdict, why
        return row

    # 1. the record
    try:
        record = changed.load_record(store, env) or {}
    except changed.RecordError as e:
        return done(SKIP, f"its record {changed.record_path(store, env)} cannot be read ({e}); "
                          "mend it or move it away")
    # 2. what waits
    if unread is not None:
        row.unread = unread
        return done(SKIP, f"atom could not read its asks ({unread})")
    if not asks and not row.moves:
        return done(NOTHING, "nothing waits")
    # 3. the holder
    seat = seat_status.seat_of(store)
    live = seat_status.live_seat(store, env)
    if live is not None:
        short = live.to_dict(time.time())["short"]
        row.holder = f"live {short}"
        sid = _live_sid(live)
        sleeping = asleep(sid, now, env) if sid else None
        return done(NOTHING, sleeping or f"its seat is live ({short})")
    try:
        claim = holders.read_claim(seat, env)
    except holders.ClaimUnreadable as e:
        return done(SKIP, str(e))
    launch = holders.claim_is_live(claim, procs.table())    # step 5 decides: it reads start_min
    row.holder = f"claim pid {claim['pid']}" if launch else "none"
    # 4. the agent and its settings
    agent = record.get("agent") or changed.AGENT
    repo = Path(record["repo"]) if record.get("repo") else None
    row.repo = str(repo) if repo is not None else ""
    try:
        changed._times(store, agent, env, "then the next arrival starts it")
    except changed.Failed as e:
        return done(SKIP, e.lines[-1] if e.lines else str(e))
    try:
        values = settings.resolve(role_settings.TOOL, None, agent, seat, env).values
    except settings.SettingsError as e:
        return done(SKIP, _first_line(e))
    block = values.get(role_settings.MAINTAINER)
    block = block if isinstance(block, dict) else {}
    start_min = block.get(role_settings.START_MIN)
    model = block.get(role_settings.MODEL)
    if not _whole(start_min, 1):
        return done(SKIP, f"maintainer.start_min is {start_min!r}: not whole minutes above 0")
    # 5. the start file
    path = start_path(store, env)
    try:
        started = read_start(store, env)
    except StartFileError as e:
        row.start = "unreadable"
        return done(SKIP, f"its start file {path} cannot be read ({e}); move it away")
    row.started = started
    claimed = _claimed_at(claim)
    if launch:
        row.start = "none" if started is None else f"{now - started.at} s old"
        if claimed is not None and now - claimed >= start_min * 60:
            row.held = now - claimed
            return done(NOTHING, f"a launch has held its claim {row.held} s and no seat is "
                                 f"live (pid {claim['pid']}); start_min {start_min}")
        return done(NOTHING, f"a launch holds its claim (pid {claim['pid']})")
    parked = last_park(claim, env)
    if parked is not None and started is not None and not (
            claimed is not None and claimed >= started.at and parked.parked_at > started.at):
        parked = None                     # a park before this start, or another seat's
    if parked is not None:
        row.parked = parked.parked_at
        row.start = "none" if started is None else f"spent (parked {_hhmm(parked.parked_at)})"
    elif started is None:
        row.start = "none"
    else:
        age = now - started.at
        young = age < start_min * 60
        mine = claimed is not None and claimed >= started.at    # a claim taken since this start
        # Counted before: the claim whose holder was seen gone is still the newest.
        counted = started.gone is not None and claimed in (None, started.gone)
        gone = (mine and young) or counted         # nobody holds it: step 3 found no holder
        if mine and not gone:
            row.start = "spent"
        elif young and not gone:
            row.start = f"young ({age} s)"
            return done(NOTHING, f"a start is under way: {age} s old, start_min {start_min}")
        else:
            row.start = f"failed (attempt {started.attempt})"
            row.gone = claimed if mine and young else started.gone
            if started.attempt >= 2:
                return done(NOTHING, f"two starts failed; "
                                     f"{changed.command(store, 'on', repo, agent)} clears it")
            row.attempt = 2
    if parked is not None:
        shown = {bare(i) for i in parked.shown or ()}
        if all(bare(i) in shown for i in [*row.asks, *row.moves]):
            return done(NOTHING, f"its last seat parked on these at {_hhmm(parked.parked_at)}")
    # 6. the model
    if isinstance(model, str) and "fable" in model.lower():
        return done(SKIP, f"maintainer.model is {model}: no seat is launched on Fable")
    model = model if isinstance(model, str) and model else None
    # 7. the folder
    folder = Path(record["folder"]) if record.get("folder") else \
        changed.folder_for(store, repo, env)
    if not folder.is_dir():
        return done(SKIP, f"its folder {folder} is not there; run "
                          f"{changed.command(store, 'on', repo, agent)} again")
    # 8. the fence: read each time, never written here
    try:
        fence.read(store, env, folder)
    except fence.FenceError as e:
        return done(SKIP, f"{_first_line(e)}; run "
                          f"{changed.command(store, 'on', repo, agent)} again")
    # 9. trust
    flag = False
    if trust.trusted(folder, env):
        row.trust = "yes"
    else:
        expected = changed.folder_for(store, repo, env)
        if folder.resolve() != expected.resolve():
            return done(SKIP, f"{folder} is not {expected}, the folder its record should "
                              "name; the starter answers Claude's dialog only there")
        row.trust = "not yet: this start answers Claude's dialog"
        flag = True
    # 10. tmux
    if not tmux():
        return done(SKIP, "no tmux server; none is born from here")
    # 11. start
    try:
        dirs = host(env).get(role_settings.PLUGIN_DIRS)
    except settings.SettingsError as e:
        return done(SKIP, _first_line(e))
    dirs = [d for d in dirs if isinstance(d, str)] if isinstance(dirs, list) else []
    by = turned_on_by(store, env)
    from sessiontools.start import parent as start_parent
    parent = start_parent.seat_address(by, env) if by else None
    row.line = line(store, folder, agent, model, dirs, fence.path(store, env), parent=parent, trust=flag)
    row.folder = str(folder)
    why = _waits(len(row.asks), len(row.moves)) + f" and no seat holds {seat}"
    if row.attempt == 2:
        why += "; start 2, the first failed"
    return done(START, why)


def plan(env: Mapping[str, str], *, dry_run: bool, now: int | None = None) -> list[Row]:
    """A row for each store set up here. None: [], and nothing else runs."""
    names = stores(env)
    if not names:
        return []
    asks, moves, unread = waited(env, dry_run=dry_run)
    now = int(time.time()) if now is None else now
    answer: list[bool] = []

    def up() -> bool:
        if not answer:
            answer.append(tmux_up(env))
        return answer[0]
    return [judge(name, asks.get(name, []), env, now=now, tmux=up, unread=unread.get(name),
                  moves=moves.get(name, []))
            for name in names]


# ---------- the dry run --------------------------------------------------------

def show(row: Row, env: Mapping[str, str]) -> list[str]:
    """The dry run's lines for one store."""
    count = "  waiting     not read" if row.unread else f"  waiting     {len(row.asks)}"
    ids = " ".join(f"<{ask}>" for ask in row.asks)      # atom's JSON gives them bare
    out = [row.store, count + (f"  {ids}" if ids else "")]
    if row.moves:
        out.append(f"  moves       {len(row.moves)}  " + " ".join(f"<{m}>" for m in row.moves))
    out += [f"  holder      {row.holder}",
            f"  start file  {row.start}"]
    if row.trust:
        out.append(f"  trust       {row.trust}")
    out += [f"  verdict     {row.verdict}: {row.why}"]
    if row.verdict != START:
        return out
    pane = parts.pane_path(env)
    out += [f"  window      {session_name(row.store)}:maintainer, on the default tmux server",
            f"  line        session {shlex.join(row.line)}",
            f"  pane PATH   {pane or '-'}"]
    if row.repo:
        out.append(fetch_plan(Path(row.folder), Path(row.repo), env))
    if pane is None:
        return out + [("  tmux's global PATH cannot be read; it would count as start "
                       f"{row.attempt}")]
    out.append("  session start --dry-run prints:")
    code, stdout, stderr = run_session(["start", "--dry-run"] + row.line[1:],
                                       {**env, "PATH": pane})
    out += [f"    {text}" for text in stdout.splitlines()]
    if code != 0:
        out.append(f"  session start --dry-run failed (exit {code}):")
        out += [f"    {text}" for text in stderr.splitlines()]
    return out


# ---------- the run ------------------------------------------------------------

#: The judge's why for two failed starts: PREFIX, `on`'s whole line, SUFFIX.
_TWICE_PREFIX = "two starts failed; "
_TWICE_SUFFIX = " clears it"


def _on_command(row: Row) -> str:
    """`on`'s whole line, cut from the judge's why for two failed starts, so
    the mail says the very line the dry run does."""
    why = row.why
    if why.startswith(_TWICE_PREFIX) and why.endswith(_TWICE_SUFFIX):
        return why[len(_TWICE_PREFIX):-len(_TWICE_SUFFIX)]
    return changed.command(row.store, "on")


def _launch(row: Row, env: Mapping[str, str], now: int) -> list[str]:
    out: list[str] = []
    first = row.started
    if row.attempt == 2 and first is not None and isinstance(first.window, str) \
            and window_dead(first.window, env) and close_window(first.window, env):
        out.append(f"closed the first start's dead window ({first.window})")
    write_start(row.store, StartFile(now, row.attempt, None, False), env)   # before the launch
    # A pane takes the PATH of whoever runs new-window: hand it tmux's own.
    pane = parts.pane_path(env)
    if pane is None:
        out.append(f"tmux's global PATH cannot be read; it counts as start {row.attempt}")
        return out
    if row.repo:
        out.append(fetch_clone(Path(row.folder), Path(row.repo), env))   # starts whatever it says
    code, stdout, stderr = run_session(row.line, {**env, "PATH": pane})
    # Imported here, not at the top: sessiontools.start loads PyYAML.
    from sessiontools.start.errors import EXIT_DIALOG, EXIT_SLOW
    found = re.search(r"\((@\d+)\)", stdout)
    window = found.group(1) if found else None
    last = (stderr.strip().splitlines() or [""])[-1].strip() if stderr.strip() else ""
    where = f"{session_name(row.store)}:maintainer" + (f" ({window})" if window else "")
    if code == EXIT_DIALOG:
        file = StartFile(now, row.attempt, window, False)
        write_start(row.store, file, env)
        out.append(f"session start left a dialog standing (exit 4): {last}")
        return out + _dialog(row, file, last, env)
    if code == EXIT_SLOW:
        write_start(row.store, StartFile(now, row.attempt, window, False), env)
        out.append(f"session start is slow (exit 5): {last}; its window {where} is kept, "
                   f"start {row.attempt}")
        return out
    if code != 0:
        out.append(f"session start failed (exit {code})" + (f": {last}" if last else "")
                   + f"; it counts as start {row.attempt}")
        return out
    write_start(row.store, StartFile(now, row.attempt, window, False), env)
    text = f"started {seat_status.seat_of(row.store)} in {where}, start {row.attempt}"
    if "--trust" in row.line:
        text += f"; Claude trusts {row.folder} now"
    out.append(text)
    return out


def _dialog(row: Row, file: StartFile, last: str, env: Mapping[str, str]) -> list[str]:
    """Exit 4: one mail to the seat that turned the store on, kept in the
    start file as `mailed`; none when another hand answered the dialog."""
    store, seat = row.store, seat_status.seat_of(row.store)
    if trust.trusted(Path(row.folder), env) and "MCP approval" not in last:
        return [(f"Claude trusts {row.folder} now: the dialog was answered by another "
                 "hand; no mail")]
    to = turned_on_by(store, env) or store
    window = f"{session_name(store)}:maintainer" + (f" ({file.window})" if file.window else "")
    body = "\n".join([
        f"A start of {seat} stopped at a dialog it could not answer:",
        "",
        last,
        "",
        f"Window: {window}, on the default tmux server",
        f"Waiting: {len(row.asks)}",
        *(f"  <{ask}>" for ask in row.asks),
        "",
        f"Nothing more starts for {store} while it holds the claim.",
    ]) + "\n"
    ok, why = send(to, f"{store}'s maintainer waits at a dialog", body, seat, env)
    if not ok:
        return [f"could not mail {to} ({why})"]
    write_start(store, file._replace(mailed=True), env)
    return [f"mailed {to}: a dialog stands"]


def _mail(row: Row, file: StartFile, env: Mapping[str, str]) -> list[str]:
    """One mail to the seat that turned the store on, and `mailed` in FILE
    when it went: two starts failed, or a launch has held its claim."""
    store, seat = row.store, seat_status.seat_of(row.store)
    if row.held is None:
        subject = f"{store}'s maintainer did not start, twice"
        first = f"{store}'s maintainer was started twice and neither start left a seat running."
        last = f"Nothing more starts for {store} until this runs: {_on_command(row)}"
        said = "two starts failed"
    else:
        subject = f"{store}'s maintainer launch has not come up"
        first = (f"A launch of {seat} has held its claim {row.held} s and no seat is live "
                 f"({row.holder}).")
        last = (f"Nothing more starts for {store} while it holds the claim. Its window is "
                "left as it is: it may wait at a prompt.")
        said = "a launch holds its claim and no seat is live"
    to = turned_on_by(store, env) or store
    window = f"{session_name(store)}:maintainer" + (f" ({file.window})" if file.window else "")
    body = "\n".join([
        first,
        "",
        f"Window: {window}, on the default tmux server",
        f"Waiting: {len(row.asks)}",
        *(f"  <{ask}>" for ask in row.asks),
        *([f"Moves: {len(row.moves)}", *(f"  <{m}>" for m in row.moves)] if row.moves else []),
        "",
        last,
    ]) + "\n"
    # The job that runs this names no seat: then the mail is From STORE's own.
    ok, why = send(to, subject, body, seat, env)
    if not ok:
        return [f"could not mail {to} ({why})"]
    write_start(store, file._replace(mailed=True), env)
    return [f"mailed {to}: {said}"]


def act(row: Row, env: Mapping[str, str], *, now: int) -> list[str]:
    """What a plain run does for ROW: a line for each thing done."""
    file = row.started
    if row.holder.startswith(("live ", "claim pid ")):
        # Its start file stays: a holder gone inside start_min is a failed start.
        if row.held is not None and file is not None and not file.mailed:
            return _mail(row, file, env)
        return []
    out: list[str] = []
    if row.start == "spent":
        remove_start(row.store, env)
        out.append("removed its start file: spent")
    if row.verdict == START:
        return out + _launch(row, env, now)
    if file is not None and file.gone != row.gone:
        file = file._replace(gone=row.gone)       # counted: it is not spent at start_min
        write_start(row.store, file, env)
    if row.verdict == NOTHING and row.start.startswith("failed (attempt ") \
            and file is not None and not file.mailed:
        return out + _mail(row, file, env)
    return out


def main(argv: list[str], env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    hook = env.get("ATOM_HOOK") or ""
    if hook:
        print(f"{PROG}: not run from inside an atom hook (ATOM_HOOK={hook})", file=sys.stderr)
        return 2
    a = build_parser().parse_args(argv)
    if stores(env) and not switch.read(env).on:
        print(switch.OFF_LINE)
        if not a.dry_run:
            return 0
    if a.dry_run:
        return _dry_run(env)
    now = int(time.time())
    try:
        rows = plan(env, dry_run=False, now=now)
    except AtomFailed as e:
        print(f"{PROG}: {e}", file=sys.stderr)
        return 1
    code = 0
    for row in rows:                       # none set up: nothing printed (runs on every arrival)
        if row.verdict == SKIP:
            print(f"{row.store}: SKIP: {row.why}", file=sys.stderr, flush=True)
        try:
            lines = act(row, env, now=now)
        except Exception as e:  # noqa: BLE001 - one store's failure must not stop the others
            print(f"{row.store}: failed: {e}", file=sys.stderr, flush=True)
            code = 1
            continue
        for text in lines:
            print(f"{row.store}: {text}", flush=True)
    return code


def _dry_run(env: Mapping[str, str]) -> int:
    try:
        rows = plan(env, dry_run=True)
    except AtomFailed as e:
        print(f"{PROG}: {e}", file=sys.stderr)
        return 1
    if not rows:
        print("no store is set up here")
        return 0
    for row in rows:
        for text in show(row, env):
            print(text)
    return 0
