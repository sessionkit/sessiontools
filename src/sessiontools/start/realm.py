"""The realm a placement's tmux server belongs to, and the server's tag.

A seat's server comes from the ACCOUNT, not from whichever server is
ambient: the `session` settings `tmux.realm` (the realm's name, else the
login name) and `tmux.socket` (an `-L` name, or a path for a server shared
between accounts; else "default"). A server carries its realm as the server
option `@realm` (`set-option -s @realm NAME`).

Before placement opens a window, `ready_server` checks the server it will
use: a server another uid owns is refused (a pane there runs as that uid);
a down server is tagged as it boots (`placement.place_pane`'s born
call, with `boot_tag`); an untagged one is tagged now; one tagged for another realm
is refused, and no window is placed.
"""

from __future__ import annotations

import os
import pwd
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

from sessiontools import tmux as _tmux
from sessiontools.start.environment import host_environ
from sessiontools.start.errors import EXIT_USAGE, LaunchError
from sessiontools.start.run import run_tmux

#: The server option a server's realm is kept in.
REALM_OPTION = "@realm"
#: A tag read must never hold a launch up for long.
TAG_TIMEOUT_S = 5

#: The dry run's STATE words, after `realm:    NAME (SOCKET, `.
DOWN = "down: started at launch"
UNTAGGED = "untagged: tagged at launch"


class Realm(NamedTuple):
    """An account's realm: its name and the server its seats are placed on."""

    name: str
    socket: str


def _setting(key: str, environ: Mapping[str, str] | None) -> str | None:
    """The `session` setting `tmux.KEY`, read as `tmux.realm_dir` reads
    it: a non-empty string, else None. A bad file reads as nothing set."""
    from sessiontools import settings
    try:
        merged, _o, _l, _v = settings.merge(settings.sources("session", None, env=environ))
        value = merged.get("tmux", {}).get(key)
    except Exception:  # noqa: BLE001 - a bad file reads as nothing configured
        value = None
    return value if isinstance(value, str) and value else None


def _login() -> str:
    return pwd.getpwuid(os.getuid()).pw_name


def account_realm(environ: Mapping[str, str] | None = None) -> Realm:
    """This account's realm: `tmux.realm`, else the login name; its server
    `tmux.socket`, else "default" (the account's own default server)."""
    return Realm(name=_setting("realm", environ) or _login(),
                 socket=_setting("socket", environ) or "default")


def server_tag(socket: str | None, environ: Mapping[str, str] | None = None) -> str | None:
    """SOCKET's `@realm` (None: the ambient server). None when no server
    answers, "" when one is up with no tag, else the tag. A timeout, or
    stderr it does not know, also reads as None (down), so a slow server
    that is up is treated as down.

    What tmux prints (`show-options -sv @realm`): a down server exits 1
    with `no server running on PATH` (or `error connecting to PATH` for a
    stale file); an up server with the option unset exits 1 with `invalid
    option: @realm`; a tagged one prints the tag and exits 0. Pinned in
    tests/test_placement_realm.py."""
    try:
        result = _tmux.run(["show-options", "-sv", REALM_OPTION], socket,
                           env=host_environ(environ), timeout=TAG_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode == 0:
        return result.stdout.strip()
    if "invalid option" in result.stderr or "unknown option" in result.stderr:
        return ""
    return None


def socket_path(socket: str | None, environ: Mapping[str, str] | None = None) -> str | None:
    """SOCKET's file: a path as given; a name in `$TMUX_TMPDIR or
    /tmp`/tmux-UID/; None, the path in $TMUX before its first comma
    (None outside tmux)."""
    environ = os.environ if environ is None else environ
    if socket is None:
        ambient = environ.get("TMUX", "").split(",", 1)[0]
        return ambient or None
    if "/" in socket:
        return socket
    base = environ.get("TMUX_TMPDIR") or "/tmp"
    return str(Path(base) / f"tmux-{os.getuid()}" / socket)


def socket_owner(socket: str | None, environ: Mapping[str, str] | None = None) -> int | None:
    """The uid that owns SOCKET's file (`socket_path`); None when there is
    no such file."""
    path = socket_path(socket, environ)
    if path is None:
        return None
    try:
        return os.stat(path).st_uid
    except OSError:
        return None


def _user(uid: int) -> str:
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def _shown(socket: str | None, environ: Mapping[str, str] | None) -> str:
    if socket is None:
        return socket_path(None, environ) or "the ambient server"
    return socket


class _Default:
    """The `socket` parameter's default: the realm's own server."""


_REALM_SOCKET = _Default()


def check_server(realm: Realm, environ: Mapping[str, str] | None = None,
                 socket: str | None | _Default = _REALM_SOCKET) -> str | None:
    """What `ready_server` checks, acting on nothing: raises LaunchError
    (EXIT_USAGE) for a server another uid owns or one tagged for another
    realm. Returns the server's tag: None down, "" untagged, else
    REALM.name."""
    socket = realm.socket if isinstance(socket, _Default) else socket
    shown = _shown(socket, environ)
    owner = socket_owner(socket, environ)
    if owner is not None and owner != os.getuid():
        who = _user(owner)
        raise LaunchError(
            f"realm {realm.name}'s server at {shown} runs as {who}, and a pane there "
            f"runs as {who}: start it as {who} (sudo -n -u {who} -i session start ...)",
            code=EXIT_USAGE)
    tag = server_tag(socket, environ)
    if tag and tag != realm.name:
        raise LaunchError(
            f"the server at {shown} is tagged for realm {tag}, not realm {realm.name} "
            f"(this account's): no window was placed", code=EXIT_USAGE)
    return tag


def ready_server(realm: Realm, environ: Mapping[str, str] | None = None,
                 socket: str | None | _Default = _REALM_SOCKET) -> str | None:
    """Make the server placement will use (SOCKET, by default REALM's own;
    None the ambient server) ready for REALM, or refuse (`check_server`).
    Returns the tag the caller sets as it boots a DOWN server
    (REALM.name), else None: an untagged server is tagged here, and a
    server tagged REALM.name needs nothing."""
    socket = realm.socket if isinstance(socket, _Default) else socket
    tag = check_server(realm, environ, socket)
    if tag is None:
        return realm.name
    if tag == "":
        run_tmux(["set-option", "-s", REALM_OPTION, realm.name], environ, socket=socket)
    return None


def dry_run_line(realm: Realm, environ: Mapping[str, str] | None = None,
                 socket: str | None | _Default = _REALM_SOCKET) -> str:
    """The dry run's `realm:` line, after the same checks as a live
    placement (a refusal refuses the dry run): `realm:    NAME (SOCKET,
    STATE)`."""
    socket = realm.socket if isinstance(socket, _Default) else socket
    tag = check_server(realm, environ, socket)
    state = DOWN if tag is None else UNTAGGED if tag == "" else f"tagged {tag}"
    return f"realm:    {realm.name} ({_shown(socket, environ)}, {state})"


__all__ = [
    "DOWN",
    "REALM_OPTION",
    "UNTAGGED",
    "Realm",
    "account_realm",
    "check_server",
    "dry_run_line",
    "ready_server",
    "server_tag",
    "socket_owner",
    "socket_path",
]
