"""upwatch: `session start --wait` waits until the seat it placed is up.

Claude Code fires no hook before its session starts, so the prompts that
come first tell nobody: the trust dialog ("Yes, I trust this folder") and
the MCP approval ("New MCP server found"). A worker sat 7 minutes on them
and a seat 7 hours (measured 10 Dec 2026). So, with `--wait`:

- the placing launcher hands the pane `SESSIONTOOLS_UP=up-TOKEN` (the
  launch's own token: the session id is minted in the pane, after the
  placement, and a pane id comes back after a server restart);
- the SessionStart hook `session-info up` signals that tmux channel
  (`tmux wait-for -S`), from the pane, on its own server;
- the launcher waits on the channel itself, in its caller's own process
  tree, and its exit code says how it went. A signal sent before the wait
  is kept (measured on tmux next-3.9), so a fast start is never missed.

Each round waits STEP seconds. A round that ends with no signal reads the
pane: gone, or dead (a launch refused in the window: `remain-on-exit
failed` keeps it), ends the wait; a dialog on screen ends it at once; no
dialog and a program state that says it runs (idle, working, done: tmux
3.9) is a start, as when the plugin has no `up` verb yet; SLOW seconds of
none of these end it as a slow start.

The wait sends nothing, neither keys nor mail, unless `--trust` is on: then
it answers the trust dialog, and only that, with Down and Enter. A detached watcher cannot
mail as its starter (sessionmail's inherited-identity guard drops its seat
words), so the caller waits: an agent runs `session start --wait` as a
background task and its exit wakes it.
"""

from __future__ import annotations

import re
import subprocess
import time
from collections.abc import Callable, Mapping
from typing import NamedTuple

from sessiontools import tmux as _tmux
from sessiontools.start.errors import EXIT_DIALOG, EXIT_GONE, EXIT_OK, EXIT_SLOW

UP_ENV = "SESSIONTOOLS_UP"
STEP = 5.0      # seconds a round waits on the channel
SLOW = 60.0     # seconds of no signal, no dialog and no running program

# Claude Code's trust question, in both its wordings: "Accessing workspace:"
# (2.1.326) and "Trust this folder?" (2.1.353 to 2.1.358, measured). In a folder
# below a repository's root, or in a linked worktree, the new one asks for the
# whole repository and names its root.
TRUST = re.compile(r"Yes, I trust this (?:folder|repository)")
TRUST_YES = re.compile(r"^\s*❯\s*Yes, I trust this (?:folder|repository)", re.MULTILINE)
ASKS = re.compile(r"^\s*(?:Accessing workspace:|Trust this (?:folder|repository)\?)\s*$")
REPOSITORY = "Yes, I trust this repository"
BAR = "│"           # before each line of a folder the new wording has to wrap
CURSOR_STEP = 0.1   # seconds between reads of the pane after Down
CURSOR_WAIT = 2.0   # seconds the cursor has to reach Yes
MCP = re.compile(r"New MCP server found in this project:\s*(\S+)")

#: How the wait ended (KIND) and, for the MCP approval, the server's NAME;
#: for a dead pane, its exit status.
class Outcome(NamedTuple):
    kind: str           # up, trust, mcp, slow, gone, dead, untrusted
    name: str = ""


#: Each end's exit code: 0 up, 4 a dialog, 5 slow, 6 the pane gone or dead.
CODES = {"up": EXIT_OK, "trust": EXIT_DIALOG, "mcp": EXIT_DIALOG,
         "slow": EXIT_SLOW, "gone": EXIT_GONE, "dead": EXIT_GONE,
         "untrusted": EXIT_DIALOG}

#: What each end says after "WHO (pane P, window W)".
SAYS = {
    "up": "is up: its session started.",
    "trust": ("is on the trust dialog: Down then Enter trusts the folder; "
              "Enter alone answers No and exits."),
    "mcp": ("is on the MCP approval for {name}: Enter continues without it "
            "(the default); Up Up then Enter uses it, Up then Enter it and "
            "every later one in the project."),
    "untrusted": ("is still on the trust dialog for {folder}: --trust could not "
                  "answer it ({name}). Launch claude there once by hand to trust it."),
    "slow": ("has not started after {slow:.0f} s: no signal from its "
             "SessionStart hook, no known dialog on screen."),
    "gone": "closed before its session started.",
    "dead": ("died before its session started (status {name}): "
             "tmux capture-pane -p -t {pane} shows why."),
}


def channel(token: str) -> str:
    return "up-" + token


def dialog(screen: str) -> tuple[str, str] | None:
    """The pre-session dialog on SCREEN: ("trust", ""), ("mcp", NAME), or None."""
    if TRUST.search(screen):
        return ("trust", "")
    found = MCP.search(screen)
    if found:
        return ("mcp", found.group(1))
    return None


Run = Callable[..., subprocess.CompletedProcess]


def wait_up(chan: str, wait: float, env: Mapping[str, str] | None, run: Run = _tmux.run, *,
            socket: str | None = None) -> bool:
    """True when CHAN is signalled within WAIT seconds. `subprocess.run`
    kills the waiting client on its timeout."""
    try:
        return run(["wait-for", chan], socket=socket, env=env, timeout=wait).returncode == 0
    except subprocess.TimeoutExpired:
        return False
    except OSError:
        return False


#: OSC 7501 states that mean the program is past its dialogs and running:
#: Claude Code reports blocked on the trust dialog and nothing during the MCP
#: approval (measured, next-3.9), so any of these is a session that started.
RUNNING = ("idle", "working", "done")


class PaneState(NamedTuple):
    dead: bool
    status: str         # pane_dead_status, when dead
    program: str        # pane_program_state: "" on tmux 3.8


def pane_state(pane: str, env: Mapping[str, str] | None, run: Run = _tmux.run, *,
               socket: str | None = None) -> PaneState | None:
    """PANE's dead flag, dead status and program state (tmux 3.9's
    pane_program_state, which covers a seat whose plugin has no `up` verb
    yet: the launcher and the plugin install apart). None when it cannot
    be read."""
    try:
        result = run(["display-message", "-p", "-t", pane,
                      "#{pane_dead}\t#{pane_dead_status}\t#{pane_program_state}"],
                     socket=socket, env=env, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    dead, status, program = (result.stdout.rstrip("\n").split("\t") + ["", "", ""])[:3]
    return PaneState(dead == "1", status, program.strip())


def capture(pane: str, env: Mapping[str, str] | None, run: Run = _tmux.run, *,
            socket: str | None = None) -> str | None:
    """PANE's screen, or None when the pane (or its server) is gone."""
    try:
        result = run(["capture-pane", "-p", "-t", pane], socket=socket, env=env, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def dialog_folder(screen: str) -> str | None:
    """The folder the trust dialog names: the paragraph after its first line
    (`ASKS`, the last one on SCREEN), its lines joined with every whitespace
    character removed (the dialog wraps a long path, and may put a BAR before
    each of its lines). None when there is none."""
    lines = screen.splitlines()
    asked = [index for index, text in enumerate(lines) if ASKS.match(text)]
    if not asked:
        return None
    index = asked[-1] + 1
    while index < len(lines) and not lines[index].strip():
        index += 1
    paragraph = []
    while index < len(lines) and lines[index].strip():
        paragraph.append(lines[index])
        index += 1
    if not paragraph:
        return None
    if all(text.lstrip().startswith(BAR) for text in paragraph):
        paragraph = [text.lstrip()[len(BAR):] for text in paragraph]
    return "".join("".join(paragraph).split())


def names_folder(screen: str, folder: str) -> bool:
    """True only when the dialog's folder EQUALS FOLDER (whitespace removed):
    never a substring, so /x/a is not a dialog for /x/ab."""
    named = dialog_folder(screen)
    return named is not None and named == "".join(folder.split())


def send_keys(pane: str, key: str, env: Mapping[str, str] | None, run: Run = _tmux.run, *,
              socket: str | None = None) -> bool:
    """`tmux send-keys -t PANE KEY`: True when tmux took it."""
    try:
        return run(["send-keys", "-t", pane, key], socket=socket, env=env,
                   timeout=5).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def answer_trust(pane: str, folder: str, screen: str, env: Mapping[str, str] | None,
                 run: Run = _tmux.run, *, socket: str | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> str:
    """Answer the trust dialog on SCREEN: Down, see the cursor on Yes, Enter.
    "" when done; else why not, with no Enter sent."""
    if not names_folder(screen, folder):
        return ("the dialog asks for a whole repository" if REPOSITORY in screen
                else "the dialog names another folder")
    if not send_keys(pane, "Down", env, run, socket=socket):
        return "tmux took no keys"
    for _ in range(max(1, round(CURSOR_WAIT / CURSOR_STEP))):
        seen = capture(pane, env, run, socket=socket)
        if seen is not None and TRUST_YES.search(seen):
            break
        sleep(CURSOR_STEP)
    else:
        return "the cursor did not reach Yes"
    if not send_keys(pane, "Enter", env, run, socket=socket):
        return "tmux took no keys"
    return ""


def wait(chan: str, pane: str, env: Mapping[str, str] | None, step: float = STEP,
         slow: float = SLOW, run: Run = _tmux.run, *,
         socket: str | None = None, trust: str | None = None,
         sleep: Callable[[float], None] = time.sleep) -> Outcome:
    """Wait for CHAN; end at the first thing the caller must know: up, a
    dialog (trust, mcp), a slow start, or the pane gone or dead. SLOW
    counts in rounds of STEP, so a slow tmux call never cuts it short.
    With TRUST (the folder's real path) the trust dialog is answered once,
    by keys (`answer_trust`), and the wait goes on."""
    quiet, rounds = 0, max(1, round(slow / step))
    answered = False
    while True:
        if wait_up(chan, step, env, run, socket=socket):
            return Outcome("up", "trusted" if answered else "")
        screen = capture(pane, env, run, socket=socket)
        if screen is None:
            return Outcome("gone")
        state = pane_state(pane, env, run, socket=socket)
        if state is not None and state.dead:
            return Outcome("dead", state.status)
        found = dialog(screen)
        if found == ("trust", "") and trust is not None:
            if answered:
                return Outcome("untrusted", "still there after Down, Enter")
            why = answer_trust(pane, trust, screen, env, run, socket=socket, sleep=sleep)
            if why:
                return Outcome("untrusted", why)
            answered = True
            continue
        if found:
            return Outcome(*found)
        if state is not None and state.program in RUNNING:
            return Outcome("up", "trusted" if answered else "")
        quiet += 1
        if quiet >= rounds:
            return Outcome("slow")


def line(ended: Outcome, who: str, pane: str, window: str = "", slow: float = SLOW,
         folder: str = "") -> str:
    """The one line a wait prints. A dialog's line names the keys that
    answer it, which nothing has sent."""
    where = f"pane {pane}" + (f", window {window}" if window else "")
    said = SAYS[ended.kind].format(name=ended.name, slow=slow, pane=pane, folder=folder)
    if ended.kind in ("trust", "mcp"):
        said += f" Nothing was sent: tmux send-keys -t {pane} ..."
    if ended.kind == "up" and ended.name == "trusted":
        said += f" It trusted {folder}: Down, Enter answered the dialog."
    return f"{who} ({where}) {said}"
