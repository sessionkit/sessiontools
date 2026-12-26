"""A launch's mail address, and its parent's: who started it.

The PLACER works the parent out, in the caller's environment: a placed pane
resolves in tmux's environment, which names whoever started the server.
`parent_of` reads no tmux and never a pane option. The pane's own launch
records both (`record_launch`, `mark_pane`); only there, with no parent
handed to it, is the pane's `@parent` read; a respawn hands it on.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable, Mapping, MutableMapping

from sessiontools import claude_code, settings, tmux
from sessiontools.start.environment import host_environ
from sessiontools.start.identity import BIRTH_SETTINGS

#: The hand-off's name for the parent, and the new pane's tmux option.
PARENT_ENV = "SESSION_START_PARENT"
PARENT_OPTION = "@parent"
#: The pane's tmux option for the launch's own address.
ADDRESS_OPTION = "@address"

#: `message address` must never hold a launch up for long.
ADDRESS_TIMEOUT_S = 5
#: Nor must a call to tmux.
TMUX_TIMEOUT_S = 5


def caller_address(environ: Mapping[str, str], run=subprocess.run) -> str:
    """The `address` `message address --json` answers in ENVIRON; "" when it
    fails, hangs, is not there or gives none."""
    try:
        result = run(["message", "address", "--json"], env=dict(environ),
                     capture_output=True, text=True, timeout=ADDRESS_TIMEOUT_S)
        if result.returncode != 0:
            return ""
        data = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return ""
    address = data.get("address") if isinstance(data, dict) else None
    return address if isinstance(address, str) else ""


def seat_address(seat: str, environ: Mapping[str, str], run=subprocess.run) -> str:
    """SEAT's address: `caller_address` as SEAT, with no session's identity."""
    env = {name: value for name, value in environ.items()
           if name not in ("CLAUDE_CODE_SESSION_ID", "EMAIL", "SESSION_SEAT")}
    env["CLAUDE_CODE_AGENT"] = seat
    return caller_address(env, run)


def record_address(session_id: str, environ: Mapping[str, str]) -> str:
    """The `address` in SESSION_ID's own session record, else ""."""
    path = settings.session_dir(session_id, environ) / "settings" / "session.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    address = data.get("address") if isinstance(data, dict) else None
    return address if isinstance(address, str) else ""


def parent_of(typed: str | None, environ: Mapping[str, str], *,
              live_ids: Callable[[], set[str]] | None = None,
              run=subprocess.run) -> tuple[str, str]:
    """(address, source), the first found: TYPED; the live caller's session
    record; `message address` here; else ("", "")."""
    typed = (typed or "").strip()
    if typed:
        return typed, "--parent"
    session_id = environ.get("CLAUDE_CODE_SESSION_ID", "")
    if session_id:
        ids = (live_ids() if live_ids is not None
               else {session.id for session in claude_code.live(dict(environ))})
        if session_id in ids:
            address = record_address(session_id, environ)
            if address:
                return address, "the caller's session"
    address = caller_address(environ, run)
    if address:
        return address, "the caller's address"
    return "", ""


def take_parent(environ: MutableMapping[str, str]) -> str:
    """Pop the handed parent out of ENVIRON, so no vendor inherits it."""
    return environ.pop(PARENT_ENV, "").strip()


def pane_parent(environ: Mapping[str, str]) -> str:
    """The `@parent` of this process's own tmux pane, else ""."""
    pane = environ.get("TMUX_PANE")
    if not environ.get("TMUX") or not pane:
        return ""
    try:
        result = tmux.run(["display-message", "-p", "-t", pane, "#{" + PARENT_OPTION + "}"],
                          env=host_environ(environ), timeout=TMUX_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def own_address(claimed: str | None, session_id: str, environ: Mapping[str, str],
                run=subprocess.run) -> str:
    """This launch's address: the CLAIMED seat's, else its session id's."""
    if claimed is not None:
        return seat_address(claimed, environ, run)
    env = {name: value for name, value in environ.items()
           if name not in ("CLAUDE_CODE_AGENT", "EMAIL", "SESSION_SEAT")}
    env["CLAUDE_CODE_SESSION_ID"] = session_id
    return caller_address(env, run)


def launch_parent(handed: str, environ: Mapping[str, str]) -> str:
    """The parent a launch records: HANDED, else the pane's own, else the one
    the placer would work out.
    SessionEnd clears `@parent`, so a fresh start in a used pane works it out."""
    return handed or pane_parent(environ) or parent_of(None, environ)[0]


def record_launch(session_dir: str, address: str, parent: str) -> str | None:
    """Merge `address` and `parent`, each when there is one, into the
    session's session.json, atomically. Returns the path; None when there is
    nothing to say, or the file there is not a JSON object (left as it is)."""
    said = {name: value for name, value in (("address", address), ("parent", parent))
            if value}
    if not said:
        return None
    path = os.path.join(session_dir, BIRTH_SETTINGS)
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        data = {}
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(json.dumps({**data, **said}, indent=2) + "\n")
    os.replace(tmp, path)
    return path


def mark_pane(address: str, parent: str, environ: Mapping[str, str]) -> None:
    """Set `@address` and `@parent`, each when there is one, on this process's
    own tmux pane. Best effort: any failure is ignored."""
    pane = environ.get("TMUX_PANE")
    if not environ.get("TMUX") or not pane:
        return
    arguments: list[str] = []
    for option, value in ((ADDRESS_OPTION, address), (PARENT_OPTION, parent)):
        if value:
            if arguments:
                arguments.append(tmux.SEPARATOR)
            arguments += ["set-option", "-p", "-t", pane, option, value]
    if not arguments:
        return
    try:
        tmux.run(arguments, env=host_environ(environ), timeout=TMUX_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        pass
