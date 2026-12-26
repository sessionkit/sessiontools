"""A seat for a role: what `--seat S` gives a hand launch, beside its claim.

A role seat (`project+role`: a store's maintainer, say) is started by
hand or by a job, never by a spawner that names it with claude's `-n`. So
nothing has told the session who it is, and `--seat` does:

    SESSION_SEAT=S          to the context generators and the launch script
    EMAIL=S@HOST            when S holds a plus: the address sessionmail
                            takes as the seat's own (a plus address only)
    GIT_CONFIG_GLOBAL=FILE  when S holds a plus and the agent file names no
                            GIT_CONFIG_GLOBAL of its own: `<session
                            dir>/gitconfig`, which includes the user's
                            global config and sets `[user]` to the seat

and `--subscribe BOX` sets `SESSIONMAIL_SUBSCRIBE` to the agent file's
own value (`environment: variables:`) with the boxes added, before the
birth step copies it into the session's settings. With the flag the list
is exactly that: a value the launcher's environment handed down, or one a
sourced file set, is replaced, so the dry run prints what the session
will hear.

A HAND LAUNCH ONLY (`is_hand`): no claude `-n`/`--name` in the
passthrough, the rule the claim follows (`holders`). A spawner (`tm kick`)
passes `--seat` with `-n` on every launch, and sets its seats' address and
git identity itself; taskmaster reads SESSION_SEAT ahead of the address it
hands down, so exporting it there would rename every kicked seat.
`--subscribe` is not scoped: it is its own flag, and says what it does.

WHO WINS. `SESSION_SEAT`, `EMAIL` and the subscription line come AFTER the
agent file's declared environment: the command line beats the file, and
the boxes join the file's own list. `GIT_CONFIG_GLOBAL` comes
BEFORE it, and is not written at all when the agent file's `variables:`
names one: an agent that keeps its own git config keeps it.

THE COMMITTER. A config file, not GIT_COMMITTER_*: an env committer is
overridden with the human's unless the store opted in (`policy`). So a
hand launch with a plus seat commits as its seat whatever the store's
`commit_as` says: whoever typed `--seat` named the committer. `policy`
parses no store file, and a hand launch carries no verdict of kick's.

Nothing here writes: `gitconfig_file` plans the file, `run.write_files`
writes it, 0600, before the exec, and a dry run names it and writes none.
"""

from __future__ import annotations

import os
import re
import shlex
from collections.abc import Callable, Iterable, Mapping
from typing import NamedTuple

from sessiontools import operator as _operator
from sessiontools.start import holders
from sessiontools.start.context import PlannedFile
from sessiontools.start.errors import EXIT_USAGE, LaunchError

SEAT_ENV = "SESSION_SEAT"
ADDRESS_ENV = "EMAIL"
SUBSCRIBE_ENV = "SESSIONMAIL_SUBSCRIBE"
GIT_CONFIG_ENV = "GIT_CONFIG_GLOBAL"

#: The file under the session dir that carries a plus seat's git identity.
GITCONFIG_FILE = "gitconfig"

#: A seat that holds a plus: a base, RFC 5233's first `+`, an extension, and
#: nothing an address or a config value would need quoted. Anything else
#: (`s1`, a seat with a space or an `@`) is a seat with no address.
PLUS_SEAT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\+[A-Za-z0-9._+-]+")

#: What a `--subscribe` box may not carry: the list is comma-joined, and
#: the birth step splits it on commas and white space
#: (`settings.read_env_value`), as it splits the agent file's own value.
BAD_BOX = re.compile(r"[,\s]")
LIST_SPLIT = re.compile(r"[,\s]+")


class Role(NamedTuple):
    """What one launch declares for its seat; every field empty for a launch
    that declares nothing (no `--seat`, or a spawner's `-n` launch)."""

    seat: str | None = None          # SESSION_SEAT
    address: str | None = None       # EMAIL: a plus seat's S@HOST
    gitconfig: str | None = None     # GIT_CONFIG_GLOBAL: the file's path
    #: SESSIONMAIL_SUBSCRIBE, whole: the agent file's own list, then
    #: `--subscribe`'s boxes, each name once. Empty: the flag was not given.
    subscribe: tuple[str, ...] = ()


def is_hand(cli_args: Iterable[str]) -> bool:
    """A hand launch: the vendor passthrough carries no `-n`/`--name`."""
    return not holders.names_the_seat(cli_args)


def claim_key(agent: str, seat: str | None) -> str:
    """The name a hand launch's claim is kept under: SEAT when the launch
    names one (`holders/S.json`: two starts for one seat give one holder,
    and two seats of one agent type hold nothing of each other's), else
    AGENT, as before. The caller has already ruled out a `-n` launch."""
    return seat or agent


def holds_plus(seat: str | None) -> bool:
    return bool(seat) and PLUS_SEAT.fullmatch(seat) is not None


def address_of(seat: str | None, environ: Mapping[str, str],
               resolve_hostname: Callable[[], str] | None = None) -> str | None:
    """`S@HOST` for a plus seat, HOST this host's short name as the mail
    drop reads it (`operator.short_host`); None for a seat with no plus,
    or a host with no name to give."""
    if not holds_plus(seat):
        return None
    host = _operator.short_host(environ, resolve_hostname)
    return f"{seat}@{host}" if host else None


def check_boxes(boxes: Iterable[str] | None) -> tuple[str, ...]:
    """`--subscribe`'s boxes, each once, in the order typed. An empty one,
    or one with a comma or white space, is refused (exit 2): the variable
    is one comma-joined list."""
    out: list[str] = []
    for box in boxes or ():
        if not box or BAD_BOX.search(box):
            raise LaunchError(
                f"--subscribe {box!r}: a box is one name, with no comma and no "
                "space (give the flag once a box)", code=EXIT_USAGE)
        if box not in out:
            out.append(box)
    return tuple(out)


def role_for(seat: str | None, cli_args: Iterable[str], subscribe: Iterable[str] | None,
             declared: Mapping[str, str], session_dir: str | None,
             environ: Mapping[str, str],
             resolve_hostname: Callable[[], str] | None = None) -> Role:
    """The Role of one fresh launch. SEAT is `--seat`, DECLARED the agent
    file's `environment: variables:`, SESSION_DIR where the launch's own
    files go (None: no gitconfig can be planned)."""
    boxes = check_boxes(subscribe)
    if boxes:
        own = [name for name in LIST_SPLIT.split(declared.get(SUBSCRIBE_ENV) or "") if name]
        boxes = tuple(dict.fromkeys([*own, *boxes]))
    if not seat or not is_hand(cli_args):
        return Role(subscribe=boxes)
    address = address_of(seat, environ, resolve_hostname)
    gitconfig = None
    if address and session_dir and GIT_CONFIG_ENV not in declared:
        gitconfig = os.path.join(session_dir, GITCONFIG_FILE)
    return Role(seat=seat, address=address, gitconfig=gitconfig, subscribe=boxes)


def generator_env(role: Role) -> dict[str, str]:
    """What a context generator sees of the seat: it runs before the
    session, as the session it will be."""
    env: dict[str, str] = {}
    if role.seat:
        env[SEAT_ENV] = role.seat
    if role.address:
        env[ADDRESS_ENV] = role.address
    return env


def user_config_paths(environ: Mapping[str, str]) -> tuple[str, str]:
    """The two files git reads as the user's global config when
    GIT_CONFIG_GLOBAL is unset, in git's order (the later wins): the XDG
    one, then `~/.gitconfig`. git expands a leading `~/` in an include."""
    xdg = (environ.get("XDG_CONFIG_HOME") or "").strip()
    first = os.path.join(xdg, "git", "config") if xdg else "~/.config/git/config"
    return first, "~/.gitconfig"


def gitconfig_text(role: Role, environ: Mapping[str, str]) -> str:
    """The seat's git config: the user's own, included (a missing file is
    skipped by git), then `[user]` last, so the seat's name and address
    win. PLUS_SEAT keeps every value free of anything git would unquote."""
    lines = [f"# session start: git identity of the seat {role.seat} (generated; do not edit)",
             "[include]"]
    lines += [f"\tpath = {path}" for path in user_config_paths(environ)]
    lines += ["[user]", f"\tname = {role.seat}", f"\temail = {role.address}"]
    return "\n".join(lines) + "\n"


def gitconfig_file(role: Role, environ: Mapping[str, str],
                   dry_run: bool) -> PlannedFile | None:
    """The file a live launch writes for ROLE's git identity, or None (no
    gitconfig planned, or a dry run, which writes nothing)."""
    if role.gitconfig is None or dry_run:
        return None
    return PlannedFile(role.gitconfig, gitconfig_text(role, environ))


def render_before_prelude(role: Role) -> str:
    """The script lines that go BEFORE the declared environment: the git
    config, which an agent's own declaration may still replace. '' for
    none; no trailing newline."""
    if role.gitconfig is None:
        return ""
    return "\n".join([
        f"# the seat's git identity (--seat {role.seat}): the user's config, then [user]",
        f"export {GIT_CONFIG_ENV}={shlex.quote(role.gitconfig)}",
    ])


def render_after_prelude(role: Role) -> str:
    """The script lines that go AFTER the declared environment and before
    the birth step: who the seat is (the flag beats the agent file), then
    the list the session subscribes to, whole. '' for none; else
    newline-ended, as the other preludes are."""
    lines: list[str] = []
    if role.seat:
        lines.append(f"# the seat this launch takes (--seat {role.seat})")
        lines.append(f"export {SEAT_ENV}={shlex.quote(role.seat)}")
        if role.address:
            lines.append(f"export {ADDRESS_ENV}={shlex.quote(role.address)}")
    if role.subscribe:
        lines.append("# --subscribe: the agent file's own list with the boxes added, "
                     "for the birth step")
        lines.append(f"export {SUBSCRIBE_ENV}={shlex.quote(','.join(role.subscribe))}")
    return "\n".join(lines) + "\n" if lines else ""


__all__ = [
    "ADDRESS_ENV",
    "GITCONFIG_FILE",
    "GIT_CONFIG_ENV",
    "SEAT_ENV",
    "SUBSCRIBE_ENV",
    "Role",
    "address_of",
    "check_boxes",
    "claim_key",
    "generator_env",
    "gitconfig_file",
    "gitconfig_text",
    "holds_plus",
    "is_hand",
    "render_after_prelude",
    "render_before_prelude",
    "role_for",
    "user_config_paths",
]
