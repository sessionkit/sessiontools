"""`session maintainer starter on|off|status`: the host's starter switch.

The job in the mail post-new folder runs the starter on every arrival; it
starts no seat until `on`. The switch is one file (`switch.FILE`, in the
state folder). `on` and `off` are gated as `atom store maintainer on` is: the
caller's seat (`ATOM_SEAT`, else `CLAUDE_CODE_AGENT`) must be privileged;
no seat is the operator's own shell. `on` then checks each part a keyed
start runs, on tmux's global PATH (`parts`), and refuses naming what is
missing. `status` prints the switch, the stores set up here, the PATH a
pane gets and a line for each part.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping

from sessiontools.maintainer import parts, privileged, switch

PROG = "session maintainer starter"

EPILOG = """\
Exit 0: done, already so, or status. Exit 1: the switch file cannot be
written, or status while the switch is on and a part FAILs. Exit 2: the
caller's seat is not privileged, or on found a part that FAILs (nothing
written either way), or a usage error."""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=PROG, epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Turn this host's maintainer starter on or off, or show whether it is on.")
    p.add_argument("word", metavar="WORD", choices=("on", "off", "status"),
                   help="on, off or status")
    return p


def caller_seat(env: Mapping[str, str]) -> str:
    for key in (privileged.SEAT_ENV, "CLAUDE_CODE_AGENT"):
        seat = (env.get(key) or "").strip()
        if seat:
            return seat
    return ""


def refusal(env: Mapping[str, str]) -> str | None:
    seat = caller_seat(env)
    if not seat or privileged.is_privileged(seat, env):
        return None
    return f"refused: {seat} is not privileged here (session operator)"


def turn(on: bool, env: Mapping[str, str]) -> int:
    word = "on" if on else "off"
    why = refusal(env)
    if why:
        print(why, file=sys.stderr)
        return 2
    if on:
        from sessiontools.maintainer import start
        failed = [p for p in parts.check(env, start.stores(env)) if p.state == parts.FAIL]
        if failed:
            for part in failed:
                print(parts.line(part), file=sys.stderr)
            return 2
    sw = switch.read(env)
    if sw.on == on and sw.by is not None:
        print(switch.first_line(sw, already=True))
        return 0
    try:
        sw = switch.write(on, caller_seat(env) or switch.NO_SEAT, env)
    except OSError as e:
        print(f"{PROG} {word}: cannot write {switch.path(env)} ({e})", file=sys.stderr)
        return 1
    print(switch.first_line(sw))
    return 0


def _status(env: Mapping[str, str]) -> tuple[list[str], int]:
    """status's lines and its exit: 1 when the switch is on and a part
    FAILs, else 0."""
    from sessiontools.maintainer import start
    sw = switch.read(env)
    lines = [switch.first_line(sw)]
    names = start.stores(env)
    lines += [f"store  {n}" for n in names] or ["store  none set up here"]
    lines.append(f"pane PATH  {parts.pane_path(env) or '-'}")
    found = parts.check(env, names)
    lines += [parts.line(part) for part in found]
    failed = any(part.state == parts.FAIL for part in found)
    return lines, 1 if sw.on and failed else 0


def status_lines(env: Mapping[str, str]) -> list[str]:
    return _status(env)[0]


def main(argv: list[str], env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    a = build_parser().parse_args(argv)
    if a.word == "status":
        lines, code = _status(env)
        for line in lines:
            print(line)
        return code
    return turn(a.word == "on", env)
