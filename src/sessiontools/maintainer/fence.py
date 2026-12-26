"""A store's fence: the Claude Code settings file its maintainer runs inside.

An agent's template (`fence.json`, beside its agent file, or the one that
ships under `files/agent/`) holds the string FOLDER_TOKEN where the store's
folder goes. `render` puts the folder in; `write` keeps the result under
the state dir, one file a store; the starter passes it as `--settings`.

`problems` is the one check that a file is a fence: the sandbox on, no
way out of it, and dontAsk. A template that fails it is refused, and so is
a store's file. Past the four keys it holds nine rules: no top-level key
but env, permissions and sandbox (a hook runs outside the sandbox); no
exit but the shipped EXITS; no write but the shipped WRITES, the folder
and what is under it (never the home folder or above it); no key in
sandbox, sandbox.filesystem, sandbox.network or permissions but the ones
listed; no env but the shipped ENV at its shipped values; no rule in
permissions.allow but `Bash(...)`, `Read(...)`, an Edit or Write rule
rooted at `./`, `WebSearch` and `WebFetch(domain:D)` with one exact
domain (never a private or special-use name); every shipped deny kept
(DENY in permissions.deny, DENY_READ in sandbox.filesystem.denyRead);
and no allowRead that reaches the home folder or a SECRETS folder
(allowRead outranks denyRead, and the deny list's `Read(...)` rules bind
the Read tool, not the shell).
`render_checked` renders a template and judges the result against its
folder; it and `read` first refuse a folder that `folder_problem` names:
one a fence cannot judge (a ragged end, a control character, a quote,
parenthesis or backslash, a `..`) or a pattern, the home folder or above
it, or a SECRETS folder, under one or above one.

This module imports nothing from `changed` or `start`: they import it.
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
import posixpath
import re
import tempfile
from collections.abc import Mapping
from pathlib import Path, PurePosixPath

from sessiontools import settings, snapshot
from sessiontools.maintainer import install

FENCE_DIR = "maintainer-fence"
TEMPLATE = "fence.json"
FOLDER_TOKEN = "{folder}"
DEFAULT_AGENT = "maintainer"

_MISSING = object()

# (dotted key, the value it must be), in the order `problems` reads them.
_RULES: tuple[tuple[str, object], ...] = (
    ("sandbox.enabled", True),
    ("sandbox.failIfUnavailable", True),
    ("sandbox.allowUnsandboxedCommands", False),
    ("permissions.defaultMode", "dontAsk"),
)

# The shipped template's `sandbox.excludedCommands`, in its order: the only
# commands a fence may run outside the sandbox.
EXITS: tuple[str, ...] = ("atom *", "message list *", "message mark *", "session park *")

# The top-level keys a fence may hold. Any other (hooks, statusLine,
# apiKeyHelper, ...) may name a command Claude Code runs outside the sandbox.
TOP_KEYS: frozenset[str] = frozenset({"env", "sandbox", "permissions"})

# The shipped template's `sandbox.filesystem.allowWrite` past the folder:
# the only writes a fence may hold that are not the folder or under it.
WRITES: tuple[str, ...] = ("~/.cache/uv",)

# The shipped template's `permissions.deny`, all of it, in its order: a
# fence keeps every one. They bind the Read tool, not the shell.
DENY: tuple[str, ...] = (
    "Read(~/.ssh/**)",
    "Read(~/.gnupg/**)",
    "Read(~/.password-store/**)",
    "Read(~/.passage/**)",
    "Read(~/.aws/**)",
    "Read(~/.kube/**)",
    "Read(~/.npmrc)",
    "Read(~/.config/**)",
    "Read(~/.cora/**)",
    "Read(~/.claude/**)",
    "Read(~/.mail/**)",
    "Read(~/.local/state/**)",
    "Read(**/.env)",
    "Read(**/.env.*)",
)

# The shipped template's `sandbox.filesystem.denyRead`: a fence keeps every
# one. It binds the shell; an allowRead outranks it.
DENY_READ: tuple[str, ...] = ("~/",)


def _secrets(deny: tuple[str, ...]) -> tuple[str, ...]:
    """`~/X` for each DENY entry `Read(~/X/**)` or `Read(~/X)`, in order;
    the `**/` entries give nothing."""
    out = []
    for entry in deny:
        if not (entry.startswith("Read(~/") and entry.endswith(")")):
            continue
        inside = entry[len("Read("):-1]
        out.append(inside.removesuffix("/**"))
    return tuple(out)


# The folders DENY keeps from the Read tool, read off DENY, never typed
# twice: an allowRead may not be one, under one, or above one.
SECRETS: tuple[str, ...] = _secrets(DENY)

# The shipped template's `env`: the only names a fence may set, each at
# its shipped value. Any other (PATH, a proxy, a config file) changes what
# runs inside the sandbox.
ENV: Mapping[str, str] = {"UV_OFFLINE": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}

# The keys `sandbox` may hold. Any other (enabledPlatforms, ignoreViolations,
# allowAppleEvents, ...) may open the sandbox or turn it off on this host.
SANDBOX_KEYS: frozenset[str] = frozenset({
    "enabled", "failIfUnavailable", "allowUnsandboxedCommands",
    "autoAllowBashIfSandboxed", "excludedCommands", "filesystem", "network"})

# The keys `sandbox.filesystem` may hold. Any other (disabled, ...) is a door.
FILESYSTEM_KEYS: frozenset[str] = frozenset({"allowWrite", "allowRead", "denyRead"})

# The keys `sandbox.network` may hold. Any other (unix sockets, mach lookup,
# a proxy port, local binding) is a way out past the domains.
NETWORK_KEYS: frozenset[str] = frozenset({"allowedDomains"})

# The keys `permissions` may hold. Any other (additionalDirectories, ask)
# widens what the seat may touch or asks a person who is not there.
PERMISSION_KEYS: frozenset[str] = frozenset({"defaultMode", "allow", "deny"})

# The tools whose `permissions.allow` rule names where the seat may write.
_WRITE_TOOLS: tuple[str, ...] = ("Edit", "Write", "MultiEdit", "NotebookEdit")
_WRITE_TOOLS_CASEFOLDED: frozenset[str] = frozenset(t.casefold() for t in _WRITE_TOOLS)

# The tools besides those whose `permissions.allow` rule a fence may hold,
# each as `TOOL(...)`: never bare, never another tool (no MCP, no Task).
_READ_TOOLS_CASEFOLDED: frozenset[str] = frozenset({"bash", "read"})

# The web tools: a store's fence may hold `WebSearch` and `WebFetch(domain:D)`
# with one exact domain, and no other rule of theirs (`_web_rule_ok`).
_WEB_TOOLS_CASEFOLDED: frozenset[str] = frozenset({"websearch", "webfetch"})
_WEB_FETCH = "WebFetch(domain:"
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_PRIVATE_ENDS = ("local", "localhost", "internal", "home.arpa", "lan", "test", "invalid", "ts.net")

# The characters that make a path segment a pattern.
_WILD = "*?[{"

# The characters a write may not hold: a quote, a parenthesis or a backslash
# can end the sandbox profile's string and begin a rule of its own.
_UNJUDGED = '"()\\'


class FenceError(Exception):
    """A fence or its template that cannot be used. One line; names the file."""


# ---------- where ---------------------------------------------------------------

def path(store: str, env: Mapping[str, str] | None = None) -> Path:
    """The store's rendered fence, under the state dir."""
    return snapshot.state_dir(env) / FENCE_DIR / f"{store}.json"


def _own_template(agent: str, env: Mapping[str, str] | None) -> Path | None:
    """AGENT's `fence.json`, when its agent file is in a folder of its own
    and that folder holds one; else None."""
    config = settings.agent_config(agent, env)
    if config.parent.name != agent:
        return None
    candidate = config.parent / TEMPLATE
    return candidate if candidate.is_file() else None


def template_path(agent: str, env: Mapping[str, str] | None = None) -> Path:
    """AGENT's own template, else the maintainer agent's, else the shipped one."""
    for name in (agent, DEFAULT_AGENT):
        found = _own_template(name, env)
        if found is not None:
            return found
    shipped = install.FILES / "agent" / TEMPLATE
    if shipped.is_file():
        return shipped
    raise FenceError(f"no fence template for agent {agent}: none beside its agent file, "
                     f"none beside {DEFAULT_AGENT}'s, and {shipped} is not there")


# ---------- the check -----------------------------------------------------------

def _get(data: dict, dotted: str) -> object:
    node: object = data
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return _MISSING
        node = node[part]
    return node


def _same(found: object, wanted: object) -> bool:
    """FOUND is WANTED and of its type: 1 is not True, "true" is not True."""
    return type(found) is type(wanted) and found == wanted


def _holds_token(node: object) -> bool:
    if isinstance(node, str):
        return FOLDER_TOKEN in node
    if isinstance(node, dict):
        return any(_holds_token(v) for v in node.values())
    if isinstance(node, list):
        return any(_holds_token(v) for v in node)
    return False


def _key_problems(data: dict) -> list[str]:
    """A line for each top-level key not in TOP_KEYS, in sorted order."""
    allowed = ", ".join(sorted(TOP_KEYS))
    return [f"top-level key {key!r} is not allowed; a fence holds {allowed}"
            for key in sorted(k for k in data if k not in TOP_KEYS)]


def _exit_problems(data: dict) -> list[str]:
    """A line for each `sandbox.excludedCommands` entry not in EXITS. A fence
    with no exit is a fence."""
    dotted = "sandbox.excludedCommands"
    found = _get(data, dotted)
    if found is _MISSING:
        return []
    if not isinstance(found, list):
        return [f"{dotted} is {found!r}; it must be a list"]
    exits = ", ".join(EXITS)
    return [f"{dotted} names {entry!r}; the exits are {exits}"
            for entry in found if not (isinstance(entry, str) and entry in EXITS)]


def _fixed_part(entry: str, home: Path) -> PurePosixPath:
    """ENTRY's fixed part: a leading `~` taken as HOME, leading slashes as
    one, cut before its first wild segment (`~/**` is `~`), normalised and
    casefolded (the macOS sandbox matches a path in any case). An absolute
    path's links are followed (`_real`), so a link to home is home; a
    relative one is left as written."""
    if entry == "~" or entry.startswith("~/"):
        entry = str(home) + entry[1:]
    if entry.startswith("/"):
        entry = "/" + entry.lstrip("/")
    parts = entry.split("/")
    for i, part in enumerate(parts):
        if any(c in part for c in _WILD):
            entry = "/".join(parts[:i]) or ("/" if entry.startswith("/") else ".")
            break
    return _same_disk(PurePosixPath(posixpath.normpath(_real(entry)).casefold()))


def _casefolded(where: Path) -> PurePosixPath:
    return _same_disk(PurePosixPath(posixpath.normpath(_real(str(where))).casefold()))


def _real(entry: str) -> str:
    """ENTRY by the disk's own name: an absolute ENTRY with its links
    followed (`/Volumes/Macintosh HD/Users/x` is `/Users/x`; a missing
    part is left as written); a relative ENTRY unchanged, as it is read
    against the fenced folder, never against this process's directory. An
    ENTRY no path can hold (a NUL inside) is left as written."""
    if not entry.startswith("/"):
        return entry
    try:
        return os.path.realpath(entry)
    except ValueError:
        return entry


# macOS: the same disk as / (a firmlink), so `/System/Volumes/Data/Users/x`
# is `/Users/x`. Casefolded, as `_fixed_part` and `_casefolded` compare.
_DATA = PurePosixPath("/system/volumes/data")
_VOLUMES = PurePosixPath("/volumes")   # holds a link to / (Macintosh HD)
_VOL = PurePosixPath("/.vol")          # opens any folder by number


def _same_disk(where: PurePosixPath) -> PurePosixPath:
    """WHERE as `/` names it: `_DATA` or under it loses that prefix (`_DATA`
    is `/`); a folder above `_DATA` (`/system`, `/system/volumes`) holds the
    whole disk, so is `/`; `_VOLUMES` itself (it holds a link to `/`) and
    `_VOL` or under it (it opens any folder by number) are `/`; anything
    else is WHERE. Under `_VOLUMES`, `_real` has already followed a link:
    another disk stays another disk."""
    if where == _VOLUMES:
        return PurePosixPath("/")
    if where == _VOL or _VOL in where.parents:
        return PurePosixPath("/")
    if where == _DATA:
        return PurePosixPath("/")
    if _DATA in where.parents:
        return PurePosixPath("/") / where.relative_to(_DATA)
    if where in _DATA.parents:
        return PurePosixPath("/")
    return where


def _reaches_home(entry: str, home: Path) -> bool:
    """True when ENTRY's fixed part (`_fixed_part`) is HOME or a folder above
    it, both casefolded."""
    if FOLDER_TOKEN in entry:
        return False
    # A relative ENTRY never equals HOME or a folder above it: those are absolute.
    where = _fixed_part(entry, home)
    mine = _casefolded(home)
    return where == mine or where in mine.parents


def _ragged(entry: str) -> bool:
    """True when ENTRY's first or last character is a space or a control
    character; False for the empty string."""
    return bool(entry) and any(
        c.isspace() or ord(c) < 32 or ord(c) == 127 for c in (entry[0], entry[-1]))


def _controlled(entry: str) -> bool:
    """True when any character of ENTRY is a control character: a reader
    that cuts a string at a NUL, or a line at a newline, sees another path.
    A space inside, or a letter such as `é`, is not one."""
    return any(ord(c) < 32 or ord(c) == 127 for c in entry)


def _write_problem(entry: str, home: Path, *, rendered: bool = False,
                   folder: Path | None = None) -> str | None:
    """Why the allowWrite string ENTRY is refused, or None. A template's
    write is a shipped WRITES entry, FOLDER_TOKEN or under it; a rendered
    one is a shipped write or FOLDER or under it (any write, past the home
    rule, when FOLDER is not given)."""
    if _ragged(entry):
        return "a space or control character at either end cannot be judged"
    if _controlled(entry):
        return "a control character in it cannot be judged"
    if any(c in entry for c in _UNJUDGED):
        return "a quote, parenthesis or backslash cannot be judged"
    if ".." in entry.split("/"):
        return "a '..' in it cannot be judged"
    if FOLDER_TOKEN in entry:
        if entry == FOLDER_TOKEN or entry.startswith(FOLDER_TOKEN + "/"):
            return None
        return f"{FOLDER_TOKEN} may only begin it, as {FOLDER_TOKEN} or {FOLDER_TOKEN}/..."
    if entry in WRITES:
        return None
    if not (entry == "~" or entry.startswith(("/", "~/"))):
        return "a relative path cannot be judged"
    if _reaches_home(entry, home):
        return "it reaches the home folder"
    if not rendered:
        return f"it is not a shipped write nor under {FOLDER_TOKEN}"
    if folder is not None:
        where, mine = _fixed_part(entry, home), _casefolded(folder)
        if where == mine or mine in where.parents:
            return None
        return f"it is not a shipped write nor under {folder}"
    return None


def _write_problems(data: dict, home: Path | None = None, *, rendered: bool = False,
                    folder: Path | None = None) -> list[str]:
    """A line for each `sandbox.filesystem.allowWrite` entry that reaches
    HOME (default: `Path.home()`) or a folder above it, is no shipped write
    nor the folder or under it, or cannot be judged."""
    dotted = "sandbox.filesystem.allowWrite"
    found = _get(data, dotted)
    if found is _MISSING:
        return []
    if not isinstance(found, list):
        return [f"{dotted} is {found!r}; it must be a list"]
    home = Path.home() if home is None else home
    out = []
    for entry in found:
        if not isinstance(entry, str):
            out.append(f"{dotted} holds {entry!r}; it must be a string")
        elif (why := _write_problem(entry, home, rendered=rendered,
                                    folder=folder)) is not None:
            out.append(f"{dotted} holds {entry!r}: {why}")
    return out


# (dotted key, the keys it may hold), in the order `_closed_problems` reads them.
_CLOSED: tuple[tuple[str, frozenset[str]], ...] = (
    ("sandbox", SANDBOX_KEYS),
    ("sandbox.filesystem", FILESYSTEM_KEYS),
    ("sandbox.network", NETWORK_KEYS),
    ("permissions", PERMISSION_KEYS),
)


def _closed_problems(data: dict) -> list[str]:
    """A line for each key not listed under sandbox, sandbox.filesystem,
    sandbox.network and permissions, in sorted order; one for each of them
    that is there but not an object."""
    out = []
    for dotted, allowed in _CLOSED:
        found = _get(data, dotted)
        if found is _MISSING:
            continue
        if not isinstance(found, dict):
            out.append(f"{dotted} is {found!r}; it must be an object")
            continue
        holds = ", ".join(sorted(allowed))
        out += [f"{dotted}.{key} is not allowed; {dotted} holds {holds}"
                for key in sorted(k for k in found if k not in allowed)]
    return out


def _env_problems(data: dict) -> list[str]:
    """A line for each `env` name not in ENV, in sorted order, and for each
    of ENV's names at a value not its shipped one."""
    found = _get(data, "env")
    if found is _MISSING:
        return []
    if not isinstance(found, dict):
        return [f"env is {found!r}; it must be an object"]
    holds = ", ".join(sorted(ENV))
    out = []
    for name in sorted(found, key=str):
        if name not in ENV:
            out.append(f"env.{name} is not allowed; env holds {holds}")
        elif not _same(found[name], ENV[name]):
            out.append(f"env.{name} is {found[name]!r}; it must be {ENV[name]!r}")
    return out


def _write_rule_ok(entry: str, tool: str) -> bool:
    """True when ENTRY is `TOOL(./...)` with no `..` segment inside."""
    if not (entry.startswith(tool + "(") and entry.endswith(")")):
        return False
    inside = entry[len(tool) + 1:-1]
    return inside.startswith("./") and ".." not in inside.split("/")


def _domain_ok(domain: str) -> bool:
    """True when DOMAIN is one exact domain: two lower-case labels or more,
    each of a-z, 0-9 and `-`, 63 characters at most and neither beginning
    nor ending with `-`, joined by dots, the last holding a letter, 253
    characters at most, and never a private or special-use name (one of
    `_PRIVATE_ENDS` or under one, by whole labels). A public name that
    resolves to a private address still passes: the check cannot resolve
    a name."""
    if len(domain) > 253:
        return False
    if any(domain == end or domain.endswith("." + end) for end in _PRIVATE_ENDS):
        return False
    labels = domain.split(".")
    return (len(labels) >= 2
            and all(_LABEL.fullmatch(label) for label in labels)
            and any(c.isalpha() for c in labels[-1]))


def _web_rule_ok(entry: str) -> bool:
    """True for exactly `WebSearch`, and for `WebFetch(domain:D)` where D
    is one exact domain (`_domain_ok`). Nothing else: no bare `WebFetch`,
    no pattern, no port, no other spelling of the tool."""
    if entry == "WebSearch":
        return True
    if not (entry.startswith(_WEB_FETCH) and entry.endswith(")")):
        return False
    return _domain_ok(entry[len(_WEB_FETCH):-1])


def _allow_problems(data: dict) -> list[str]:
    """A line for each `permissions.allow` entry that is no string, for each
    Edit, Write, MultiEdit or NotebookEdit rule not rooted at `./`, for each
    web rule that is not `WebSearch` or `WebFetch(domain:D)` (`_web_rule_ok`),
    and for each rule of any tool but those, `Bash(...)` and `Read(...)`: a
    bare `Bash` or `Read`, an MCP tool, Task, Glob."""
    dotted = "permissions.allow"
    found = _get(data, dotted)
    if found is _MISSING:
        return []
    if not isinstance(found, list):
        return [f"{dotted} is {found!r}; it must be a list"]
    out = []
    for entry in found:
        if not isinstance(entry, str):
            out.append(f"{dotted} holds {entry!r}; it must be a string")
            continue
        # Trimmed and casefolded: `Edit (~/**)` and `edit(~/**)` are refused
        # too, as `_write_rule_ok` wants the exact `TOOL(`.
        tool = entry.split("(", 1)[0].strip()
        if tool.casefold() in _WRITE_TOOLS_CASEFOLDED:
            if not _write_rule_ok(entry, tool):
                out.append(f"{dotted} holds {entry!r}: "
                           "a write tool's rule is TOOL(./...) with no '..'")
        elif tool.casefold() in _WEB_TOOLS_CASEFOLDED:
            if not _web_rule_ok(entry):
                out.append(f"{dotted} holds {entry!r}: a web rule is WebSearch, "
                           "or WebFetch(domain:D) with one exact domain")
        elif not (tool.casefold() in _READ_TOOLS_CASEFOLDED and "(" in entry
                  and entry.endswith(")")):
            out.append(f"{dotted} holds {entry!r}: "
                       "a fence allows Bash(...), Read(...) and write tools at ./ only")
    return out


def _floor_problems(data: dict) -> list[str]:
    """A line for each DENY entry not in `permissions.deny` and each
    DENY_READ entry not in `sandbox.filesystem.denyRead`, in their order;
    either missing counts as empty. More entries are fine."""
    out = []
    for dotted, shipped in (("permissions.deny", DENY),
                            ("sandbox.filesystem.denyRead", DENY_READ)):
        found = _get(data, dotted)
        if found is _MISSING:
            found = []
        if not isinstance(found, list):
            out.append(f"{dotted} is {found!r}; it must be a list")
            continue
        out += [f"{dotted} lacks {entry!r}; a fence keeps every shipped deny"
                for entry in shipped if entry not in found]
    return out


def _read_problem(entry: str, home: Path, *, rendered: bool = False,
                  folder: Path | None = None) -> str | None:
    """Why the allowRead string ENTRY is refused, or None. It may not reach
    HOME or a folder above it, nor be a SECRETS folder, under one or above
    one; a read away from both (`/etc`) passes. The folder (FOLDER_TOKEN, or
    FOLDER when rendered) and what is under it pass."""
    if _ragged(entry):
        return "a space or control character at either end cannot be judged"
    if _controlled(entry):
        return "a control character in it cannot be judged"
    if any(c in entry for c in _UNJUDGED):
        return "a quote, parenthesis or backslash cannot be judged"
    if ".." in entry.split("/"):
        return "a '..' in it cannot be judged"
    if FOLDER_TOKEN in entry:
        if entry == FOLDER_TOKEN or entry.startswith(FOLDER_TOKEN + "/"):
            return None
        return f"{FOLDER_TOKEN} may only begin it, as {FOLDER_TOKEN} or {FOLDER_TOKEN}/..."
    if rendered and folder is not None:
        where, mine = _fixed_part(entry, home), _casefolded(folder)
        if where == mine or mine in where.parents:
            return None
    if not (entry == "~" or entry.startswith(("/", "~/"))):
        return "a relative path cannot be judged"
    if _reaches_home(entry, home):
        return "it reaches the home folder"
    where = _fixed_part(entry, home)
    for secret in SECRETS:
        kept = _fixed_part(secret, home)
        if where == kept or kept in where.parents or where in kept.parents:
            return f"it reaches {secret}, which the deny list keeps"
    return None


def _read_problems(data: dict, home: Path | None = None, *, rendered: bool = False,
                   folder: Path | None = None) -> list[str]:
    """A line for each `sandbox.filesystem.allowRead` entry that
    `_read_problem` refuses, or that is no string."""
    dotted = "sandbox.filesystem.allowRead"
    found = _get(data, dotted)
    if found is _MISSING:
        return []
    if not isinstance(found, list):
        return [f"{dotted} is {found!r}; it must be a list"]
    home = Path.home() if home is None else home
    out = []
    for entry in found:
        if not isinstance(entry, str):
            out.append(f"{dotted} holds {entry!r}; it must be a string")
        elif (why := _read_problem(entry, home, rendered=rendered,
                                   folder=folder)) is not None:
            out.append(f"{dotted} holds {entry!r}: {why}")
    return out


def problems(data: object, *, rendered: bool = False,
             folder: Path | None = None) -> list[str]:
    """Why DATA is not a fence, one line each; [] when it is one."""
    if not isinstance(data, dict):
        return [f"not a JSON object: {type(data).__name__}"]
    out = []
    for dotted, wanted in _RULES:
        found = _get(data, dotted)
        if found is _MISSING:
            out.append(f"{dotted} is missing; it must be {wanted!r}")
        elif not _same(found, wanted):
            out.append(f"{dotted} is {found!r}; it must be {wanted!r}")
    out += _key_problems(data)
    out += _exit_problems(data)
    out += _write_problems(data, rendered=rendered, folder=folder)
    out += _closed_problems(data)
    out += _env_problems(data)
    out += _allow_problems(data)
    out += _floor_problems(data)
    out += _read_problems(data, rendered=rendered, folder=folder)
    if rendered and _holds_token(data):
        out.append(f"a value still holds {FOLDER_TOKEN}: it was not rendered")
    return out


# ---------- the render ----------------------------------------------------------

def _fill(node: object, folder: str) -> object:
    if isinstance(node, str):
        return node.replace(FOLDER_TOKEN, folder)
    if isinstance(node, dict):
        return {k: _fill(v, folder) for k, v in node.items()}
    if isinstance(node, list):
        return [_fill(v, folder) for v in node]
    return copy.deepcopy(node)


def render(template: dict, folder: Path) -> dict:
    """A deep copy of TEMPLATE with FOLDER_TOKEN replaced by FOLDER in every
    string value, at any depth. Keys are left; TEMPLATE is not changed."""
    return _fill(template, str(folder))  # type: ignore[return-value]


def folder_problem(folder: Path, home: Path | None = None) -> str | None:
    """Why FOLDER cannot be a fence's folder, or None. It must be absolute;
    hold no ragged end, control character, quote, parenthesis, backslash,
    `..` part or pattern character (a fence could not judge it, or it
    would open more than one folder); not be HOME (default: `Path.home()`)
    nor a folder above it; and not be a
    SECRETS folder, under one or above one: a folder that holds a secret
    folder opens it. Judged by the disk's own name (`_casefolded`), so a
    link, `/System/Volumes/Data`, `/Volumes` and `/.vol` are seen through."""
    if not folder.is_absolute():
        return "it is not an absolute path"
    text = str(folder)
    if _ragged(text):
        return "a space or control character at either end cannot be judged"
    if _controlled(text):
        return "a control character in it cannot be judged"
    if any(c in text for c in _UNJUDGED):
        return "a quote, parenthesis or backslash cannot be judged"
    if ".." in text.split("/"):
        return "a '..' in it cannot be judged"
    if any(c in text for c in _WILD):
        return "a pattern character in it would open more than the folder"
    home = Path.home() if home is None else home
    where, mine = _casefolded(folder), _casefolded(home)
    if where == mine or where in mine.parents:
        return "it is the home folder or above it"
    for secret in SECRETS:
        kept = _fixed_part(secret, home)
        if where == kept or kept in where.parents or where in kept.parents:
            return f"it reaches {secret}, which the deny list keeps"
    return None


def _folder_checked(folder: Path) -> None:
    """FenceError naming FOLDER when `folder_problem` names a reason."""
    why = folder_problem(folder)
    if why is not None:
        raise FenceError(f"{folder} cannot be a fence's folder: {why}")


def render_checked(template: dict, folder: Path) -> dict:
    """`render(TEMPLATE, FOLDER)`, judged as a rendered fence against FOLDER;
    FenceError naming FOLDER when it is not one, or when FOLDER cannot be a
    fence's folder (`folder_problem`), which is judged first."""
    _folder_checked(folder)
    data = render(template, folder)
    found = problems(data, rendered=True, folder=folder)
    if found:
        raise FenceError(f"rendered for {folder}: {'; '.join(found)}")
    return data


# ---------- files ---------------------------------------------------------------

def _load(where: Path) -> object:
    try:
        text = where.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise FenceError(f"{where} is not there") from None
    except (OSError, UnicodeDecodeError) as e:
        raise FenceError(f"{where} cannot be read: {e}") from None
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise FenceError(f"{where} is not JSON: {e}") from None


def load_template(agent: str, env: Mapping[str, str] | None = None) -> dict:
    """AGENT's fence template, checked."""
    where = template_path(agent, env)
    data = _load(where)
    found = problems(data)
    if found:
        raise FenceError(f"{where}: {'; '.join(found)}")
    return data  # type: ignore[return-value]


def read(store: str, env: Mapping[str, str] | None, folder: Path) -> dict:
    """STORE's rendered fence, checked; its writes and reads against FOLDER.
    FenceError first when FOLDER cannot be a fence's folder (`folder_problem`)."""
    _folder_checked(folder)
    where = path(store, env)
    data = _load(where)
    found = problems(data, rendered=True, folder=folder)
    if found:
        raise FenceError(f"{where}: {'; '.join(found)}")
    return data  # type: ignore[return-value]


def write(store: str, data: dict, env: Mapping[str, str] | None = None) -> bool:
    """DATA as STORE's fence. False, and nothing written, when the file
    already holds exactly that text; else True."""
    where = path(store, env)
    text = json.dumps(data, indent=2) + "\n"
    try:
        if where.read_text(encoding="utf-8") == text:
            return False
    except (OSError, UnicodeDecodeError):
        pass
    where.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{where.name}.", dir=where.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, where)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    return True


def remove(store: str, env: Mapping[str, str] | None = None) -> bool:
    """True when STORE's fence was there and is gone; False when none was."""
    try:
        path(store, env).unlink()
    except FileNotFoundError:
        return False
    return True
