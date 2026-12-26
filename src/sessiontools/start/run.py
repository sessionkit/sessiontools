"""The acts a plan leads to: the dry-run report, or the files and the exec.

`execute(plan)` is the point of no return: it writes the files the plan
names (0600 prompt and first message, the 0700 plugin dir), names the tmux
window it runs in if nobody has, says which context generators failed, and
execs `bash -c <script>` - bash establishes the environment and vanishes,
and the vendor inherits this pid. If anything fails before the exec, what
it wrote goes with it.

Own-window naming (an agent's window should carry the agent's name, not
a number): typed into a tmux window nobody named, the launch names it after the agent. Never a
window someone named. A caller who wants a particular name passes claude's
own `-n NAME` (tm: `-n <seat>+{shortsid}`); `--window-name` is gone.
"""

from __future__ import annotations

import datetime
import os
import shlex
import shutil
import sys
from collections.abc import Mapping
from typing import NamedTuple

from sessiontools import tmux as _tmux
from sessiontools.start.agents import Agent
from sessiontools.start.context import ContextResult, PlannedFile, discard, materialize
from sessiontools.start.environment import host_environ
from sessiontools.start.errors import EXIT_USAGE, PROG, ContextRefused, LaunchError
from sessiontools.start.identity import DRY_RUN_KEYED_ID, SessionIdentity
from sessiontools.start.parent import mark_pane, record_launch
from sessiontools.start.plan import LaunchPlan, default_window_name
from sessiontools.start.record import (
    LAUNCH_ENV_NAMES,
    RECORD_DIR,
    REFUSED_FILE,
    ensure_record_dir,
    entered_line,
    launch_environ,
    record_path,
    write_refusal,
)
from sessiontools.start.secrets import (
    is_private,
    report_inherited,
    resolve_or_abort,
    secret_file_text,
)
from sessiontools.start.vendor import VENDORS, render_argv_token


def generator_failure_line(result: ContextResult) -> str:
    """The one line a failed, non-required generator gets on stderr."""
    return f"{PROG}: context generator failed ({result.source}): {result.error}"


def report_generator_failures(plan: LaunchPlan) -> None:
    """A failed generator's absence from the injected block must be visible
    before the session starts - on a dry run too."""
    for result in plan.injected.results:
        if not result.ok:
            print(generator_failure_line(result), file=sys.stderr)


# ---------- a refused seat (ST-307) ------------------------------------------

def _stream_lines(label: str, text: str, partial: bool = False) -> list[str]:
    """One stream of a refused generator, IN FULL: a truncated wake is the
    failure that started ST-307, so nothing is cut. `(none)` when empty."""
    if not text:
        return [f"  {label + ':':<8} (none)"]
    size = len(text.encode("utf-8"))
    tail = "; partial: timed out" if partial else ""
    lines = [f"  {label + ':':<8} ({size} bytes{tail})"]
    lines += ["    " + line for line in text.rstrip("\n").split("\n")]
    return lines


def timed_out(result: ContextResult) -> bool:
    return (result.error or "").startswith("timed out")


def render_refusal(refused: ContextRefused, record: str | None = None) -> str:
    """The refusal, said on stderr: every earlier non-required failure in
    today's line, then the REFUSED line, the list and place of the entry,
    its stdout (partial on a timeout) and its stderr in full, the record
    line, and that no vendor started. ONE renderer for a live launch and a
    dry run alike - only RECORD differs (`record_refusal` says what it is);
    without one, the line is left out, which is the text the record file
    itself holds."""
    result = refused.result
    index, count = refused.position
    lines = [generator_failure_line(earlier) for earlier in refused.earlier]
    lines.append(f"{PROG}: REFUSED: required context generator `{result.source}` "
                 f"{result.error}")
    lines.append(f"  {'list:':<8} {refused.door}, entry {index} of {count} "
                 "(nothing after it ran)")
    lines += _stream_lines("output", result.output, partial=timed_out(result))
    lines += _stream_lines("stderr", result.stderr)
    if record is not None:
        lines.append(f"  {'record:':<8} {record}")
    lines.append("  the vendor was not started.")
    return "\n".join(lines) + "\n"


def render_refusal_record(refused: ContextRefused, launch: object,
                          now: datetime.datetime | None = None) -> str:
    """The `launch/refused` file: `key: value` lines in the `command` file's
    style (values shell-quoted where they are shell text), a blank line, then
    the same block `render_refusal` prints, without its record line."""
    stamp = (now or datetime.datetime.now().astimezone()).isoformat(timespec="seconds")
    index, count = refused.position
    lines = ["refused: required context generator failed",
             f"at: {stamp}",
             f"door: {refused.door}",
             f"entry: {index} of {count}",
             f"run: {shlex.quote(refused.result.source)}",
             f"reason: {shlex.quote(refused.result.error or '')}",
             f"start: {shlex.join([sys.executable, *sys.orig_argv[1:]])}"]
    args = getattr(launch, "args", None)
    entered = getattr(args, "entered_argv", None)
    if entered is not None:
        lines.append(f"launch_command: {entered_line(entered)}")
    work_dir = getattr(launch, "work_dir", None)
    if work_dir:
        lines.append(f"cwd: {shlex.quote(work_dir)}")
    return "\n".join(lines) + "\n\n" + render_refusal(refused)


def record_refusal(refused: ContextRefused, identity: SessionIdentity | None,
                   launch: object) -> str:
    """Write the refusal's record on a LIVE launch whose session dir was
    minted, keyed or not, and return the line that says where it went. A
    dry run (nothing minted) writes nothing and says so; no session dir
    says that. A record must never cost the verdict: a failed write is
    said in the line, and the refusal stands."""
    if identity is None:
        return "(none: this launch has no session directory)"
    path = os.path.join(record_path(identity.session_dir), REFUSED_FILE)
    if not identity.minted:
        return f"{path} (dry run: not written)"
    try:
        written = write_refusal(identity.session_dir,
                                render_refusal_record(refused, launch),
                                getattr(launch, "environ", None))
    except Exception as error:  # noqa: BLE001 - a record never costs the verdict
        return f"{path} (NOT WRITTEN: {type(error).__name__}: {error})"
    return written if written is not None else f"{path} (not written: see above)"


def write_files(plan: LaunchPlan) -> list:
    """Resolve the declared secrets and write the files the plan names (the
    0600 secret file first, carrying the secrets and any `inherit:` names, then the 0600 prompt and first message and the
    0700 plugin dir), and return them. Both endings call this - the exec
    and the tmux placement - and both discard what it returns if the launch
    then fails. If anything here fails, what it already wrote goes too, and
    it raises: a secret that will not resolve aborts the launch before any
    file exists."""
    if plan.dry_run:
        raise LaunchError("a dry-run plan names representative paths and is "
                          "never executed")
    written: list = []
    item = None
    try:
        written.extend(make_door_dirs(plan))
        if plan.secret_file:
            results = resolve_or_abort(plan.secrets, resume=plan.resume)
            # `inherit:` names ride the same file, by name in the
            # banner; one that was not set is said and skipped, never fatal.
            report_inherited(list(plan.inherited))
            item = PlannedFile(plan.secret_file,
                               secret_file_text([*results, *plan.inherited]))
            materialize(item)
            written.append(item)
            # The prelude will source this: a file anyone else can read is
            # a launch refused, not a warning (the old launcher's S3).
            if not is_private(item.path):
                raise LaunchError(
                    f"launch aborted: the secret file {item.path} is not 0600 -- refusing "
                    "to hand live credentials to a launch that cannot keep them private")
        for item in plan.files:
            materialize(item)
            written.append(item)
    except OSError as error:
        discard_files(written)
        if item is None:        # before any file: resolving, not writing
            raise LaunchError(f"launch aborted: could not resolve the declared "
                              f"secrets: {error}") from error
        raise LaunchError(f"could not write {item.path}: {error}") from error
    except BaseException:
        discard_files(written)
        raise
    return written


class MadeDir(NamedTuple):
    """A session's `launch/` that `write_files` made for this launch: on a
    failure it goes too, once the files in it have gone."""

    path: str


def make_door_dirs(plan: LaunchPlan) -> list[MadeDir]:
    """The session's `launch/` for every door file
    planned under one: 0700 with its `.gitignore` of `*`, made before the
    first write. A door planned anywhere else (a temp dir: a pane-minted
    or resumed launch) is left to its own directory. Returns the dirs
    THIS call made, so a launch that fails can take them with it."""
    paths = [plan.secret_file, *(item.path for item in plan.files)]
    made = []
    for parent in dict.fromkeys(os.path.dirname(path) for path in paths if path):
        if os.path.basename(parent) == RECORD_DIR and not os.path.isdir(parent):
            ensure_record_dir(os.path.dirname(parent))
            made.append(MadeDir(parent))
    return made


def discard_files(written: list) -> None:
    """Remove what `write_files` wrote, for a launch that will never happen:
    the files first, then any `launch/` this launch made."""
    for item in written:
        if not isinstance(item, MadeDir):
            discard(item)
    for item in written:
        if isinstance(item, MadeDir):
            shutil.rmtree(item.path, ignore_errors=True)


#: Typed passthrough that asks the vendor for no terminal: its own print
#: mode, and its help and version, which print and exit.
NEEDS_NO_TERMINAL = frozenset({"-p", "--print", "-h", "--help", "-v", "--version"})

NO_TERMINAL = ("no terminal here: an interactive session needs stdin and stdout "
               "to both be a terminal. Run it from a terminal, or add --in-tmux "
               "to start it in a tmux window")


def needs_terminal(vendor: str | None) -> bool:
    """False only for a vendor whose row says it has no TUI."""
    row = VENDORS.get(vendor) if vendor is not None else None
    return row is None or row["terminal"] is not False


def check_terminal(rest: list[str], dry_run: bool, interactive: bool | None = None,
                   vendor: str | None = None) -> None:
    """Refuse an in-place launch with no terminal to run in, before anything
    is claimed, minted or written. The vendor, exec'd with this process's
    stdio, needs stdin AND stdout to be terminals: with stdout piped it
    falls into its own print mode and fails asking for a prompt, and with
    stdin redirected it cannot read the keyboard. A dry run launches
    nothing, and a typed print, help or version flag asks for no terminal,
    so those pass, and so does a vendor with no TUI (`needs_terminal`).
    `interactive` stands in for the measurement in tests."""
    if not needs_terminal(vendor):
        return
    if dry_run or any(token.split("=", 1)[0] in NEEDS_NO_TERMINAL for token in rest):
        return
    if interactive is None:
        interactive = _isatty(sys.stdin) and _isatty(sys.stdout)
    if not interactive:
        raise LaunchError(NO_TERMINAL, code=EXIT_USAGE)


def _isatty(stream) -> bool:
    try:
        return bool(stream.isatty())
    except (AttributeError, ValueError, OSError):   # closed, or no such method
        return False


def execute(plan: LaunchPlan) -> None:
    """Write the plan's files, record the address and parent, name the window,
    exec. Does not return on success; raises LaunchError (and leaves nothing
    behind) otherwise.

    ANYTHING that fails between the write and the exec takes the files with
    it, the secret file first among them. Once, only a failed exec
    did: an OSError out of the window naming
    left live credentials on disk. The old launcher had the same gap."""
    written = write_files(plan)
    try:
        if plan.identity is not None and plan.identity.minted:
            try:
                record_launch(plan.identity.session_dir, plan.address, plan.parent)
            except OSError as error:
                raise LaunchError(f"could not record the launch: {error}") from error
            mark_pane(plan.address, plan.parent, os.environ)
        name_own_window(plan.agent, plan.vendor)
        report_generator_failures(plan)
        sys.stdout.flush()
        sys.stderr.flush()
        try:
            os.execvpe("bash", ["bash", "-c", plan.script], script_environ(plan))
        except OSError as error:
            raise LaunchError(f"exec failed: {error}") from error
        # A real exec never gets here. A stand-in that returns is a launch
        # that did not happen, and its files go like any other failure's.
        raise LaunchError("exec returned without replacing the process")
    except BaseException:
        discard_files(written)
        raise


def script_environ(plan: LaunchPlan, environ: Mapping[str, str] | None = None
                   ) -> dict[str, str]:
    """The environment the `bash -c` script starts with: `host_environ`,
    plus the entered line and its directory for the record call
    (`record.launch_environ`; ruling 7, F2: never in the script's argv).
    An inherited value of either name is dropped first, so only this
    launch's own line can be recorded; the script unsets both after the
    record call."""
    env = host_environ(environ)
    for name in LAUNCH_ENV_NAMES:
        env.pop(name, None)
    env.update(launch_environ(plan.record))
    return env


# ---------- own-window naming ------------------------------------------------

def run_tmux(arguments: list[str], environ: Mapping[str, str] | None = None, *,
             socket: str | None = None) -> str:
    """One tmux invocation (`sessiontools.tmux.run`) on SOCKET, None the
    ambient server; scrubbed env, loud failure. Returns stdout."""
    try:
        result = _tmux.run(arguments, socket, env=host_environ(environ))
    except FileNotFoundError:
        raise LaunchError("tmux is not installed (or not on PATH)")
    if result.returncode != 0:
        detail = result.stderr.strip() or "(no stderr)"
        raise LaunchError(f"tmux {arguments[0]} failed: {detail}")
    return result.stdout


def name_own_window(agent: Agent, vendor: str,
                    environ: Mapping[str, str] | None = None) -> str | None:
    """Inside a tmux window nobody named, name it after the agent. "Nobody
    named it" is the tab bar's own test: window_name == the basename of
    default-shell (automatic-rename is off in the herd, so an unnamed shell
    window stays "bash"). Best-effort always - not in tmux, tmux missing,
    any refusal: None, and the launch proceeds. Returns the name it set."""
    environ = os.environ if environ is None else environ
    pane = environ.get("TMUX_PANE")
    if not environ.get("TMUX") or not pane:
        return None
    try:
        facts = run_tmux(["display-message", "-p", "-t", pane,
                          "#{window_name}\t#{b:default-shell}"], environ)
    except (LaunchError, OSError):
        return None
    parts = facts.rstrip("\n").split("\t")
    current = parts[0] if parts else ""
    shell = parts[1] if len(parts) > 1 else ""
    if not current or current != shell:
        return None
    name = default_window_name(agent, vendor)
    if not name:
        return None
    try:
        run_tmux(["rename-window", "-t", pane, name], environ)
    except (LaunchError, OSError):
        return None
    return name


# ---------- the dry-run report -----------------------------------------------

def _dry_run_address(address: str) -> str:
    """The dry run's `address:` value. An address made from the placeholder
    session id is no address yet, and is not shown as one."""
    local, _, host = address.partition("@")
    if local in (DRY_RUN_KEYED_ID, DRY_RUN_KEYED_ID.strip("<>")):
        return f"SID@{host} (the session id is minted at launch)"
    return address or "none"


def render_dry_run_report(plan: LaunchPlan, tmux: tuple[str, str] | None = None,
                          switch: bool = False, holder: str | None = None,
                          pane: str | None = None, claim: str | None = None,
                          realm: str | None = None,
                          parent: str | None = None,
                          trust: str | None = None) -> str:
    """The --dry-run output: who, where, the identity it WOULD mint, every
    token of the command with the source that put it there (straight off
    plan.provenance, which IS the argv), the secrets by name, and the launch
    script in full. `tmux` is (session, window) for a placement ("" = the
    caller's current session), and `pane` the line its window runs: the
    rest of the report is the in-place plan of that line, which the pane
    runs as its own launch. `holder` is the front door's line
    (`holders.Door.report_line`), after the mode: a dry run answers what a
    live launch would do about a live holder, and still exits 0. `claim`
    is the line naming the claim a hand launch with `--seat` would take
    (`start.claim_line`), before the holder's. `realm` is a placement's
    `realm:` line (`realm.dry_run_line`), right after its `mode:`, and
    `parent` its `parent:` line, right after that; without one the line is
    `plan.parent`'s. The `address:` line follows `parent:`. `trust` is
    a placement's `trust:` line (`start.trust_line`), after `workdir:`."""
    lines = [f"{PROG}: DRY RUN -- nothing is launched, no secret is resolved"]
    if plan.agent.name:
        lines.append(f"agent:    {plan.agent.name}  ({plan.agent.file})")
    else:
        lines.append(f"agent:    (none -- a plain {plan.vendor} session: no agent file, "
                     "no key, no context)")
    lines.append(f"vendor:   {plan.vendor}")
    whose = [parent if parent is not None else f"parent:   {plan.parent or 'none'}",
             f"address:  {_dry_run_address(plan.address)}"]
    if plan.resume and plan.identity is not None:
        lines.append("mode:     resume (direct; FORKED into a fresh keyed identity -- the "
                     "original key died with its process, the fork carries a new one)")
    elif plan.resume:
        lines.append("mode:     resume (direct; the session keeps its own identity)")
    elif tmux is not None:
        session, window = tmux
        where = f"session {session!r}" if session else "the current session"
        then = ", then switch-client" if switch else ""
        lines.append(f"mode:     tmux window {window!r} in {where}{then}")
        if realm:
            lines.append(realm)
        lines += whose
        if pane:
            lines.append(f"pane:     {pane}")
    else:
        lines.append("mode:     direct (exec in place)")
    if tmux is None or plan.resume:
        lines += whose
    if claim:
        lines.append(claim)
    if holder:
        lines.append(holder)
    if plan.identity is not None:
        _identity_lines(lines, plan.identity)
    lines.append(f"workdir:  {plan.work_dir}  ({plan.work_dir_source})")
    if trust is not None:
        lines.append(f"trust:    {trust}")
    if plan.fenced:
        lines.append("git signing: off in the fence")
    for note in plan.notes:
        lines.append(f"note:     {note}")
    if plan.home is not None:
        place = (f"{plan.home.place}/<id minted in the pane>/home" if plan.home.per_session
                 else plan.home.place)
        lines.append(f"home:     {place}  (SESSION_HOME; session.home set by "
                     f"{plan.home.origin}, {plan.home.layer} layer)")
    if plan.record is not None:
        lines.append(f"record:   {record_path(plan.record.shown_dir)}/  (env with secrets "
                     "masked, command, startup-files: written once by the script, "
                     "before the vendor starts)")
        handed = launch_environ(plan.record)
        if handed:
            lines.append("  entered:  (the script's environment, never its argv: "
                         "the record call reads both, then unsets them)")
            for name, value in handed.items():
                lines.append(f"    {name}={shlex.quote(value)}")
    lines.append("command:")
    width = min(max(len(render_argv_token(token)) for token, _ in plan.provenance), 44)
    for token, source in plan.provenance:
        lines.append(f"  {render_argv_token(token):<{width}}  <- {source}")
    if plan.secrets:
        lines.append("secrets:  (dry run: backends not called, no file written)")
        for secret in plan.secrets:
            lines.append(f"  {secret.name}  <- {secret.backend}:{secret.ref}")
    if plan.inherit:
        lines.append("inherit:  (dry run: no value read, no file written; a live launch "
                     "carries each one set in the launcher's environment by the 0600 "
                     "secret file)")
        for name in plan.inherit:
            lines.append(f"  {name}  <- the launcher's environment")
    lines.append("launch script:")
    for line in plan.script.rstrip("\n").split("\n"):
        lines.append("  " + line)
    return "\n".join(lines) + "\n"


def _identity_lines(lines: list, identity: SessionIdentity) -> None:
    """The identity block: what a dry run WOULD mint, said out loud."""
    lines.append(f"session:  {identity.session_id}")
    unminted = "" if identity.minted else "   (not created: a dry run mints nothing)"
    lines.append(f"  dir:    {identity.session_dir}{unminted}")
    if identity.mint_command:
        mint = " ".join(shlex.quote(part) for part in identity.mint_command)
        lines.append(f"  mint:   {mint}")
        lines.append("          (NOT RUN: a live keyed launch runs this, "
                     "which spawns an ssh-agent and mints a key)")
        lines.append("  note:   the rest of the keyed env block "
                     "(CLAUDE_SESSION_AGENT_SOCK, CLAUDE_SESSION_PUB)")
        lines.append("          is born WITH the key, so a run that "
                     "mints nothing cannot show it")
