"""`session maintainer SUB ...`: the group. Each sub-verb is a row of SUBS,
its parser's reference; `main` dispatches through that table and nothing
else, so a later sub-verb is one row here and its own module.

No word, `-h` or `--help`: the usage on stdout, exit 0. An unknown word:
one line and the usage on stderr, exit 2.
"""

from __future__ import annotations

import importlib
import os
import sys
from collections.abc import Mapping

from sessiontools.verbs import Group

#: Sub-verb -> its parser's `"module:build_parser"` reference. The module
#: beside the parser holds the sub-verb's `main(argv, env)`.
SUBS: dict[str, str] = {
    "privileged": "sessiontools.maintainer.privileged:build_parser",
    "changed": "sessiontools.maintainer.changed:build_parser",
    "seat-status": "sessiontools.maintainer.seat_status:build_parser",
    "folder-trust": "sessiontools.maintainer.folder_trust:build_parser",
    "install": "sessiontools.maintainer.install:build_parser",
    "wake": "sessiontools.maintainer.wake:build_parser",
    "start": "sessiontools.maintainer.start:build_parser",
    "starter": "sessiontools.maintainer.starter:build_parser",
}

GROUP = Group(subs=SUBS)

PROG = "session maintainer"


def usage() -> str:
    return (f"Usage: {PROG} <{' | '.join(SUBS)}> [args...]\n\n"
            "sessionkit's side of a store's maintainer seat: the verbs atom's hook\n"
            "files run, the install that links those files and the agent file, the\n"
            "agent file's wake, the starter, and its switch. Run `session maintainer SUB --help`\n"
            "for that sub-verb.\n")


def main(argv: list[str], env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    word = argv[0] if argv else ""
    if word in ("", "-h", "--help"):
        sys.stdout.write(usage())
        return 0
    ref = SUBS.get(word)
    if ref is None:
        print(f"{PROG}: unknown subcommand {word!r}", file=sys.stderr)
        sys.stderr.write(usage())
        return 2
    module = importlib.import_module(ref.partition(":")[0])
    return module.main(argv[1:], env)
