"""`session maintainer wake`: the maintainer agent file's generator.

`session start` runs it before the vendor starts, so its stdout rides the
seat's system prompt. It reads the seat's four times down the settings
cascade (`session settings`), exports them in TIMES_ENV as `key=value`
pairs split by spaces, and runs `atom store maintainer wake`, which prints them
under Who beside the seat's letter and asks. The pane does not take the
caller's environment, so this is the road the times take to atom.

A seat with no times still needs its letter and its asks: whatever the
settings say, atom is run. Exit: atom's own; 127 when there is no atom on
PATH.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from collections.abc import Mapping

from sessiontools import claude_code, role_settings, settings

PROG = "session maintainer wake"

#: The variable `atom store maintainer wake` reads the times from.
TIMES_ENV = "ATOMNOTE_MAINTAINER_TIMES"

#: The four times, (block, key), in the order the line gives them.
KEYS: tuple[tuple[str, str], ...] = (
    (role_settings.MAINTAINER, role_settings.ANSWER_MIN),
    (role_settings.MAINTAINER, role_settings.START_MIN),
    (role_settings.IDLE, role_settings.NUDGE_MIN),
    (role_settings.IDLE, role_settings.CLOSE_MIN),
)


def build_parser() -> argparse.ArgumentParser:
    return argparse.ArgumentParser(
        prog=PROG,
        description=("Read this seat's four times with the settings cascade, export them "
                     f"in ${TIMES_ENV}, and run `atom store maintainer wake`."),
        epilog="Exit: atom's own; 127 when there is no atom on PATH.")


def _word(env: Mapping[str, str], name: str) -> str | None:
    return (env.get(name) or "").strip() or None


def times(env: Mapping[str, str] | None = None) -> list[tuple[str, int]]:
    """(dotted key, minutes) for each of KEYS the seat's settings set to a
    whole number above zero, in KEYS' order. The session, agent and seat
    are the ones `session start` gives a generator. Catches nothing."""
    env = os.environ if env is None else env
    sid = claude_code.session_id(dict(env))
    values = settings.resolve(role_settings.TOOL, sid, _word(env, "CLAUDE_CODE_AGENT"),
                              _word(env, "SESSION_SEAT"), env).values
    out = []
    for block, key in KEYS:
        section = values.get(block)
        value = section.get(key) if isinstance(section, dict) else None
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            out.append((role_settings.dotted(block, key), value))
    return out


def line(pairs: list[tuple[str, int]]) -> str:
    """`maintainer.answer_min=10 maintainer.start_min=3 ...`."""
    return " ".join(f"{key}={value}" for key, value in pairs)


def run_atom(args: list[str], env: Mapping[str, str]) -> int:
    """Run `atom ARGS` with ENV as its whole environment; its exit, or 127
    when PATH holds no atom. The one place atom is run."""
    atom = shutil.which("atom", path=env.get("PATH") or "")  # ENV's PATH, never the caller's
    if atom is None:
        print(f"{PROG}: no atom on PATH", file=sys.stderr)
        return 127
    return subprocess.run([atom, *args], env=dict(env), stdin=subprocess.DEVNULL,
                          check=False).returncode


def main(argv: list[str], env: Mapping[str, str] | None = None) -> int:
    build_parser().parse_args(argv)
    env = os.environ if env is None else env
    try:
        pairs = times(env)
    except (settings.SettingsError, OSError) as e:
        why = "; ".join(str(e).splitlines())
        print(f"{PROG}: the seat's times could not be read: {why}", file=sys.stderr)
        pairs = []
    child = dict(env)
    if pairs:
        child[TIMES_ENV] = line(pairs)
    sys.stdout.flush()
    sys.stderr.flush()
    return run_atom(["store", "maintainer", "wake"], child)
