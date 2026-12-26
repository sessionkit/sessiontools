"""`session maintainer privileged`: atom's `privileged` hook.

atom asks it before `atom store maintainer on` and before it sets a privileged
field: yes means the caller may. It runs the hook file with stdin from
/dev/null and `ATOM_SEAT`, the caller's seat, in its environment. The seat
is privileged when `session operator` lists it; `SEAT` and `SEAT@HOST` are
one seat when HOST names this host. No seat at all is the operator's own
shell: a guard rail, not a wall, since every seat runs as the same user.

Exit 0: privileged, or no seat. Exit 1: not privileged. One line on stdout
either way.
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Mapping

from sessiontools import operator

SEAT_ENV = "ATOM_SEAT"

EPILOG = f"""\
Reads ${SEAT_ENV}, which atom sets when it runs the hook file.
Exit 0: privileged (`privileged: SEAT`), or no seat (`privileged: no seat`).
Exit 1: not privileged (`not privileged: SEAT`). Exit 2: a usage error."""


def build_parser() -> argparse.ArgumentParser:
    """`session maintainer privileged`'s parser. atom passes the hook's own
    argv through; none of it is read."""
    p = argparse.ArgumentParser(
        prog="session maintainer privileged", epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=f"Exit 0 when ${SEAT_ENV} is a privileged seat, or empty; else 1.")
    p.add_argument("args", nargs="*", metavar="ARG", help="atom's hook arguments; ignored")
    return p


def _here(name: str, host: str) -> str:
    """NAME without its `@HOST` when HOST names this host; else as given."""
    local, at, domain = name.partition("@")
    if at and local and operator.is_this_host(domain, host):
        return local
    return name


def is_privileged(seat: str, env: Mapping[str, str]) -> bool:
    """SEAT is listed as privileged. `SEAT` and `SEAT@HOST` are one seat
    when HOST names this host, in the list and in SEAT alike: atom gives
    the bare seat, and the list may hold the operator's address.

    HOST is tested against the SHORT host, so the short name and a
    tailnet name under it both name this host. `host_part` is the FQDN
    where there is one, and the short name is not a name under that."""
    host = operator.short_host(env)
    want = _here(seat.strip(), host).casefold()
    return any(_here(member.strip(), host).casefold() == want
               for member in operator.read_operator(env).privileged)


def main(argv: list[str], env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    build_parser().parse_args(argv)
    seat = (env.get(SEAT_ENV) or "").strip()
    if not seat:
        print("privileged: no seat")
        return 0
    if is_privileged(seat, env):
        print(f"privileged: {seat}")
        return 0
    print(f"not privileged: {seat}")
    return 1
