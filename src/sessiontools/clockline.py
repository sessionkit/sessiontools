"""The clock line: on every tool batch, the time and how full the context
window is. A figure, never an instruction.

    [clock] 12:34 UTC | ctx 182K/1.00M (18%)

It runs as the plugin's PostToolBatch hook (`hooks/clock-hook`, a POSIX
shim that runs `main()`), beside the settle alert. One variable, read from
the environment the hook inherits:

    SESSIONTOOLS_HOOK_CLOCK   on / 1 / true / yes (any case): the line is
                              said. Anything else, unset included, is OFF,
                              and the shim exits before python starts.

THE CLOCK HAS NO WARN LINE.
`SESSION_CLOCK_WARN_AT` is retired: it was a second warning at a mark, and
a session must never hear two. Set or not, it is never read; the one warning
is the settle alert's (`settings` `session` `settle.*`). The clock keeps its
figure.

The count is the settle alert's: `window.scan()` on the transcript the
payload names, once this batch's own assistant row is on disk
(`settle.await_batch_row`), and `window.resolve_window()` for the size, so
`CONTEXT_MAX` tightens it as it does for `session context`. Nothing in
`settle` is changed; its helpers are imported.

THE TAPE LINE. While `mouth record` rolls, a second line follows the clock:

    [tape] mouth record rolling since 12:34, take NAME

It rides the clock switch (a clock-off session, and a subagent's batch, hear
none and never run `mouth`). SESSIONTOOLS_HOOK_TAPE=off (or 0/false/no)
switches it off. The clock line itself is unchanged, byte for byte. No take,
a failing or slow `mouth` (0.5 s, its process group killed): no second line.

NEVER A GUESS. A window that cannot be known renders `ctx 182K/?`; no
transcript, no usage row, or the `<synthetic>` zero tail (used 0 after a
real peak, see `window.Usage`) renders `ctx ?`. The clock is still said.
No mail count: mail is not this hook's.

IT NEVER BREAKS A TURN. `main()` swallows everything and returns 0, and it
never writes to stderr.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Mapping

from sessiontools import settle, window

SWITCH_ENV = "SESSIONTOOLS_HOOK_CLOCK"

#: Exactly these (any case) switch the line on. No whitespace is trimmed:
#: the shim's `case` decides first and trims nothing, so the two agree.
ON_WORDS = frozenset({"on", "1", "true", "yes"})

WORKTAG_ENV = "SESSIONTOOLS_HOOK_WORKTAG"

#: Exactly these (any case) switch the worktag note off. Unset is on.
OFF_WORDS = frozenset({"off", "0", "false", "no"})

TAPE_ENV = "SESSIONTOOLS_HOOK_TAPE"

#: Seconds `mouth` may take, each of the two waits (before and after killpg).
TAPE_TIMEOUT_S = 0.5

_TAPED = re.compile(r"taped: take (.+) \(since (\d{1,2}:\d{2})\)\s*")

#: The clock, as `date '+%H:%M %Z'` prints it.
CLOCK_FORMAT = "%H:%M %Z"


def switched_on(env: Mapping[str, str]) -> bool:
    return env.get(SWITCH_ENV, "").lower() in ON_WORDS


def clock(now: time.struct_time) -> str:
    """`12:34 UTC`. `%Z` can be empty on some hosts: no stray space."""
    return " ".join(time.strftime(CLOCK_FORMAT, now).split())


def reading(usage: window.Usage | None) -> int | None:
    """The count in the window, or None when there is none to claim: no
    transcript, no usage row, or the `<synthetic>` zero tail."""
    if usage is None or usage.usage_rows == 0:
        return None
    if usage.used == 0 and usage.peak > 0:
        return None
    return usage.used


def turn_batches(path) -> int:
    """Tool batches since the last real prompt: distinct assistant message
    ids that carry a tool_use, after the last `user` row that is not only
    tool results. No prompt found: counted from the top. Unreadable: 0."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except (OSError, ValueError, TypeError):
        return 0
    ids: set = set()
    anon = 0
    for raw in text.splitlines():
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        msg = row.get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        if row.get("type") == "user":
            only_results = (isinstance(content, list) and bool(content) and all(
                isinstance(i, dict) and i.get("type") == "tool_result"
                for i in content))
            if not only_results:
                ids, anon = set(), 0
        elif row.get("type") == "assistant" and isinstance(content, list):
            if any(isinstance(i, dict) and i.get("type") == "tool_use"
                   for i in content):
                mid = msg.get("id")
                if isinstance(mid, str) and mid:
                    ids.add(mid)
                else:
                    anon += 1
    return len(ids) + anon


def _pane_ask(pane: str) -> str | None:
    """The pane's @ask, stripped; None on any failure, timeout or non-zero exit."""
    try:
        done = subprocess.run(
            ["tmux", "show-options", "-pqv", "-t", pane, "@ask"],
            capture_output=True, text=True, timeout=0.5)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if done.returncode != 0:
        return None
    return done.stdout.strip()


def worktag_wanted(env: Mapping[str, str]) -> bool:
    """The cheap gates: in tmux (`TMUX_PANE` set) and the worktag switch
    not off. Checked before any transcript is parsed for counting."""
    if not env.get("TMUX_PANE", ""):
        return False
    return env.get(WORKTAG_ENV, "").lower() not in OFF_WORDS


def no_worktag(env: Mapping[str, str], count: int) -> bool:
    """True on the 5th, 25th, 45th batch of a turn, in tmux, switch not off,
    when the pane's @ask is empty. Never a guess."""
    if count < 5 or (count - 5) % 20 != 0:
        return False
    if not worktag_wanted(env):
        return False
    return _pane_ask(env["TMUX_PANE"]) == ""


def line(now: time.struct_time, used: int | None, size: int | None,
         no_tag: bool = False) -> str:
    """The first line: `[clock] HH:MM TZ | ctx used/max (pct%)`, or its
    degraded forms `ctx used/?` and `ctx ?`."""
    if used is None:
        ctx = "ctx ?"
    elif size is None:
        ctx = f"ctx {window.fmt_tokens(used)}/?"
    else:
        ctx = (f"ctx {window.fmt_tokens(used)}/{window.fmt_tokens(size)} "
               f"({used * 100 // size}%)")
    out = f"[clock] {clock(now)} | {ctx}"
    return out + " | no worktag" if no_tag else out


def tape_line(env: Mapping[str, str]) -> str | None:
    """The `[tape] ...` line while `mouth record` rolls, else None. Never
    raises, never waits past 0.5 s, never leaves a child holding the pipe."""
    if env.get(TAPE_ENV, "").lower() in OFF_WORDS:
        return None
    try:
        proc = subprocess.Popen(
            ["mouth", "record", "status", "--brief"], stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, start_new_session=True, env=dict(env),
            text=True, errors="replace")
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    try:
        out, _ = proc.communicate(timeout=TAPE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            proc.communicate(timeout=TAPE_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            try:
                proc.stdout.close()
            except (OSError, ValueError, AttributeError):
                pass
        except (OSError, ValueError):
            pass
        return None
    except (OSError, ValueError):
        return None
    if proc.returncode != 0:
        return None
    first = out.splitlines()[0].strip() if out.strip() else ""
    if not first:
        return None
    m = _TAPED.fullmatch(first)
    if m:
        return f"[tape] mouth record rolling since {m.group(2)}, take {m.group(1)}"
    return "[tape] " + first


def decide(env: Mapping[str, str], payload: object,
           now: time.struct_time | None = None) -> str | None:
    """What to say for this batch, or None for silence.

    Silent: switched off; a payload that is not an object; a subagent's
    batch (payload `agent_id`: the count is the parent's, and the line
    would land in the subagent). Otherwise the clock line, always, and only
    that: there is no warn line (`SESSION_CLOCK_WARN_AT` is retired)."""
    if not switched_on(env) or not isinstance(payload, dict):
        return None
    if payload.get("agent_id"):
        return None
    path = settle._transcript(payload, env)
    usage = None
    if path is not None:
        try:
            settle.await_batch_row(path, settle.batch_ids(payload))
            usage = window.scan(path)
        except OSError:
            usage = None
    used = reading(usage)
    size = None if used is None else window.resolve_window(usage.model, used, env)
    no_tag = False
    if path is not None and worktag_wanted(env):
        no_tag = no_worktag(env, turn_batches(path))
    text = line(time.localtime() if now is None else now, used, size, no_tag)
    tape = tape_line(env)
    return text + "\n" + tape if tape else text


def main(stdin=None, stdout=None, env: Mapping[str, str] | None = None) -> int:
    """Read the hook payload, maybe print one line of JSON. Always 0."""
    try:
        env = os.environ if env is None else env
        stdin = sys.stdin if stdin is None else stdin
        stdout = sys.stdout if stdout is None else stdout
        if not switched_on(env):
            return 0            # before reading stdin: nothing asked, nothing done
        payload = json.loads(stdin.read() or "null")
        text = decide(env, payload)
        if text:
            stdout.write(settle.hook_output(text, payload) + "\n")
            stdout.flush()
    except BaseException:  # noqa: BLE001, S110 - a hook must never break a turn
        pass
    return 0
