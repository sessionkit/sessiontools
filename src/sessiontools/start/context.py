"""What a launch injects into a session's head, and how it gets there.

THE GENERATORS. An agent file names its own context under `start:
context:` - two ordered lists of shell command lines. `system-prompt:`
output rides the vendor's system-prompt door (standing configuration);
`initial:` output leads the first user message (a turn-one instruction).
The launcher only runs a list and labels what came back: every block says
`<!-- source: CMD -->`, and a failed generator leaves a LOUD note (a
silently missing briefing reads exactly like an empty one), while the
launch proceeds. The one exception is an entry the agent file marked
`required: true` (ST-307): when it fails (an undeclared non-zero exit, a
timeout, a built-in that raises), the run stops there, nothing after it
runs, and `build_injected_context` raises `ContextRefused`, which refuses
the seat - exit 1, no vendor. A required timeout keeps its partial stdout.
One built-in, `launch-info`, is produced in-process: the facts only the
launcher knows. Idle is a short circuit, not a filter: no generator runs
at all, so nothing can refuse it.

Each shelled-out generator is announced on stderr before it runs - one
agent's wake takes ~55 s, and a dry run that prints nothing for a minute looks
hung. The 60 s per-generator cap is the old contract, kept.

THE DOORS, planned here and written by `run.execute`:

    system prompt   ALWAYS a 0600 file (--append-system-prompt-file): it
                    runs to tens of kilobytes, and argv is world-readable.
                    In order: the user's CLAUDE.md when the launch's
                    --setting-sources leaves out `user` (`user_memory`,
                    ST-302), the default seat's file body, then the
                    `system-prompt:` generators' output
    first message   inline up to `first-message-file-over` bytes, else a
                    0600 file and a one-line pointer in argv
    agent plugin    a 0700 one-agent plugin dir holding a COPY of the agent
                    file, so `--agent NAME` resolves from any directory
                    (a symlink is silently not followed - measured)
    settings        a 0600 JSON file (--settings): the `claude-code` tool's
                    model and effortLevel from the settings cascade

A dry run names a representative path for each and writes nothing. A live
plan names the real path - `session-start-<kind>-XXXXXXXX` in the session
directory, the shape the old mkstemp names had (a `startup-report`
script globs them) - and `execute` creates it exclusively.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Callable
from typing import NamedTuple

from sessiontools.agent_name import CARRIER_PLUGIN_PREFIX
from sessiontools.operator import short_host
from sessiontools.start.errors import PROG, AuthoringError, ContextRefused
from sessiontools.start.vendor import VENDORS

BUILTIN_LAUNCH_INFO = "launch-info"

# A bound on any one generator. The old launcher's own predecessor had
# none, and a hung `git` in a context script hung the launch silently.
CONTEXT_TIMEOUT_S = 60

# After a timeout kills a generator's process group, how long to read its
# pipes to EOF. Every writer in the group is dead, so EOF is immediate; the
# bound is for a member that left the group (its own setsid) still holding
# a pipe, which must not hang the launch.
DRAIN_AFTER_KILL_S = 1

CONTEXT_MARKER = "<!-- source: %s -->"

# Idle's boot line, injected only when an agent file is in play. Wording
# kept from the old `--slim`: existing agent manifests are written against
# it. A bare launch has no manifest to boot from, so it gets no boot line.
IDLE_BOOT_TRIGGER = (
    "Boot from your agent MD now: run your startup manifest (self-gather "
    "role, task context, date, machine -- nothing is injected)."
)

# A launch-only fact: nothing in the agent's own file can tell it whether
# this session has a voice, so it is injected - and survives idle. It
# states the capability, never an order: whether to speak first is the
# seat's letter's call. A seat with ears speaks through the mouth.
CONVERSE_SIGNAL = (
    "Voice: AVAILABLE -- this session can speak. Whether to speak first is "
    "your letter's call (its VOICE line); when you do speak, a seat with "
    "ears (a heard.state in its home) speaks through the mouth (`mouth "
    "say`), so Talk and the other seats hear it; any other seat uses the "
    "VoiceMode converse tool."
)

# The same launch-only fact for a launch with no agent file. CONVERSE_SIGNAL
# is written for agent files (it points at their wording); a bare launch has
# none, so it is told the capability and the tool, nothing more.
BARE_CONVERSE_SIGNAL = (
    "Voice: AVAILABLE -- this session can speak, through the VoiceMode "
    "converse tool."
)


class ContextEntry(NamedTuple):
    """A `start: context:` entry the agent file wrote as a MAPPING: the
    command, the exit codes this agent file declares informational for it,
    and whether it is REQUIRED. The launcher never guesses which codes are
    benign; it honours only the codes written here. A required entry that
    fails refuses the seat. A plain string entry is the same command with no
    declared codes, not required."""

    run: str
    informational_exit: frozenset = frozenset()
    required: bool = False


# The informational header's fixed tail. True whether or not stdout follows:
# an informational exit with nothing on stdout renders this header alone.
INFORMATIONAL_EXIT_NOTE = ("This agent file declares exit %d informational "
                           "for this generator, so this is its answer, not a "
                           "failure.")


class ContextResult(NamedTuple):
    """One generator's outcome. `source` is the entry exactly as declared;
    `output` is kept even on failure (half a briefing, said to be half);
    `error` is None on success, else a short reason, never the output.
    `note` is set only for a non-zero exit the agent file declared
    informational: it did not fail (`ok`), but the exit is still shown.
    `required` is copied from the entry; `stderr` is the generator's whole
    stderr (partial on a timeout) - `error` keeps only its last line, and a
    refusal is the moment someone needs all of it. `render_context` reads
    neither, so they change no rendered byte."""

    source: str
    output: str
    error: str | None
    note: str | None = None
    required: bool = False
    stderr: str = ""

    @property
    def ok(self) -> bool:
        return self.error is None


class InjectedContext(NamedTuple):
    """system_prompt ("" = the door stays shut), initial ("" = no first
    message), results (system-prompt list then initial list, in run order)."""

    system_prompt: str
    initial: str
    results: list


def generate_launch_info(agent: str | None = None, session_id: str | None = None,
                         command: object = None, converse: bool = False,
                         now: object = None, host: str | None = None) -> str:
    """The launch-info block: date, machine, agent, session id, voice, and
    the command when given. A field not supplied is OMITTED - "Session ID:
    None" would be a fabricated fact. `now` and `host` are injectable; the
    host defaults to `operator.short_host` (the mail host rule), and the
    Machine line is omitted when no host is derived."""
    # Naive local time, as the old launcher printed it (its %Z is empty).
    stamp = now if now is not None else datetime.datetime.now()
    if not isinstance(stamp, str):
        stamp = stamp.strftime("%A, %Y-%m-%d %H:%M:%S %Z").strip()
    lines = ["# Launch Info", ""]
    lines.append(f"- **Date/time**: {stamp}")
    if host is None:
        # The ONE host rule: the pinned mail host, else the live short
        # hostname, lowercased - the host a derived address uses, so this
        # line and that address cannot disagree.
        host = short_host(os.environ) or None
    if host is not None:
        lines.append(f"- **Machine**: {host}")
    if agent is not None:
        lines.append(f"- **Agent**: {agent}")
    if session_id is not None:
        lines.append(f"- **Session ID**: {session_id}")
    if converse:
        lines.append(f"- **Voice**: ACTIVE -- {CONVERSE_SIGNAL}")
    else:
        lines.append("- **Voice**: inactive (type mode)")
    if command:
        rendered = command if isinstance(command, str) else shlex.join(command)
        lines += ["", "Launched as:", "```", rendered, "```"]
    return "\n".join(lines) + "\n"


def context_builtins(**launch_info: object) -> dict[str, Callable[[], str]]:
    """name -> zero-argument generator; one entry today, a table so a second
    built-in is an entry, not a special case in the runner."""
    return {BUILTIN_LAUNCH_INFO: lambda: generate_launch_info(**launch_info)}


def announce_to_stderr(entry: str) -> None:
    print(f"{PROG}: context: running `{entry}`", file=sys.stderr, flush=True)


def run_context_entry(entry: str | ContextEntry, env: dict | None = None,
                      cwd: str | None = None,
                      builtins: dict | None = None, timeout: int = CONTEXT_TIMEOUT_S,
                      announce: Callable[[str], None] | None = announce_to_stderr,
                      ) -> ContextResult:
    """Run one generator; never raises. An entry is a COMMAND LINE, run
    through the shell on purpose (`taskmaster context --role $ROLE` expands
    a declared variable; pipes make one-line generators possible). The
    agent file dictates the whole launch, so naming a command is no new
    privilege. A `ContextEntry` is reduced to its command string HERE, so the
    built-in lookup, the announcement and the `source` label all see the
    command, never the tuple."""
    if isinstance(entry, ContextEntry):
        entry, informational, required = (entry.run, entry.informational_exit,
                                          entry.required)
    else:
        informational, required = frozenset(), False
    table = {} if builtins is None else builtins
    name = entry.strip()
    if name in table:
        try:
            return ContextResult(entry, table[name]() or "", None, required=required)
        except Exception as exc:  # noqa: BLE001 - a built-in never takes a launch down
            return ContextResult(entry, "", f"{type(exc).__name__}: {exc}",
                                 required=required)
    if announce is not None:
        announce(entry)
    try:
        result = _run_in_own_group(entry, timeout, cwd, env)
    except subprocess.TimeoutExpired as exc:
        # Only a REQUIRED entry keeps its partial stdout: a non-required
        # timeout renders exactly as it always has, with no output.
        output = _decode_partial(exc.stdout) if required else ""
        return ContextResult(entry, output, f"timed out after {timeout}s",
                             required=required, stderr=_decode_partial(exc.stderr))
    stderr = result.stderr or ""
    if result.returncode != 0:
        detail = stderr.strip().splitlines()
        reason = f"exited {result.returncode}"
        if detail:
            reason += f" -- {detail[-1]}"
        if result.returncode in informational:
            note = f"{reason}. {INFORMATIONAL_EXIT_NOTE % result.returncode}"
            return ContextResult(entry, result.stdout, None, note,
                                 required=required, stderr=stderr)
        return ContextResult(entry, result.stdout, reason, required=required,
                             stderr=stderr)
    return ContextResult(entry, result.stdout, None, required=required, stderr=stderr)


def _run_in_own_group(entry: str, timeout: int, cwd: str | None,
                      env: dict | None) -> subprocess.CompletedProcess:
    """`subprocess.run(entry, shell=True, capture_output=True, text=True)`,
    except the command runs in its OWN session, so its process group is
    the shell and everything it forks; a timeout (or an interrupt) kills
    that whole GROUP. `subprocess.run` kills the direct child only, and a
    grandchild it forked ran on, reparented to init (ST-317). A new session
    rather than just a new group: a generator then has no controlling
    terminal, so it can never be stopped by a job-control signal waiting
    for one. Never a pattern kill - the group is this command's alone.

    Its stdin is /dev/null, never inherited. With an inherited pty slave
    on stdin, the new session left the parent's own later stdout write
    failing with EIO (exit 120, ST-317 fix-002; cause inferred from the
    remedy, which was measured). A generator reads no input anyway.

    A timeout raises `TimeoutExpired` carrying the output read so far,
    drained to EOF once the group is dead (str, or bytes when a pipe
    outlived the drain bound)."""
    process = subprocess.Popen(entry, shell=True, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, cwd=cwd, env=env,
                               start_new_session=True)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        _kill_group(process)
        exc.stdout, exc.stderr = _drain(process)
        raise
    except BaseException:
        _kill_group(process)
        process.wait()
        raise
    return subprocess.CompletedProcess(entry, process.returncode, stdout, stderr)


def _kill_group(process: subprocess.Popen) -> None:
    """SIGKILL the command's process group. Its pgid is the shell's pid
    (`start_new_session`), and the shell is not yet reaped, so the id cannot
    have been reused. A group already empty is not an error."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except OSError:  # ESRCH: nobody left; EPERM: only zombies (macOS)
        pass


def _drain(process: subprocess.Popen) -> tuple[str | bytes, str | bytes]:
    """Everything the killed group wrote. A second `communicate` keeps what
    the first one read, so the result is the whole of it."""
    try:
        return process.communicate(timeout=DRAIN_AFTER_KILL_S)
    except subprocess.TimeoutExpired as again:
        # A process outside the group still holds a pipe: keep what was
        # read, reap the shell, and stop reading.
        process.wait()
        for pipe in (process.stdout, process.stderr):
            if pipe is not None:
                pipe.close()
        return again.stdout, again.stderr


def _decode_partial(data: bytes | str | None) -> str:
    """What a timed-out generator had written before it was killed.
    `TimeoutExpired` carries BYTES or None even under `text=True`
    (measured, Python 3.13), so it is decoded here; None is "". A drain
    that reached EOF hands back str, which passes through."""
    if data is None:
        return ""
    if isinstance(data, str):
        return data
    return data.decode("utf-8", errors="replace")


def stopped_on_required(results: list[ContextResult]) -> bool:
    """Whether a run stopped at a required entry that failed: it is then the
    LAST result, and nothing after it ran."""
    return bool(results) and results[-1].required and not results[-1].ok


def run_context_entries(entries: list, **kwargs: object) -> list[ContextResult]:
    """IN ORDER, one after another: a later generator may read a file an
    earlier one wrote. A REQUIRED entry that fails stops the run: it is the
    last result, and no later entry runs (a wake acts as well as reads, and
    a seat about to be refused should not have the rest act for it).
    `stopped_on_required` tells the caller."""
    results = []
    for entry in entries:
        results.append(run_context_entry(entry, **kwargs))
        if stopped_on_required(results):
            break
    return results


def render_context(results: list[ContextResult]) -> str:
    """One labelled block per entry - success, failure, a declared
    informational exit, or silence."""
    blocks = []
    for result in results:
        block = [CONTEXT_MARKER % result.source]
        if not result.ok:
            block.append(
                f"CONTEXT GENERATOR FAILED: `{result.source}` {result.error}. This "
                "section is missing or incomplete -- do not read its absence as "
                "an empty result.")
        elif result.note is not None:
            block.append(f"CONTEXT GENERATOR NOTE: `{result.source}` {result.note}")
        text = (result.output or "").strip("\n")
        if text:
            block.append(text)
        elif result.ok and result.note is None:
            block.append("(this generator produced no output)")
        blocks.append("\n".join(block))
    return "\n\n".join(blocks) + "\n" if blocks else ""


def _refuse_if_stopped(results: list[ContextResult], before: list[ContextResult],
                       door: str, count: int) -> None:
    """Raise `ContextRefused` when `results` stopped at a required failure.
    `before` is what ran earlier in other lists; its failures, and this
    list's own before the stop, ride along as `earlier`."""
    if not stopped_on_required(results):
        return
    earlier = [result for result in before + results[:-1] if not result.ok]
    raise ContextRefused(results[-1], door, (len(results), count), earlier)


def converse_signal(agent_file: bool) -> str:
    """The voice line a converse launch injects: CONVERSE_SIGNAL when an
    agent file is in play, BARE_CONVERSE_SIGNAL when none is."""
    return CONVERSE_SIGNAL if agent_file else BARE_CONVERSE_SIGNAL


def build_injected_context(start: object, idle: bool = False, converse: bool = False,
                           message: str = "", builtins: dict | None = None,
                           env: dict | None = None, cwd: str | None = None,
                           timeout: int = CONTEXT_TIMEOUT_S,
                           announce: Callable[[str], None] | None = announce_to_stderr,
                           agent_file: bool = False,
                           ) -> InjectedContext:
    """A launch's injected context from its parsed `start:` block. `idle`
    and `converse` are the EFFECTIVE values (CLI or front matter). The first
    message is the briefing, then the converse signal, then the user's own
    words - last, because they are the request the session serves.

    `agent_file` says an agent file is in play. Only then does an idle
    launch open with IDLE_BOOT_TRIGGER; a bare idle launch carries just the
    converse signal and the user's words, or no first message at all. It
    also picks the converse signal, idle or not: see converse_signal.

    A required entry that fails stops the run - the rest of its own list,
    and the whole `initial:` list after a `system-prompt:` failure - and
    raises `ContextRefused` (exit 1): no injected context is built, and the
    seat is refused. Idle runs no generator, so it can never refuse."""
    if idle:
        parts = [IDLE_BOOT_TRIGGER] if agent_file else []
        if converse:
            parts.append(converse_signal(agent_file))
        if message:
            parts.append(message)
        return InjectedContext("", ("\n\n".join(parts) + "\n") if parts else "", [])
    runner = {"builtins": builtins, "env": env, "cwd": cwd, "timeout": timeout,
              "announce": announce}
    system_results = run_context_entries(start.context.system_prompt, **runner)
    _refuse_if_stopped(system_results, [], "system-prompt",
                       len(start.context.system_prompt))
    initial_results = run_context_entries(start.context.initial, **runner)
    _refuse_if_stopped(initial_results, system_results, "initial",
                       len(start.context.initial))
    parts = []
    briefing = render_context(initial_results).strip("\n")
    if briefing:
        parts.append(briefing)
    if converse:
        parts.append(converse_signal(agent_file))
    if message:
        parts.append(message)
    return InjectedContext(
        system_prompt=render_context(system_results),
        initial=("\n\n".join(parts) + "\n") if parts else "",
        results=system_results + initial_results,
    )


# ---------- the doors: planned here, written by run.execute ----------------

# Above this many bytes the first user message goes to a 0600 file and argv
# carries a pointer (`start: first-message-file-over:` overrides, and so
# does the CLI flag). By design, argv is the harness's NORMAL door, so the
# default is very large - Linux's per-argument cap, 128 KiB - and tm lowers
# it to 0 deliberately.
DEFAULT_FIRST_MESSAGE_FILE_OVER = 131072

DRY_RUN_PROMPT_NAME = "system-prompt.md"
DRY_RUN_MESSAGE_NAME = "first-message.md"
DRY_RUN_PLUGIN_NAME = "agent-plugin"
DRY_RUN_SETTINGS_NAME = "settings.json"

PROMPT_PREFIX = "session-start-system-prompt-"
MESSAGE_PREFIX = "session-start-first-message-"
PLUGIN_PREFIX = "session-start-agent-plugin-"
SETTINGS_PREFIX = "session-start-settings-"


class PlannedFile(NamedTuple):
    """A 0600 file a live launch writes before its exec. Its repr names the
    path and the size, never the text: the secret file's text is live
    credentials, and a prompt file's is the agent's private wake."""

    path: str
    text: str

    def __repr__(self) -> str:
        return f"PlannedFile(path={self.path!r}, text=<{len(self.text)} chars>)"


class PlannedPlugin(NamedTuple):
    """The 0700 one-agent carrier dir a live launch writes before its exec:
    the plugin half always, the add-dir half too when `add_dir` (the
    vendor's row hands the dir over as an --add-dir as well)."""

    path: str
    agent_name: str
    agent_file: str
    add_dir: bool = False


def planned_path(directory: str | None, prefix: str, suffix: str,
                 dry_run_name: str, dry_run: bool) -> str:
    """Where a door's file goes: the representative name under a dry run,
    else a fresh `<prefix>XXXXXXXX<suffix>` (the mkstemp shape; `execute`
    creates it with O_EXCL, so a name that exists is a failure, never an
    overwrite)."""
    base = directory or tempfile.gettempdir()
    if dry_run:
        return os.path.join(base, dry_run_name)
    return os.path.join(base, f"{prefix}{secrets.token_hex(4)}{suffix}")


def system_prompt_argv(vendor: str, text: str, directory: str | None = None,
                       dry_run: bool = False) -> tuple[list[str], PlannedFile | None]:
    """(argv, file to write) handing `text` to the vendor. The FILE door wins
    where a vendor has one; a vendor with neither door and a non-empty block
    is an ERROR, never a quiet drop. A live plan names the file; nothing is
    written here."""
    if not text:
        return [], None
    table = VENDORS[vendor]
    file_door = table["system_prompt_file_door"]
    if file_door is not None:
        path = planned_path(directory, PROMPT_PREFIX, ".md",
                            DRY_RUN_PROMPT_NAME, dry_run)
        return [file_door, path], None if dry_run else PlannedFile(path, text)
    inline_door = table["system_prompt_door"]
    if inline_door is not None:
        return [inline_door, text], None
    raise AuthoringError(
        f"vendor {vendor!r} has no system-prompt door, so declared `context: "
        "system-prompt:` output cannot be delivered -- move it to `context: "
        "initial:`")


def settings_argv(vendor: str, data: dict | None, directory: str | None = None,
                  dry_run: bool = False) -> tuple[list[str], PlannedFile | None]:
    """(argv, file to write) handing DATA to the vendor's settings door as
    a 0600 JSON file; ([], None) with no data or no door. A dry
    run names the representative path and plans no file; nothing is
    written here."""
    door = VENDORS[vendor].get("settings_door")
    if not data or door is None:
        return [], None
    path = planned_path(directory, SETTINGS_PREFIX, ".json", DRY_RUN_SETTINGS_NAME, dry_run)
    text = json.dumps(data, indent=2, sort_keys=True) + "\n"
    return [door, path], None if dry_run else PlannedFile(path, text)


#: How the pointer that replaces a long first message begins: the launch
#: record knows a message went by file from it.
FIRST_MESSAGE_POINTER_LEAD = "Your first message is materialised at "


def first_message_pointer(path: str, size: int) -> str:
    """The positional that replaces a long first message."""
    return (f"{FIRST_MESSAGE_POINTER_LEAD}{path} ({size} bytes): "
            "`cat` it now and read it as this message. It is the launcher's "
            "injected context, kept out of argv because `ps` is world-readable.")


def initial_message_argv(text: str, directory: str | None = None,
                         dry_run: bool = False, limit: int | None = None,
                         ) -> tuple[str, PlannedFile | None]:
    """(positional, file to write): the message itself when it fits `limit`
    bytes, else a pointer to a 0600 file (0 = always a file)."""
    if not text:
        return "", None
    if limit is None:
        limit = DEFAULT_FIRST_MESSAGE_FILE_OVER
    size = len(text.encode("utf-8"))
    if size <= limit:
        return text, None
    path = planned_path(directory, MESSAGE_PREFIX, ".md", DRY_RUN_MESSAGE_NAME,
                        dry_run)
    return first_message_pointer(path, size), None if dry_run else PlannedFile(path, text)


def agent_plugin_argv(vendor: str, agent: object, directory: str | None = None,
                      dry_run: bool = False) -> tuple[list[str], PlannedPlugin | None]:
    """([plugin flag, dir], dir to write) carrying the agent's definition,
    or ([], None) when the vendor has no such mechanism or there is no
    agent. A vendor whose row names an add-dir flag gets the dir a second
    time: ([plugin flag, dir, add-dir flag, dir], dir to write). claude's
    row names none (ST-333, below), so a claude seat gets the plugin half
    alone.

    `--agent NAME` is a NAME LOOKUP the vendor performs across its settings
    sources, so a launch from a neutral cwd died with "--agent 'alice' not
    found". Not `--setting-sources user`
    (ruled out: it loads a 49-agent registry into every wake) and not
    `--agents '<json>'` (argv is world-readable): a plugin dir, path-based.
    The one exception is the default seat, whose word the vendor reserves
    for its own built-in agent: its definition holds only shipped public
    text, and `default_seat.definition_argv` carries it inline instead.

    The two halves, and why claude takes one:

    - the plugin half always resolves, but the vendor scopes every plugin
      agent `<plugin>:<name>`, so the session reports its agent as
      `session-agent-NAME:NAME` (status line, hooks' `agent_type`). Our own
      readers strip that scope (`sessiontools.agent_name`), as the shipped
      status line does;
    - the add-dir half holds `.claude/agents/NAME.md`, which outranks a
      plugin agent and carries no scope, so the agent reads by its PLAIN
      name while the vendor's `project` setting source is on. claude's row
      no longer hands it (ST-333): from Claude Code 2.1.326 an --add-dir
      folder not yet trusted shows the trust prompt, and the carrier is a
      fresh dir every launch, so every new seat stalled at boot.

    An add-dir, where a row names one, names the carrier dir ONLY, never the
    wider directory the other launch files sit in: an add-dir also grants
    the session file access to everything under it."""
    table = VENDORS[vendor]
    flag = table.get("agent_plugin_dir_arg")
    if flag is None or agent is None or not getattr(agent, "file", None):
        return [], None
    path = planned_path(directory, PLUGIN_PREFIX, "", DRY_RUN_PLUGIN_NAME, dry_run)
    argv = [flag, path]
    add_dir = table.get("agent_add_dir_arg")
    if add_dir is not None:
        argv += [add_dir, path]
    return argv, None if dry_run else PlannedPlugin(path, agent.name, agent.file,
                                                    add_dir=add_dir is not None)


# ---------- writing (run.execute's half) -------------------------------------

def write_private_file(path: str, text: str) -> str:
    """Create `path` 0600, exclusively, and write `text`."""
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.fchmod(handle, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
    except BaseException:
        os.unlink(path)
        raise
    return path


#: Front-matter keys the add-dir copy of an agent file leaves out: an
#: add-dir agent honours them and a plugin agent never did.
ADD_DIR_DROPPED_KEYS = ("hooks", "mcpServers", "permissionMode")

#: The front-matter fence, shared with `agentfile.parse_agent_markdown`.
FRONT_MATTER_DELIM = re.compile(r"^---[ \t]*$")


def _top_level_key(line: str) -> str | None:
    """The key a top-level mapping line opens (`key:`, `"key":`), else None."""
    match = re.match(r"""^(?:"([^"]*)"|'([^']*)'|([^\s#'"\-][^:\s]*))[ \t]*:(?:[ \t]|$)""",
                     line)
    if match is None:
        return None
    return next(group for group in match.groups() if group is not None)


def _continues_value(line: str) -> bool:
    """Whether a front-matter line belongs to the value above it: indented,
    or a block-sequence item written at column 0 (`- x`)."""
    return line[:1] in (" ", "\t") or line == "-" or line.startswith(("- ", "-\t"))


def drop_front_matter_keys(data: bytes, keys: tuple[str, ...]) -> bytes:
    """`data` with each top-level front-matter key in `keys` removed, value
    and all; every other byte as it was.

    A line filter, never a YAML load and dump, so the other keys, their
    order, comments, blank lines, the body, line endings and a missing final
    newline survive untouched. A key's value is the lines after it that are
    indented or are column-0 sequence items; a blank or column-0 comment line
    goes with it only when the value carries on after it. No front matter,
    an unterminated one, or one holding none of `keys`: `data` itself."""
    lines = data.split(b"\n")

    def text(index: int) -> str:
        return lines[index].decode("utf-8", "surrogateescape").removesuffix("\r")

    if not FRONT_MATTER_DELIM.match(text(0)):
        return data
    close = next((index for index in range(1, len(lines))
                  if FRONT_MATTER_DELIM.match(text(index)) or text(index).rstrip() == "..."),
                 None)
    if close is None:
        return data
    kept = lines[:1]
    index = 1
    while index < close:
        if _top_level_key(text(index)) not in keys:
            kept.append(lines[index])
            index += 1
            continue
        end = index + 1
        probe = end
        while probe < close:
            line = text(probe)
            if _continues_value(line):
                probe += 1
                end = probe
            elif not line.strip() or line.startswith("#"):
                probe += 1
            else:
                break
        index = end
    if len(kept) == close:
        return data
    return b"\n".join(kept + lines[close:])


def write_agent_plugin_dir(path: str, agent_name: str, agent_file: str,
                           add_dir: bool = False) -> str:
    """A one-agent Claude carrier at `path` (0700), holding a real COPY of
    the agent file per half the launch hands over (see `agent_plugin_argv`):

        agents/NAME.md          the plugin half: always written; always
                                resolves, scoped `session-agent-NAME:NAME`
        .claude/agents/NAME.md  the add-dir half, written only when
                                `add_dir`: resolves PLAIN while the vendor's
                                `project` setting source is on

    With no add-dir on the command line nothing reads `.claude/agents/`
    (the carrier is not the session's cwd or any project dir), so it is not
    written: a claude seat's carrier is the plugin half alone (ST-333).

    Each is a copy, never a symlink: measured from a neutral cwd with
    `--setting-sources project,local`, a real file in the plugin's agents/
    resolves and the same file as a SYMLINK does not (the add-dir half
    would follow one, the plugin half would not).

    The plugin copy is byte-for-byte. The add-dir copy leaves out the
    front-matter keys in `ADD_DIR_DROPPED_KEYS` (see
    `drop_front_matter_keys`): an add-dir agent honours them, a plugin agent
    never did, and the plugin route is how every seat ran before the add-dir
    half existed. Dropping them keeps the seat's hooks, MCP servers and
    permission mode exactly as they were; only the name changes."""
    os.mkdir(path, 0o700)
    try:
        os.chmod(path, 0o700)
        os.makedirs(os.path.join(path, ".claude-plugin"))
        os.makedirs(os.path.join(path, "agents"))
        with open(os.path.join(path, ".claude-plugin", "plugin.json"), "w",
                  encoding="utf-8") as handle:
            json.dump({"name": f"{CARRIER_PLUGIN_PREFIX}{agent_name}",
                       "version": "0.0.1",
                       "description": f"{agent_name}, carried by session start so --agent "
                                      "resolves from any directory"},
                      handle)
            handle.write("\n")
        shutil.copyfile(agent_file, os.path.join(path, "agents", f"{agent_name}.md"))
        if add_dir:
            os.makedirs(os.path.join(path, ".claude", "agents"))
            with open(agent_file, "rb") as handle:
                carried = drop_front_matter_keys(handle.read(), ADD_DIR_DROPPED_KEYS)
            with open(os.path.join(path, ".claude", "agents", f"{agent_name}.md"),
                      "wb") as handle:
                handle.write(carried)
    except BaseException:
        shutil.rmtree(path, ignore_errors=True)
        raise
    return path


def materialize(item: PlannedFile | PlannedPlugin) -> str:
    if isinstance(item, PlannedPlugin):
        return write_agent_plugin_dir(item.path, item.agent_name, item.agent_file,
                                      add_dir=item.add_dir)
    return write_private_file(item.path, item.text)


def discard(item: PlannedFile | PlannedPlugin) -> None:
    """Best-effort removal of something written for a launch that will not
    happen: this runs on failure paths, where raising again would replace
    the real error with a worse one."""
    if isinstance(item, PlannedPlugin):
        shutil.rmtree(item.path, ignore_errors=True)
        return
    try:
        os.unlink(item.path)
    except OSError:
        pass
