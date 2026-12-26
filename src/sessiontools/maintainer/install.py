"""`session maintainer install [--dry-run]`: link the hook files into atom's
hooks folder, the maintainer's agent folder where the settings reader and
the launcher look for it, and the starter's job into the mail post-new
folder.

The hook files, the agent file and the job ship as package data under
FILES, so a host that installed a wheel has them too. Each row of
`links()` is (LINK, TARGET); `main` works from that table alone. A symlink at LINK whose
`os.readlink` is TARGET is kept; nothing at LINK is to be linked; anything
else is in the way, and install replaces nothing. A TARGET that is not
absolute is read from LINK's folder: it names another row's link.

Exit 0: every row linked or kept. Exit 2: a row is in the way, or a target
is missing (or, for a hook or the job, not executable); nothing is
written, one line each on stderr.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping
from pathlib import Path

#: The package data: `hooks/` holds the files atom runs, `agent/` the
#: maintainer's agent folder, `post-new/` the starter's job.
FILES: Path = Path(__file__).parent / "files"

HOOKS_ENV = "ATOMNOTE_HOOKS"
HOOK_NAMES = ("privileged", "maintainer-changed", "seat-status", "folder-trust")

#: The agent the folder is linked as, and its file's stem.
AGENT = "maintainer"

#: The starter's job file, and its link's name in the mail post-new folder:
#: 60 sorts it after 50-atom-state.
JOB_NAME = "maintainer-start"
JOB_LINK = "60-maintainer-start"

EPILOG = f"""\
The hooks folder: ${HOOKS_ENV} when set, else $XDG_CONFIG_HOME/atomnote/hooks,
else $HOME/.config/atomnote/hooks.
The agent folder: {AGENT} in the agent leaf's config/, which the settings
reader reads; and, when the launcher's agents folder is another folder
($AGENTS_DIR, or an old flat folder), a relative link there to that one.
The job: {JOB_LINK} in ~/.sessionkit/mail/post-new.d/, which runs
session maintainer start after each mail arrival; that starts nothing until
session maintainer starter on.
Exit 0: each link made or kept. Exit 2: something is in the way, a hook
file or the job is missing or not executable, or the agent file is
missing; nothing was written."""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="session maintainer install", epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=("Link sessiontools' hook files into atom's hooks folder, and the "
                     "maintainer's agent folder where session start finds it. Link the "
                     "starter's job into the mail post-new folder, so each mail "
                     "arrival runs session maintainer start; it starts nothing until "
                     "session maintainer starter on."))
    p.add_argument("--dry-run", action="store_true",
                   help="print DONE or TODO for each link, and write nothing")
    return p


def hooks_dir(env: Mapping[str, str] | None = None) -> Path:
    """Where atom looks for hook files, read as atom reads it (atomnote's
    `hooks.folder`): the value stripped, empty after that is unset, and a
    leading `~` is the home. A settings file hands `~/x` over unexpanded;
    read any other way, install links in one folder and atom looks in
    another, finds no `privileged` hook, and lets anyone by."""
    from sessiontools import settings
    env = os.environ if env is None else env
    given = (env.get(HOOKS_ENV) or "").strip()
    if given:
        return Path(settings._expand_tilde(given, env))
    if env.get("XDG_CONFIG_HOME"):
        return Path(env["XDG_CONFIG_HOME"]) / "atomnote" / "hooks"
    return Path(env.get("HOME") or Path.home()) / ".config" / "atomnote" / "hooks"


def hook_rows(env: Mapping[str, str] | None = None) -> list[tuple[Path, Path]]:
    """(LINK, TARGET) rows, one per hook file."""
    folder = hooks_dir(env)
    return [(folder / name, FILES / "hooks" / name) for name in HOOK_NAMES]


def agent_rows(env: Mapping[str, str] | None = None) -> list[tuple[Path, Path]]:
    """(LINK, TARGET) rows for the agent FOLDER, as an agent with a folder of
    its own is kept. The first is in the agent leaf's `config/`, which
    `settings.agent_config` reads, and links to the package's folder. When
    the launcher's agents folder is another folder ($AGENTS_DIR, or an old
    flat folder), a second row links there to the FIRST LINK, by a relative
    path (`../agent/config/maintainer` beside an agent leaf), as the move
    to the agent leaf linked every agent. So one link names the package,
    and one link moves when the package does. The path is worked out from
    the two folders' real paths: a relative link is read from where its
    folder really is."""
    from sessiontools import settings
    from sessiontools.start import agents
    config = settings.agent_root(env) / "config"
    rows = [(config / AGENT, FILES / "agent")]
    launcher = Path(agents.agents_root(env))
    real, there = os.path.realpath(config), os.path.realpath(launcher)
    if there != real:  # by its real path: a folder linked to config/ is config/
        rows.append((launcher / AGENT, Path(os.path.relpath(os.path.join(real, AGENT), there))))
    return rows


def job_rows(env: Mapping[str, str] | None = None) -> list[tuple[Path, Path]]:
    """The (LINK, TARGET) row for the starter's job, in the mail post-new
    folder under ENV's HOME."""
    from sessiontools import settings
    return [(settings.kit_root(env) / "mail" / "post-new.d" / JOB_LINK,
             FILES / "post-new" / JOB_NAME)]


def links(env: Mapping[str, str] | None = None) -> list[tuple[Path, Path]]:
    """(LINK, TARGET) rows: the hooks', the agent folder's, then the job's."""
    return hook_rows(env) + agent_rows(env) + job_rows(env)


def _is_kept(link: Path, target: Path) -> bool:
    return link.is_symlink() and os.readlink(link) == str(target)


def refusals(rows: list[tuple[Path, Path]]) -> list[str]:
    """One line per row that stops the install; empty when none does."""
    out = []
    for link, target in rows:
        if not target.is_absolute():
            pass  # it names another row's link, and that row checks the file
        elif target == FILES / "agent":
            agent_file = target / f"{AGENT}.md"
            if not agent_file.is_file():
                out.append(f"refused: {agent_file} is missing")
        elif not target.is_file():
            out.append(f"refused: {target} is missing")
        elif not os.access(target, os.X_OK):
            out.append(f"refused: {target} is not executable")
        if os.path.lexists(link) and not _is_kept(link, target):
            out.append(f"refused: {link} is there and is not a link to {target}")
    return out


def main(argv: list[str], env: Mapping[str, str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    rows = links(env)
    refused = refusals(rows)
    if refused:
        for line in refused:
            print(line, file=sys.stderr)
        return 2
    if a.dry_run:
        for link, target in rows:
            print(f"{'DONE' if _is_kept(link, target) else 'TODO'} link {link} -> {target}")
        return 0
    for link, target in rows:
        if _is_kept(link, target):
            print(f"kept: {link} -> {target}")
            continue
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target)
        print(f"linked: {link} -> {target}")
    return 0
