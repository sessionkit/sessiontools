"""`session maintainer folder-trust STORE`: atom's `folder-trust` hook.

Whether Claude Code trusts the folder of STORE's maintainer seat. Every
line goes to stdout; atom reads the first.
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Mapping
from pathlib import Path

from sessiontools.maintainer import changed, trust

PROG = "session maintainer folder-trust"

EPILOG = """\
Exit 0: the folder is trusted (`yes`). Exit 1: it is not (`not yet: the next
start answers the dialog`, or `no: ...` when no start would). Exit 2: STORE has
no record, or no folder, or a record that cannot be read."""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=PROG, epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Whether Claude Code trusts the folder of STORE's maintainer seat.")
    p.add_argument("store", metavar="STORE", help="the store, e.g. atomkit")
    return p


def main(argv: list[str], env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    store = build_parser().parse_args(argv).store
    try:
        record = changed.load_record(store, env)
    except changed.RecordError as e:
        print(f"{store}: its record cannot be read ({e})")
        return 2
    if record is None:
        print(f"{store}: no record here: its maintainer is not on")
        return 2
    repo = Path(record["repo"]) if record.get("repo") else None
    expected = changed.folder_for(store, repo, env)
    folder = Path(record["folder"]) if record.get("folder") else expected
    if not folder.is_dir():
        print(f"{store}: its folder {folder} is not there")
        return 2
    if trust.trusted(folder, env):
        print("yes")
        return 0
    if folder.resolve() == expected.resolve():
        print("not yet: the next start answers the dialog")
    else:
        print(f"no: {folder} is not {expected}, so no start answers its dialog")
    return 1
