"""What a keyed start runs, checked in the environment a new pane gets.

A pane the starter makes (`session start --in-tmux`) takes its PATH from
whoever runs `new-window`, and its other variables from tmux's global
environment (tmux 3.8, measured). So the starter hands `session start`
tmux's global PATH (`pane_path`), and `on` and `status` check each part
a keyed start runs on that PATH: `session`, `claude`, the key tool and
`lamp-check` beside it, `ssh-agent`, `ssh-add`, and a `python3` that
imports `cryptography` (the key tool's `keybirth.py` does).

The pane's environment is the global one with removed names dropped, then
`without_session_identity(host_environ(...))`: the very call key-init's
birth runs under, so a `VIRTUAL_ENV` in tmux is stripped here as there.
Nothing of `sessiontools.start` is imported up here (it loads PyYAML).
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Mapping
from typing import NamedTuple

from sessiontools import tmux
from sessiontools.maintainer import changed

OK = "ok"
FAIL = "FAIL"
SKIP = "skip"

#: Seconds the python3 probe may take.
PROBE_TIMEOUT_S = 10

NO_SERVER = "no tmux server answers here; the starter never starts one"
NOT_ON_PATH = "not on the pane's PATH"
NOT_EXECUTABLE = "not an executable file"
NO_CRYPTOGRAPHY = "cannot import cryptography"


class Part(NamedTuple):
    name: str
    state: str          # OK, FAIL or SKIP
    path: str
    why: str = ""


def pane_env(env: Mapping[str, str]) -> dict[str, str] | None:
    """The environment a new pane's key tool runs in; None when no tmux
    server answers."""
    from sessiontools.start import placement
    from sessiontools.start.environment import host_environ, without_session_identity
    found = placement.global_environment(env)
    if found is None:
        return None
    kept = {name: value for name, value in found.items() if value is not None}
    return without_session_identity(host_environ(kept))


def pane_path(env: Mapping[str, str]) -> str | None:
    """tmux's global PATH, as a pane gets it; None when it cannot be read."""
    pane = pane_env(env)
    return None if pane is None else pane.get("PATH")


def agent_of(store: str, env: Mapping[str, str]) -> str:
    """STORE's record's agent, else the maintainer's."""
    try:
        record = changed.load_record(store, env) or {}
    except changed.RecordError:
        record = {}
    return record.get("agent") or changed.AGENT


def keyed(store: str, env: Mapping[str, str]) -> bool:
    """STORE's agent starts keyed, read as the launch reads it. Any error
    reads True: the parts are checked."""
    try:
        from sessiontools.start import agentfile, agents
        agent = agents.resolve_agent(agent_of(store, env), environ=env)
        return bool(agentfile.load(agent).start.keyed)
    except Exception:  # noqa: BLE001 - unknown is keyed
        return True


def _found(name: str, path: str) -> Part:
    command = shutil.which(name, path=path)
    if command is None:
        return Part(name, FAIL, "", NOT_ON_PATH)
    return Part(name, OK, command)


def _executable(name: str, file: str) -> Part:
    if os.path.isfile(file) and os.access(file, os.X_OK):
        return Part(name, OK, file)
    return Part(name, FAIL, file, NOT_EXECUTABLE)


def _python3(path: str, pane: Mapping[str, str]) -> Part:
    part = _found("python3", path)
    if part.state != OK:
        return part
    try:
        done = subprocess.run([part.path, "-c", "import cryptography"], check=False,
                              capture_output=True, env=dict(pane),
                              stdin=subprocess.DEVNULL, timeout=PROBE_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return part._replace(state=FAIL, why=NO_CRYPTOGRAPHY)
    return part if done.returncode == 0 else part._replace(state=FAIL, why=NO_CRYPTOGRAPHY)


def check(env: Mapping[str, str], stores: list[str]) -> list[Part]:
    """Each part a keyed start runs, on the pane's PATH, in order. No tmux
    server: that one FAIL, and nothing else is checked. The key parts run
    when no store is set up, or any store's agent is keyed."""
    pane = pane_env(env)
    if pane is None:
        return [Part("tmux", FAIL, "", NO_SERVER)]
    path = pane.get("PATH") or ""
    out = [Part("tmux", OK, tmux.TMUX_BIN), _found("session", path), _found("claude", path)]
    any_keyed = not stores
    for store in stores:
        if keyed(store, env):
            any_keyed = True
        else:
            out.append(Part("keys", SKIP, "",
                            f"{store}'s agent {agent_of(store, env)} is not keyed"))
    if not any_keyed:
        return out
    from sessiontools.start import identity
    key_init = identity.key_init_path(pane)
    out += [_executable("session-key-init", key_init),
            _executable("lamp-check", os.path.join(os.path.dirname(key_init), "lamp-check")),
            _found("ssh-agent", path),
            _found("ssh-add", path),
            _python3(path, pane)]
    return out


def line(part: Part) -> str:
    """One part as status prints it."""
    if part.state == SKIP:
        return f"skip  {part.name}: {part.why}"
    if part.state == FAIL:
        return f"FAIL  {part.name}  {part.path or '-'}: {part.why}"
    tail = " (imports cryptography)" if part.name == "python3" else ""
    return f"ok    {part.name}  {part.path}{tail}"
