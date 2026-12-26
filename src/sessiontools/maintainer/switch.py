"""The starter's switch: one file in the state folder, `maintainer-switch.json`,
`{"on": bool, "by": SEAT, "at": ISO TIME}`. A host's starter starts no seat
until `session maintainer starter on` writes it. `read` never raises and never
reads as on a file that is missing or is not the switch. This module imports
nothing of `start`, so `seat_status` stays light.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from sessiontools import snapshot

FILE = "maintainer-switch.json"
NO_SEAT = "a caller with no seat"
SEAT_WORDS = "starter is off"
OFF_LINE = "starter is off here: nothing starts (session maintainer starter on turns it on)"


class Switch(NamedTuple):
    on: bool
    by: str | None
    at: str | None
    why: str = ""


def path(env: Mapping[str, str]) -> Path:
    return snapshot.state_dir(env) / FILE


def read(env: Mapping[str, str]) -> Switch:
    """The switch as written; off when missing or unreadable. Never raises."""
    p = path(env)
    try:
        if not os.path.lexists(p):
            return Switch(False, None, None, "never turned on here")
        data = json.loads(p.read_text())
        if not (isinstance(data, dict) and isinstance(data.get("on"), bool)
                and isinstance(data.get("by"), str) and isinstance(data.get("at"), str)):
            raise TypeError("not the switch")
        return Switch(data["on"], data["by"], data["at"])
    except Exception as e:  # noqa: BLE001 - read never raises
        return Switch(False, None, None,
                      f"its file {p} cannot be read ({e}); "
                      "session maintainer starter on or off writes it again")


def write(on: bool, by: str, env: Mapping[str, str], at: str | None = None) -> Switch:
    from sessiontools.maintainer import changed
    at = at or datetime.now().astimezone().isoformat(timespec="seconds")
    changed._write_atomic(path(env), json.dumps({"on": on, "by": by, "at": at}) + "\n")
    return Switch(on, by, at)


def first_line(sw: Switch, already: bool = False) -> str:
    state = "on" if sw.on else "off"
    if already:
        state += " (already)"
    if sw.by is None:
        return f"starter off  {sw.why}"
    return f"starter {state}  by {sw.by} at {sw.at}"
