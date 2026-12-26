"""The vendor, as data: what a harness's command line looks like.

A vendor is a row in VENDORS, never a branch on its name; adding one is a
table edit. The port ships the claude, pi and codex rows (pi seats,
change pi-seats, 2026-12-17); codex runs as `python -m
sessiontools.codex.driver`, which pages the seat on mail and runs one
`codex exec` turn per page, since Codex has no extension to page it.

Every entry carries the same fields; `None` means the vendor has no such
door:

    cmd                     the executable
    terminal                whether the vendor needs a terminal to run in place;
                            False is a driver with no TUI
    identity_door           hands the vendor the agent (claude: --agent)
    agent_plugin_dir_arg    carries the agent's definition (NOT a door:
                            --plugin-dir is repeatable, and both live agents
                            declare their own)
    agent_add_dir_arg       hands the same carrier dir over a second time, as
                            a project-style directory, so the agent resolves
                            by its PLAIN name (NOT a door: --add-dir is
                            repeatable too); None = the plugin half only.
                            claude is None: from Claude Code 2.1.326 an
                            --add-dir folder not yet trusted shows the trust
                            prompt, and the carrier is a fresh dir per
                            session, so every seat stalled at boot (ST-333)
    agents_door             defines agents INLINE (claude: --agents '<json>');
                            used only for the default seat, whose word the
                            vendor reserves for its own built-in agent, so
                            no plugin dir can carry it. Its JSON
                            holds shipped public text only, never a body
    system_prompt_door      appends INLINE system-prompt text
    system_prompt_file_door appends system-prompt text held in a FILE -
                            preferred: a context block runs to tens of
                            kilobytes and argv is world-readable in `ps`
    session_id_flag         pins the session id
    prompt_separator        token before the first message (claude: `--`,
                            so a message starting with a dash stays one)
    config_door             takes key=value entries from a `config:` map
    settings_door           takes ONE settings file (claude: --settings,
                            one slot); the launcher computes it
                            from the `claude-code` settings tool
    env                     launcher-owned environment defaults; NOT a door
    user_memory             where the vendor keeps the USER's own memory file
                            and which of its flags load it (NOT a door: it
                            opens none of its own; its block rides the
                            system-prompt file door). Optional: a row
                            without it carries no user memory
                            (`start.user_memory`, ST-302)
    fixed_args              tokens that follow cmd on every launch (pi:
                            --no-extensions, so the user's own extensions
                            stay out of a seat); NOT a door
    message_refused_first   characters a first message may not start with,
                            since the vendor would misread it (pi: `@` a
                            file, `-` a flag); "" refuses none
    prompt_path_keys        vendor-section keys whose value must be an
                            absolute path that exists (pi reads a missing
                            path as the prompt text itself)
    extensions              pi extensions sessiontools carries
                            (src/sessiontools/pi/extensions), each passed as
                            `-e PATH`: what Claude Code gives a seat itself
                            (a sidecar, a waker) a pi seat gets from these
    seat_env                True: the launcher exports CLAUDE_CODE_AGENT,
                            CLAUDE_CODE_SESSION_ID and SESSIONTOOLS_PYTHON,
                            as a vendor with no identity door cannot (pi),
                            and SESSION_PI_SIDECAR_DIR for seat.ts
    required_env            variables the agent file must declare under
                            `environment: variables:` (pi:
                            PI_CODING_AGENT_DIR, so pi never writes the
                            user's own ~/.pi/agent)
    preflight               args that make the vendor's command check its own
                            setup and exit: 0 when ready, else a refusal on
                            stderr. Start runs it (`policy.run_preflight`)
                            before the claim and the mint. Optional: a row
                            without it runs none (codex: --check)

NAMING IS LOAD-BEARING: a field ending in `_door` or `_flag` IS a door, and
the duplicate-door guard finds it by that suffix alone - a new door is
guarded the moment it is in the table.

THE PASSTHROUGH EDGE. Launcher flags come before the agent name;
everything after it is the vendor's, verbatim. Leading bare words are the
first message; from the first dash token on it is vendor territory - the
launcher never guesses a flag's arity, so it never drops or reorders.
"""

from __future__ import annotations

import shlex
import sys
from pathlib import Path

from sessiontools.start.errors import AuthoringError

#: Where the pi extensions a row names live: src/sessiontools/pi/extensions.
EXTENSIONS_DIR = Path(__file__).resolve().parent.parent / "pi" / "extensions"

VENDORS: dict[str, dict] = {
    "claude": {
        "cmd": "claude",
        "terminal": True,
        "identity_door": "--agent",
        "agent_plugin_dir_arg": "--plugin-dir",
        # None, not "--add-dir": Claude Code 2.1.326 prompts for trust on
        # an --add-dir folder it has not seen, and the carrier is new every
        # launch (ST-333). The agent reads `session-agent-NAME:NAME`;
        # `agent_name.plain_agent_name` strips that scope for our readers.
        "agent_add_dir_arg": None,
        "agents_door": "--agents",
        "system_prompt_door": "--append-system-prompt",
        "system_prompt_file_door": "--append-system-prompt-file",
        "session_id_flag": "--session-id",
        "prompt_separator": "--",
        "config_door": None,
        "settings_door": "--settings",
        "fixed_args": [],
        "message_refused_first": "",
        "prompt_path_keys": [],
        "required_env": [],
        "extensions": [],
        "seat_env": False,
        # No prompt suggestions in any claude session this
        # launcher starts.
        "env": {"CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION": "false"},
        # The user's CLAUDE.md, carried when the launch's own setting
        # sources leave `user` out (ST-302). Named with neither `_door`
        # nor `_flag`: the duplicate-door guard must not take it for one.
        "user_memory": {
            "file": "CLAUDE.md",
            # Set: $CLAUDE_CONFIG_DIR/CLAUDE.md; else $HOME/.claude/CLAUDE.md.
            "config_dir_env": "CLAUDE_CONFIG_DIR",
            "config_dir_default": ".claude",
            "sources_flag": "--setting-sources",
            "user_source": "user",
            # Modes that switch every customisation off: honour them.
            "off_flags": ("--bare", "--safe-mode", "--restricted"),
        },
    },
    # pi 0.79.2. `--append-system-prompt` takes a file path or text.
    # `--no-extensions` keeps the user's own pi extensions out of a seat.
    "pi": {
        "cmd": "pi",
        "terminal": True,
        "identity_door": None,
        "agent_plugin_dir_arg": None,
        "agent_add_dir_arg": None,
        "agents_door": None,
        "system_prompt_door": None,
        "system_prompt_file_door": "--append-system-prompt",
        "session_id_flag": "--session-id",
        "prompt_separator": None,
        "config_door": None,
        "settings_door": None,
        "env": {},
        "fixed_args": ["--no-extensions"],
        "message_refused_first": "@-",
        "prompt_path_keys": ["system-prompt", "append-system-prompt"],
        "required_env": ["PI_CODING_AGENT_DIR"],
        "extensions": ["seat.ts", "pager.ts"],
        "seat_env": True,
    },
    # Codex has no extension API to page an idle TUI: its seat is the
    # driver, which waits on the session box and runs `codex exec` (then
    # `codex exec resume`) once per page. Every arg it does not take
    # itself passes to codex unchanged.
    "codex": {
        "cmd": sys.executable,
        "terminal": False,
        "identity_door": None,
        "agent_plugin_dir_arg": None,
        "agent_add_dir_arg": None,
        "agents_door": None,
        "system_prompt_door": None,
        "system_prompt_file_door": "--system-prompt-file",
        "session_id_flag": "--session-id",
        # the driver takes a first message after `--`, as its first turn
        "prompt_separator": "--",
        "config_door": None,
        "settings_door": None,
        "env": {},
        "fixed_args": ["-m", "sessiontools.codex.driver"],
        "message_refused_first": "-",
        "prompt_path_keys": [],
        "required_env": ["CODEX_HOME"],
        "extensions": [],
        "seat_env": True,
        # the driver's own start checks, run before the claim and the mint
        "preflight": ["--check"],
    },
}


def extension_paths(vendor: str) -> list[str]:
    """The absolute path of each extension the row carries, in its order."""
    return [str(EXTENSIONS_DIR / name) for name in VENDORS[vendor].get("extensions", [])]


#: The file pager.ts writes its waker's life and stderr to.
PI_PAGER_LOG_ENV = "SESSION_PI_PAGER_LOG"


def seat_env(vendor: str, agent_name: str | None, session_id: str | None) -> dict[str, str]:
    """The row's env, and for a `seat_env` row what Claude Code would set
    itself from --agent and --session-id: the agent word, the session id,
    and the Python the pi extensions run sessiontools by. The launch script
    exports it before the agent file's own `environment:`, which wins."""
    table = VENDORS[vendor]
    env = dict(table.get("env") or {})
    if table.get("seat_env"):
        if agent_name:
            env["CLAUDE_CODE_AGENT"] = agent_name
        if session_id:
            env["CLAUDE_CODE_SESSION_ID"] = session_id
            # Where pager.ts logs its waker's life and stderr: a dead
            # waker must leave a trace the seat's folder keeps.
            from sessiontools.settings import session_dir
            env[PI_PAGER_LOG_ENV] = str(session_dir(session_id) / "pi" / "pager.log")
        env["SESSIONTOOLS_PYTHON"] = sys.executable
        # Where seat.ts writes the sidecar that `session list` reads: the
        # one resolver says, so the extension never spells a tools path.
        from sessiontools.claude_code import PI_SIDECAR_DIR_ENV, pi_sidecar_dir
        env[PI_SIDECAR_DIR_ENV] = str(pi_sidecar_dir())
    return env


# ---------- the one rendering rule ------------------------------------------

def config_scalar(value: object) -> str:
    """A YAML scalar as the text a config parser or `export` reads:
    booleans lowercase (`true`/`false`), everything else str()."""
    if value is True:
        return "true"
    if value is False:
        return "false"
    return str(value)


def render_vendor_args(vendor: str, section: dict) -> list[str]:
    """One vendor section to argv by exactly one rule: scalar -> `--k v`;
    list -> the flag once per element; True -> bare `--k`; False or None ->
    omitted; a `config:` map -> `<config_door> path=value` when the vendor
    has a config door. Anything else - a nested map outside the config door,
    a key already spelled with dashes - is an authoring error, loudly."""
    table = VENDORS[vendor]
    args: list[str] = []
    for key, value in section.items():
        if str(key).startswith("-"):
            raise AuthoringError(
                f"vendor key {key!r} must not start with '-': write "
                f"`{str(key).lstrip('-')}:` and let the rendering rule add the dashes")
        if key == "config" and isinstance(value, dict):
            door = table["config_door"]
            if door is None:
                raise AuthoringError(f"vendor {vendor!r} has no config door; a "
                                     "`config:` map cannot render")
            for path, entry in value.items():
                if isinstance(entry, (dict, list)):
                    raise AuthoringError(f"config entry {path!r} must be a scalar")
                args += [door, f"{path}={config_scalar(entry)}"]
            continue
        flag = f"--{key}"
        if value is True:
            args.append(flag)
        elif value is False or value is None:
            continue
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, (dict, list)):
                    raise AuthoringError(f"list entries for {key!r} must be scalars")
                args += [flag, str(item)]
        elif isinstance(value, dict):
            raise AuthoringError(
                f"no rendering rule for nested mapping under {key!r} -- only a "
                "`config:` map behind a vendor's config door renders")
        else:
            args += [flag, str(value)]
    return args


def vendor_front_matter_argv(vendor: str, section: dict,
                             agent_ref: str | None = None) -> list[str]:
    """The front-matter half of a vendor's argv: the identity door (when the
    vendor has one and an agent is named), then the rendered section. Native
    top-level keys are never rendered - the vendor reads them itself."""
    table = VENDORS[vendor]
    args: list[str] = []
    if agent_ref is not None and table["identity_door"] is not None:
        args += [table["identity_door"], agent_ref]
    return args + render_vendor_args(vendor, section)


def merge_argv(computed: list, front_matter_args: list, cli_args: list) -> list:
    """computed -> front matter -> CLI, by concatenation: the vendor's own
    parser makes the last scalar win and lists accumulate. The launcher
    never deduplicates - that needs every flag's arity."""
    return list(computed) + list(front_matter_args) + list(cli_args)


def split_rest(rest: list[str]) -> tuple[list[str], list[str]]:
    """Post-agent-name args -> (message words, vendor args): the leading run
    of bare words, then everything from the first dash token on."""
    for index, token in enumerate(rest):
        if token.startswith("-"):
            return list(rest[:index]), list(rest[index:])
    return list(rest), []


def render_argv_token(token: str) -> str:
    """One argv slot as a shell would need it typed: shlex-quoted."""
    return shlex.quote(token)


# ---------- the duplicate-door guard ----------------------------------------

# Advice for an operator whose own declaration collides with a door the
# launcher computed, keyed by TABLE FIELD, never by flag spelling.
DOOR_ESCAPES = {
    "system_prompt_door":
        "to own the system prompt outright, set `start: idle: true` (or pass "
        "--idle): the launcher then runs no context generators and the door "
        "is yours",
    "system_prompt_file_door":
        "to own the system prompt outright, set `start: idle: true` (or pass "
        "--idle): the launcher then runs no context generators, the user's "
        "CLAUDE.md yields to your file, and the door is yours -- except for "
        "the default seat's own file, whose body rides this door even then: "
        "put the text in that file's body instead",
    "session_id_flag":
        "the launcher owns the session id -- it IS the session's identity, "
        "minted and persisted before launch -- so remove the declaration",
    "agents_door":
        "the launcher carries the default seat's definition through this door, "
        "so remove the declaration; to change the seat, shadow it with your own "
        "file of its name in the agents folder, or start with `session start -`",
    "identity_door":
        "this door carries the agent named on the command line, so remove the "
        "declaration and launch the other agent by name instead",
    "settings_door":
        "the launcher folds a CLI --settings into its own door and computes none "
        "beside the agent file's `claude: settings:`, so this clash should not "
        "happen: report it",
}
DOOR_ESCAPE_DEFAULT = (
    "remove the declaration, or stop the launcher computing this door")


def vendor_doors(vendor: str) -> dict[str, str]:
    """{flag: table field} for every door the table names for `vendor`,
    found by field-name suffix; doors the vendor lacks (None) are absent."""
    return {value: field for field, value in VENDORS[vendor].items()
            if field.endswith(("_door", "_flag")) and isinstance(value, str)}


def door_is_opened_by(flag: str, args: list[str]) -> bool:
    """Is `flag` in `args` in either spelling the vendor parses - `--flag v`
    or `--flag=v`? The `=` is part of the prefix, so a LONGER flag that
    merely starts with the door's spelling (`--session-id-file`) is not
    this door. (A short option's attached value is not matched: only the
    vendor knows its arity, and no computed door is a short option.)"""
    return any(token == flag or token.startswith(flag + "=") for token in args)


def guard_computed_doors(vendor: str, launcher_args: list[str],
                         declared_args: list[str], cli_args: list[str]) -> None:
    """Refuse a launch that would open a launcher-computed door twice.

    claude keeps the LAST `--append-system-prompt-file` and supports only
    one, so a declared one would silently drop every injected context block
    while the launch reports success. REFUSE, do not pick a winner
    (2030-06-09): front matter and CLI passthrough alike. Only doors
    the launcher actually computed for this launch are guarded.

    One door is relaxed upstream, never here: a CLI passthrough `--settings`
    beside a computed settings door is FOLDED into that door as its top
    layer (claude_settings.fold), and its tokens are dropped before this
    guard runs. An agent file's `claude: settings:` gets no computed door.
    """
    doors = vendor_doors(vendor)
    computed = [flag for flag in launcher_args if flag in doors]
    sources = ((f"the agent file's `{vendor}:` section", declared_args),
               ("CLI passthrough (args after the agent name)", cli_args))
    for flag in computed:
        clashes = [label for label, args in sources
                   if door_is_opened_by(flag, args)]
        if not clashes:
            continue
        escape = DOOR_ESCAPES.get(doors[flag], DOOR_ESCAPE_DEFAULT)
        raise AuthoringError(
            f"vendor door {flag} is opened twice: by the launcher itself "
            f"(computed) and by {' and by '.join(clashes)}. {vendor} resolves a "
            "repeated flag by its own rule (claude keeps the LAST occurrence "
            "and supports only one), so one of the two values would be silently "
            f"discarded -- refusing rather than guessing which you meant. "
            f"Escape: {escape}.")
