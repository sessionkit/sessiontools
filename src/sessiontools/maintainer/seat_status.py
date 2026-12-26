"""`session maintainer seat-status STORE`: atom's `seat-status` hook.

A store's maintainer seat is `STORE+maintainer`. This asks the live listing,
fresh, whether a session holds that seat now.

Exit 0: it does; one line `SHORT NAME STATE pane PANE`. Exit 1: none does;
one line `no live seat STORE+maintainer`.
While the host's starter is off (`starter.py`), either line ends
`; starter is off`.
"""

from __future__ import annotations

import argparse
import os
import time
from collections.abc import Mapping

from sessiontools import listing, snapshot
from sessiontools.listing import Row
from sessiontools.maintainer import switch

SEAT_SUFFIX = "+maintainer"

EPILOG = """\
Exit 0: STORE's maintainer seat is live (`SHORT NAME STATE pane PANE`).
Exit 1: it is not (`no live seat STORE+maintainer`). Exit 2: a usage error."""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="session maintainer seat-status", epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Whether STORE's maintainer seat (STORE+maintainer) is live now.")
    p.add_argument("store", metavar="STORE", help="the store, e.g. atomkit")
    return p


def seat_of(store: str) -> str:
    """The maintainer seat of STORE."""
    return f"{store}{SEAT_SUFFIX}"


def live_seat(store: str, env: Mapping[str, str] | None = None) -> Row | None:
    """The live row holding STORE's maintainer seat, or None."""
    found = snapshot.rows(want_context=False, fresh=True, env=env)
    held = listing.seats(found, env)  # type: ignore[arg-type]
    want = seat_of(store)
    for row in found:
        if held.get(row.session.id) == want:
            return row
    return None


def main(argv: list[str], env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    a = build_parser().parse_args(argv)
    row = live_seat(a.store, env)
    tail = "" if switch.read(env).on else f"; {switch.SEAT_WORDS}"
    if row is None:
        print(f"no live seat {seat_of(a.store)}{tail}")
        return 1
    d = row.to_dict(time.time())
    print(f"{d['short']} {d['name']} {d['state']} pane {d['tmux_pane'] or '-'}{tail}")
    return 0
