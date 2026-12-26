"""The pane's line: a tmux placement runs the ENTERED line again.

    session start --in-tmux pip review the auth
        the window runs:   session start --first-message-file F
                               --first-message-file-over 0 pip
        F holds:           review the auth          (0600, in a 0700 dir)

A placed window runs `session start` again, in place, with the placement
flags taken off: no launch script frozen to disk, so a `respawn-pane -k`
starts a fresh seat from the line. Three things live here:

- `pane_argv`: the entered argv less `--in-tmux`, `--tmux-target[=]V`,
  `--switch`, `--no-switch`, `--parent` and `--wait`, which `parse_args` would refuse
  (or act on) in a pane. Only the launcher-flag prefix and the message words after the
  agent are touched; vendor passthrough never is.
- THE FIRST-MESSAGE FILE (ruling 7): `ps` is world-readable and a
  `pane_start_command` lives as long as its pane, so bare first-message
  words never ride the pane's line. The outer launcher writes them to
  `<state root>/launches/<token>/first-message.md` and the line carries the
  hidden `--first-message-file PATH` plus `--first-message-file-over 0`
  (the vendor's half: a pointer, never the text). The pane never deletes
  it, so a respawn reads it again; a missing file refuses loudly.
- THE INHERIT FILE: the pane's own `session start` resolves the agent
  file's `environment: inherit:` names, and in a pane its environment is
  the tmux server's, not the caller's. So the outer launcher writes the
  value of each inherit name its OWN environment holds to
  `<state root>/launches/<token>/inherit.json` (0600, a JSON object; `{}`
  when it holds none), and the line carries the hidden `--inherit-file
  PATH`. The pane reads its inherit values from that file and nowhere else
  (`plan.inherited_for`). Never `tmux -e NAME=VALUE`: tmux's argv is in
  `ps`. The pane never deletes it either, so a respawn reads it again.
- THE HAND-OFF: the outer launcher passes the line as typed and the
  directory it was typed in through the new window's environment
  (`ENTERED_ENV`, `ENTERED_DIR_ENV`), so the pane's launch record keeps
  what the human entered. The pane pops both at entry, so its vendor never
  inherits them, and trusts them only when they derive its own argv
  (`take_handoff`). A respawn has none (tmux drops `-e` on `respawn-pane
  -k`) and records its own line.

A token dir is live while some pane on some live tmux server has a start
command that names it. A placed start removes the others once they are
old (`sweep_launches`); when that cannot be known, it keeps them all.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shlex
import stat
import time
from collections.abc import Mapping, MutableMapping

from sessiontools import settings as _settings
from sessiontools import tmux as _tmux
from sessiontools.start.errors import EXIT_USAGE, LaunchError
from sessiontools.start.vendor import split_rest

#: The hand-off: the line as entered, and the directory it was entered from.
#: Internal plumbing between one launcher and the pane it places.
ENTERED_ENV = "SESSION_START_ENTERED"
ENTERED_DIR_ENV = "SESSION_START_ENTERED_DIR"

#: Taken off the launcher prefix: a pane is already placed. `--switch`,
#: `--no-switch` and `--wait` go too: without a placement `parse_args`
#: refuses them, and the outer launcher is the one that waits.
PLACEMENT_FLAGS = frozenset({"--in-tmux", "--switch", "--no-switch", "--wait",
                             "--trust"})
PLACEMENT_VALUE_FLAGS = frozenset({"--tmux-target", "--project", "--parent"})

MESSAGE_FILE_FLAG = "--first-message-file"
MESSAGE_LIMIT_FLAG = "--first-message-file-over"
LAUNCHES = "launches"
MESSAGE_FILE = "first-message.md"
INHERIT_FILE_FLAG = "--inherit-file"
INHERIT_FILE = "inherit.json"
#: A token dir younger than this is never swept: its pane may not be up yet.
SWEEP_AGE_SECONDS = 3600


def new_token() -> str:
    """One placement's token: its launches/ dir and its temporary window name."""
    return secrets.token_hex(8)


def temp_window_name(token: str) -> str:
    return f"ssp-{token}"


def _value_options() -> frozenset[str]:
    """The launcher's options that take a value, read off the parser."""
    from sessiontools.start.args import build_parser
    return frozenset(option for action in build_parser()._actions
                     if action.option_strings and action.nargs != 0
                     for option in action.option_strings)


def split_prefix(argv: list[str]) -> tuple[list[str], list[str]]:
    """argv -> (the launcher-flag prefix, the agent and everything after it).
    Launcher flags go before the agent name (the position trap), so the
    prefix ends at the first token that is neither an option nor an
    option's value."""
    takes_value = _value_options()
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--":
            return list(argv[:index + 1]), list(argv[index + 1:])
        if not token.startswith("-") or token == "-":
            break
        if token in takes_value:
            index += 2
        else:
            index += 1
    return list(argv[:index]), list(argv[index:])


def message_words(argv: list[str]) -> list[str]:
    """The bare first-message words the entered argv carries."""
    _prefix, tail = split_prefix(argv)
    return split_rest(tail[1:])[0] if tail else []


def message_text(words: list[str]) -> str:
    """The message a launch makes of its words (`plan.assemble`'s own join)."""
    return " ".join(words)


def pane_argv(argv: list[str], message_file: str | None,
              inherit_file: str | None = None) -> list[str]:
    """The argv a placed pane runs: ARGV less the placement flags, and with
    any bare first-message words replaced by `--first-message-file
    MESSAGE_FILE --first-message-file-over 0` in the launcher prefix (a typed
    `--first-message-file-over` is replaced, not doubled). With no words,
    MESSAGE_FILE is not used. With INHERIT_FILE, `--inherit-file
    INHERIT_FILE` joins the prefix, replacing any the line already carries;
    without it, a carried one stays. Pure."""
    prefix, tail = split_prefix(argv)
    kept: list[str] = []
    words = message_words(argv)
    index = 0
    while index < len(prefix):
        token = prefix[index]
        name = token.split("=", 1)[0]
        if token in PLACEMENT_FLAGS:
            index += 1
            continue
        if (name in PLACEMENT_VALUE_FLAGS or (words and name == MESSAGE_LIMIT_FLAG)
                or (inherit_file is not None and name == INHERIT_FILE_FLAG)):
            index += 1 if "=" in token else 2
            continue
        kept.append(token)
        index += 1
    separator = kept[-1:] == ["--"]
    head = kept[:-1] if separator else kept
    carried = [INHERIT_FILE_FLAG, inherit_file] if inherit_file is not None else []
    if not words:
        return head + carried + (["--"] if separator else []) + tail
    if message_file is None:
        raise ValueError("bare first-message words need a message file")
    moved = [MESSAGE_FILE_FLAG, message_file, MESSAGE_LIMIT_FLAG, "0"]
    return (head + carried + moved + (["--"] if separator else []) + tail[:1]
            + tail[1 + len(words):])


def pane_line(argv: list[str]) -> str:
    """The shell line a pane runs for ARGV (`pane_argv`'s result)."""
    return shlex.join(["session", "start", *argv])


# ---------- the first-message file ----------------------------------------------------------

def launches_root(environ=None) -> str:
    return os.path.join(str(_settings.state_root(environ)), LAUNCHES)


def message_file_path(token: str, environ=None) -> str:
    """Where TOKEN's message file lives; a dry run shows this path."""
    return os.path.join(launches_root(environ), token, MESSAGE_FILE)


def inherit_file_path(token: str, environ=None) -> str:
    """Where TOKEN's inherit file lives; a dry run shows this path."""
    return os.path.join(launches_root(environ), token, INHERIT_FILE)


def _token_dir(token: str, environ=None) -> str:
    """`<state root>/launches/<token>/`, 0700: made by the first file a
    placement writes there, joined by the second (a dir we own, never a
    symlink)."""
    root = launches_root(environ)
    os.makedirs(os.path.dirname(root), mode=0o700, exist_ok=True)
    _settings.ensure_private_dir(root)
    directory = os.path.join(root, token)
    try:
        os.mkdir(directory, 0o700)
    except FileExistsError:
        info = os.lstat(directory)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            raise
    os.chmod(directory, 0o700)
    return directory


def _write_private(token: str, name: str, text: str, environ=None) -> str:
    """TEXT into the token dir's NAME: 0600, O_EXCL, never through a link."""
    path = os.path.join(_token_dir(token, environ), name)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def write_message_file(text: str, token: str, environ=None) -> str:
    """TEXT into `<state root>/launches/<token>/first-message.md`: the dir
    0700, the file 0600 and O_EXCL. Returns its path."""
    return _write_private(token, MESSAGE_FILE, text, environ)


def write_inherit_file(values: Mapping[str, str], token: str, environ=None) -> str:
    """VALUES ({name: value}, each inherit name the outer launcher's own
    environment holds; `{}` for none) into `<state root>/launches/<token>/
    inherit.json`, beside the message file and as private. Returns its
    path. No value is ever printed."""
    return _write_private(token, INHERIT_FILE, json.dumps(dict(values), sort_keys=True),
                          environ)


def discard_launch_files(paths) -> None:
    """Before the handover only: each file in PATHS (None skipped) and then
    its token dir go (the pane never ran, so nothing will read them)."""
    paths = [path for path in paths if path]
    for path in paths:
        try:
            os.unlink(path)
        except OSError:
            pass
    for directory in dict.fromkeys(os.path.dirname(path) for path in paths):
        try:
            os.rmdir(directory)
        except OSError:
            pass


def discard_message_file(path: str | None) -> None:
    """Before the handover only: the file and its token dir go (the pane
    never ran, so nothing will read them)."""
    discard_launch_files((path,))


def _read_private(path: str, flag: str, gone: str) -> str:
    """PATH read whole, or a refusal (exit 2) naming FLAG that says why:
    missing (GONE says what that costs), not a regular file (a symlink
    included), not owned by this user, or open to group or other."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        raise LaunchError(f"{flag} {path}: no such file -- {gone}, so this launch is "
                          "refused rather than started without it",
                          code=EXIT_USAGE) from None
    except OSError as error:
        raise LaunchError(f"{flag} {path}: cannot be read "
                          f"({error.strerror or error})", code=EXIT_USAGE) from None
    if not stat.S_ISREG(info.st_mode):
        raise LaunchError(f"{flag} {path}: not a regular file", code=EXIT_USAGE)
    if info.st_uid != os.getuid():
        raise LaunchError(f"{flag} {path}: not ours (owned by uid "
                          f"{info.st_uid})", code=EXIT_USAGE)
    if stat.S_IMODE(info.st_mode) & 0o077:
        raise LaunchError(f"{flag} {path}: readable or writable by group or "
                          f"other (mode {stat.S_IMODE(info.st_mode):04o}); it must be 0600",
                          code=EXIT_USAGE)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, encoding="utf-8") as handle:
            return handle.read()
    except (OSError, UnicodeDecodeError) as error:
        raise LaunchError(f"{flag} {path}: cannot be read ({error})",
                          code=EXIT_USAGE) from None


def read_message_file(path: str) -> str:
    """The first message, read whole from PATH, or a refusal (exit 2) that
    says why: missing, not a regular file (a symlink included), not owned by
    this user, or open to group or other. Never a fallback."""
    return _read_private(path, MESSAGE_FILE_FLAG, "the first message is gone")


def read_inherit_file(path: str) -> dict[str, str]:
    """The inherit values from PATH, {name: value}, or a refusal (exit 2):
    `read_message_file`'s four, or not a JSON object of strings. Never a
    fallback to the pane's own environment: a token seat with no token
    would start "Not logged in". No value is ever in a message."""
    text = _read_private(path, INHERIT_FILE_FLAG, "the inherit values are gone")
    try:
        values = json.loads(text)
    except ValueError:
        values = None
    if not isinstance(values, dict) or not all(
            isinstance(name, str) and isinstance(value, str)
            for name, value in values.items()):
        raise LaunchError(f"{INHERIT_FILE_FLAG} {path}: not a JSON object of "
                          "names to string values", code=EXIT_USAGE)
    return values


def sweep_launches(environ=None, *, now: float | None = None) -> list[str]:
    """Remove each old token dir that no live pane's start command names,
    and return the removed dirs. Old: our own real dir, named as a token,
    untouched for over SWEEP_AGE_SECONDS. With none old, tmux is not asked.
    Unknown is keep, a dir holding any other file stays, and nothing is
    ever raised."""
    removed: list[str] = []
    ours = (MESSAGE_FILE, INHERIT_FILE)
    try:
        root = launches_root(environ)
        before = (time.time() if now is None else now) - SWEEP_AGE_SECONDS
        old = []
        for name in os.listdir(root):
            if not re.fullmatch(r"[0-9a-f]{16}", name):
                continue
            path = os.path.join(root, name)
            try:
                info = os.lstat(path)
            except OSError:
                continue
            if (stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
                    and info.st_mtime < before):
                old.append(path)
        if not old:
            return removed
        commands = _tmux.start_commands(environ)
        if commands is None:
            return removed
        for path in old:
            if any(path + "/" in command for command in commands):
                continue
            try:
                if not set(os.listdir(path)) <= set(ours):
                    continue  # a stray file: keep the dir whole
                for name in ours:
                    try:
                        os.unlink(os.path.join(path, name))
                    except FileNotFoundError:
                        pass
                os.rmdir(path)
            except OSError:
                continue
            removed.append(path)
    except Exception:  # noqa: BLE001, S110 - housekeeping never fails a start
        pass
    return removed


# ---------- the hand-off --------------------------------------------------------------------

def handoff_env(entered_argv: list[str], entered_dir: str) -> dict[str, str]:
    """The two names the outer launcher sets on the new window."""
    return {ENTERED_ENV: pane_line(entered_argv), ENTERED_DIR_ENV: entered_dir}


def take_handoff(environ: MutableMapping[str, str], own_argv: list[str],
                 message_file: str | None,
                 inherit_file: str | None = None) -> tuple[list[str], str] | None:
    """Pop the hand-off from ENVIRON, ALWAYS (the vendor never inherits it),
    and return (the entered argv, the entered dir) when it is this pane's:
    the entered line derives OWN_ARGV (`pane_argv` with this pane's own
    MESSAGE_FILE and INHERIT_FILE), and when words were entered, the file
    holds exactly them. Anything else is None: the launch records its own
    line."""
    entered = environ.pop(ENTERED_ENV, None)
    entered_dir = environ.pop(ENTERED_DIR_ENV, None)
    if not entered or not entered_dir or not os.path.isabs(entered_dir):
        return None
    try:
        words = shlex.split(entered)
    except ValueError:
        return None
    if words[:2] != ["session", "start"]:
        return None
    entered_argv = words[2:]
    typed = message_words(entered_argv)
    if typed and message_file is None:
        return None
    try:
        if pane_argv(entered_argv, message_file, inherit_file) != list(own_argv):
            return None
    except ValueError:
        return None
    if typed:
        try:
            if read_message_file(message_file) != message_text(typed):
                return None
        except LaunchError:
            return None
    return entered_argv, entered_dir


__all__ = [
    "ENTERED_DIR_ENV",
    "ENTERED_ENV",
    "INHERIT_FILE",
    "INHERIT_FILE_FLAG",
    "MESSAGE_FILE",
    "MESSAGE_FILE_FLAG",
    "discard_launch_files",
    "discard_message_file",
    "handoff_env",
    "inherit_file_path",
    "launches_root",
    "message_file_path",
    "message_text",
    "message_words",
    "new_token",
    "pane_argv",
    "pane_line",
    "read_inherit_file",
    "read_message_file",
    "split_prefix",
    "sweep_launches",
    "take_handoff",
    "temp_window_name",
    "write_inherit_file",
    "write_message_file",
]
