"""`session start`: launch a coding-agent session from an agent markdown file.

    session start                          the default seat, when it is free
    session start <agent>                  launch an agent by name
    session start --dry-run <agent>        show what would run; launch nothing
    session start --idle <agent>           boot self-directed, run no generators
    session start --converse <agent>       tell the agent this session can speak
    session start --in-tmux <agent>        in a new tmux window, not in place:
                                           with no target, `--project` or
                                           agent-file session, in the seat's
                                           own session (its claim's name),
                                           created if missing, inside tmux or out
    session start <agent> review the auth  trailing words = the first message

The agent's own front matter IS the launch configuration: native keys reach
the vendor untouched, `claude:` renders to argv by one rule, and the
launcher's own keys live under `start:`. Front matter supplies defaults;
the command line overrides them.

THE PORT. This package is the old launcher (session-20300609 `81e5662`,
`skills/session/scripts/session-start`) ported as package code, well
structured, in the right place. Library first:

    from sessiontools.start import parse_args, prepare, execute
    plan = prepare(parse_args(["--dry-run", "alice"]))   # a LaunchPlan
    print(render_dry_run_report(plan))

THE BRIDGE IS OFF THE ROAD. Every part is ported: tmux placement
(`placement`), resume (`resume`, planned by
`plan.resolve`/`mint`/`assemble`, so `tm session resume` runs the port)
and declared secrets (`secrets`: `pass`, the 0600 file, the
shred trap). Nothing here execs the old launcher any more, and the
package does not carry it.

THE FRONT DOOR (`holders`). A hand launch - no claude
`-n`/`--name` - of an agent a live Claude Code session already holds is
refused before anything is minted, naming the holder and its age;
`--allow-second-holder` launches anyway, saying so. A holder is a live
sidecar or a live claim. A session in the launcher's own tmux pane
(`$TMUX_PANE`) is being replaced, not doubled, only on the direct path and
only when it is not the launcher's ancestor (a `respawn-pane -k`); a tmux
placement, or a start nested in the holder's own shell, replaces nothing.
A free agent is CLAIMED under its lock before the exec (`door_start`), so
two near-simultaneous launches give one holder. A lock or a claim that
cannot be had warns once and launches with no claim.

A SEAT FOR A ROLE (`seat_role`). A hand launch that names a seat (`--seat
S`) is claimed under the SEAT, not the agent: `holders/S.json`. Two starts
for one seat give one holder, and two seats of one agent type (a
maintainer a store) hold nothing of each other's. The same launch is told
who it is (SESSION_SEAT; for a plus seat, EMAIL and a git config of its
own), and `--subscribe BOX` adds boxes to the list its birth copies. With
claude's `-n` all of it is as before: a spawner names and equips its own.

THE DEFAULT SEAT (`default_seat`). A bare `session start` - no
agent named - takes the host's one default seat, named for the vendor, when
no live session holds it: the gate first (the box), then a
claim under the seat's lock, written before the exec. Held, or a gate
failed, or the check could not run: it starts plain, as before, with one
line saying why and that it will not hear Delta. It never refuses for the
seat's sake. `session start -` is always plain (a `-` resume of a session
born as the seat says it took nothing: `RESUMED`). A NAMED launch of the
seat word meets the seat's check in place of the front door: a hand launch
that meets a holder is refused (exit 3), `-n` starts plain, and a free seat
is claimed even when a gate failed (`named_seat_start`).

THE TMUX PATH (`place`). A placement only READS the door or the
seat's check (a held hand launch is refused at the caller, exit 3), asks
the home-folder question, and opens a window that runs the entered line
again, in place: the pane takes the claim, mints and records. The line as
typed and its directory reach the pane's record through the window's
environment (`pane.take_handoff`); bare first-message words reach it by a
0600 file, never the pane's line.

THE HOME-FOLDER OFFER (`homefolder`). At a terminal, a launch typed in
the home folder on macOS is asked whether to start in `~/work` instead
(made first when it is missing). A yes is as if `--directory` named it.
It comes after the front door, or after the seat's check and claim with
the seat's lock let go (a question waits on a person), and before mint.

A REQUIRED CONTEXT GENERATOR that fails refuses the seat (ST-307): the
refusal on stderr, `<session dir>/launch/refused` on a live launch, no
vendor, exit 1. A dry run says the same and writes nothing.

Exit codes: 0 ok, 1 launch failed (a required generator that failed
among them), 2 usage or a refusal, 3 the agent is already held (the
front door, or the default seat's check for a named launch of its
word), 130 Ctrl-C at the home-folder question (or in a `--wait`). With
`--wait`, a placement waits for its window's session (`upwatch`): 0 up, 4
a dialog before the session, 5 a slow start, 6 the pane closed or died.
"""

from __future__ import annotations

import argparse
import os
import shlex
import sys
from collections.abc import Callable, Mapping
from typing import NamedTuple

from sessiontools import procs
from sessiontools.start import agentfile, default_seat, holders, seat_role, upwatch
from sessiontools.start.agentfile import switch_enabled
from sessiontools.start.agents import (
    NO_AGENT,
    list_agent_rows,
    list_agents,
    resolve_agent,
)
from sessiontools.start.args import parse_args
from sessiontools.start.environment import host_environ
from sessiontools.start.errors import (
    EXIT_HELD,
    EXIT_INTERRUPTED,
    EXIT_LAUNCH_FAILED,
    EXIT_OK,
    EXIT_USAGE,
    PROG,
    ContextRefused,
    LaunchError,
)
from sessiontools.start.holders import enforce, front_door
from sessiontools.start.homefolder import home_folder_notice, offer_work_folder
from sessiontools.start.identity import SessionIdentity
from sessiontools.start.pane import (
    ENTERED_DIR_ENV,
    ENTERED_ENV,
    discard_message_file,
    inherit_file_path,
    message_file_path,
    message_text,
    message_words,
    new_token,
    pane_argv,
    pane_line,
    sweep_launches,
    take_handoff,
    write_inherit_file,
    write_message_file,
)
from sessiontools.start.parent import PARENT_ENV, parent_of, take_parent
from sessiontools.start.placement import (
    TmuxPlacement,
    choose_session,
    environment_warnings,
    parse_tmux_target,
    place_pane,
    receipt,
    should_switch,
    unique_window_name,
    window_names,
)
from sessiontools.start.plan import (
    KEYED_NEEDS_AN_AGENT,
    Launch,
    LaunchPlan,
    assemble,
    mint,
    prepare,
    resolve,
)
from sessiontools.start.realm import account_realm, dry_run_line, ready_server
from sessiontools.start.record import entered_dir
from sessiontools.start.run import (
    check_terminal,
    default_window_name,
    execute,
    record_refusal,
    render_dry_run_report,
    render_refusal,
    report_generator_failures,
)
from sessiontools.start.secrets import read_inherited


def _vendor_of(args: argparse.Namespace,
               environ: Mapping[str, str] | None = None) -> str | None:
    """The vendor of the agent `args.agent` names, read from its agent file;
    None when there is no such agent to read (bare start, the seat word,
    NO_AGENT, a missing or broken file). Prints, claims and writes nothing.
    ENVIRON names the agents folder as `resolve`'s does (the process's when
    None): given the same one, both read the same file."""
    if args.agent is None or args.agent in (NO_AGENT, default_seat.word()):
        return None
    try:
        return agentfile.load(resolve_agent(args.agent, environ=environ)).start.vendor
    except Exception:  # noqa: BLE001 - any failure to read means refused as today
        return None


def main(argv: list[str]) -> int:
    """`session start ARGV`. Returns the exit code; a live launch does not
    return (the process becomes the vendor)."""
    argv = list(argv)
    try:
        args = parse_args(argv)
    except SystemExit as stop:          # argparse: usage, the trap, -h
        return stop.code if isinstance(stop.code, int) else EXIT_USAGE
    if args.list_agents:
        # Before anything else: a question about the agents dir, answered
        # from it, plus the default seat's built-in when the folder does not
        # shadow it: `NAME<TAB>built in` (Q12), so field 1 is always a name.
        for name, mark in list_agent_rows():
            print(f"{name}\t{mark}" if mark else name)
        return EXIT_OK
    # THE HAND-OFF: popped at entry by EVERY launch, so no vendor
    # inherits it; used only when it derives this pane's own argv.
    handed = take_handoff(os.environ, argv, args.first_message_file, args.inherit_file)
    handed_parent = take_parent(os.environ)
    if handed is not None:
        args.entered_argv, args.entered_dir = handed
    # A pane the outer launcher already asked: no second question there.
    offer = _no_offer if handed is not None else _offer
    launch = minted = None
    try:
        in_tmux = bool(args.in_tmux or args.tmux_target or args.project)
        session, window = parse_tmux_target(args.tmux_target)
        switch = False
        if in_tmux:
            # The usage refusal BEFORE anything is minted or written.
            switch = should_switch(args.switch, args.no_switch)
        else:
            # In place, the vendor runs on this process's stdio; with no
            # terminal there it cannot be interactive. Refused before the
            # seat's gates, claim and mint. A tmux pane has its own.
            check_terminal(args.rest, args.dry_run, vendor=_vendor_of(args))
        if in_tmux and not args.dry_run:
            return place(args, argv, session, window, switch)
        pane = realm_line = parent_line = trust = None
        if in_tmux:
            # The dry run of a placement: the pane's line, then the in-place
            # plan of that line (its words reach the vendor by a file). The
            # server's checks run as a live placement's do: a refusal
            # refuses the dry run (exit 2); nothing is tagged.
            pane, args = _dry_pane(args, argv)
            realm_line = _realm_line()
            parent_line = _parent_line(args.parent)
        seat = door = claim = None
        try:
            if args.agent is None or args.agent == default_seat.word():
                # The seat word, bare or named: the seat's own check (the
                # claim, then the sidecars, under the narrow own-pane rule)
                # stands in for the front door. A bare start is never refused
                # for it; a named one meets Q3's refusal (exit 3). The
                # home-folder offer rides inside: after the check and the
                # claim, with the seat's lock let go, before mint.
                seat = (bare_start if args.agent is None else named_seat_start)(
                    args, in_tmux, offer=offer)
                launch, minted, noticed = seat.launch, seat.minted, seat.noticed
            else:
                launch = resolve(args)
                # THE FRONT DOOR: after resolve (it names the agent),
                # before mint - a refusal leaves nothing minted, written or placed.
                # A free agent is claimed here, under its lock; the claim's
                # SeatStart rides as `seat`. (A live placement never gets
                # here: `place` takes no claim.)
                door, seat = door_start(args, launch, in_tmux, offer=offer)
                claim = claim_line(args, launch)
                if args.agent == NO_AGENT:
                    _resumed(launch, in_tmux)
                if seat is not None:
                    launch, minted, noticed = seat.launch, seat.minted, seat.noticed
                else:
                    # THE HOME-FOLDER OFFER: after the front door (a refused
                    # launch is asked nothing), before mint (Ctrl-C at the
                    # question leaves nothing minted). Only at a terminal, in
                    # the home folder itself.
                    launch, noticed = offer(launch)
                    minted = mint(launch)
        except _Interrupted:
            print(file=sys.stderr)
            return EXIT_INTERRUPTED
        # The seat whose claim this launch wrote, if it wrote one: the
        # identity block names it, as `session list` does.
        # A dry run takes no claim: its address is the one the live launch
        # would have.
        address_claim = (claim_key_for(args, launch)
                         if args.dry_run and takes_claim(args, launch, launch.environ)
                         else None)
        plan = assemble(launch, minted,
                        claimed=seat.seat if seat is not None and seat.claim else None,
                        parent_handed=handed_parent, address_claim=address_claim)
        # The directory is final here (a resume's recorded cwd included):
        # one line before any of the three endings, the dry run too, unless
        # the offer already printed it.
        notice = (None if noticed or handed is not None
                  else home_folder_notice(plan.work_dir, launch.environ))
        if notice is not None:
            _warn(notice)
        if in_tmux:
            # Dry run only (`place` took the live one). A live placement
            # resolves the line as typed: for the seat word's launch that is
            # not the launch planned above.
            placed = (resolve(args) if args.agent in (None, default_seat.word())
                      else launch)
            if placed.agent_file.environment.inherit:
                # The live placement writes an inherit file for these names.
                pane, _args = _dry_pane(args, argv, inherit=True)
            session = _session_for(args, placed, session)
            trust = trust_line(args, placed, plan.work_dir)
            if not window:
                takes = takes_claim(args, placed, os.environ)
                window = _window_for(takes, placed, entered_dir(os.environ), session,
                                     os.environ, account_realm().socket)
        if args.dry_run:
            report_generator_failures(plan)
            if seat is not None and seat.line is not None:
                holder = seat.line
            else:
                holder = door.report_line(args.allow_second_holder) if door else None
            print(render_dry_run_report(plan, tmux=(session, window) if in_tmux else None,
                                        switch=switch, holder=holder, pane=pane,
                                        claim=claim, realm=realm_line,
                                        parent=parent_line, trust=trust), end="")
            return EXIT_OK
        execute(plan)
    except ContextRefused as refused:
        # A REQUIRED context generator failed (ST-307): `assemble` stopped
        # there, so there is no plan, nothing on stdout, and no vendor. A
        # live launch with a minted session dir records why, keyed or not;
        # a dry run says the same and writes nothing. Exit 1 either way.
        line = record_refusal(refused, minted, launch)
        print(render_refusal(refused, line), end="", file=sys.stderr)
        return refused.code
    except LaunchError as error:
        print(f"{PROG}: {error}", file=sys.stderr)
        return error.code
    return EXIT_OK  # unreachable after a successful exec


def _warn(line: str) -> None:
    print(f"{PROG}: {line}", file=sys.stderr)


def _realm_line(environ: Mapping[str, str] | None = None) -> str:
    """A placement dry run's `realm:` line (`realm.dry_run_line`)."""
    realm = account_realm(environ)
    return dry_run_line(realm, environ, socket=realm.socket)


def _parent_line(typed: str | None) -> str:
    """A placement dry run's `parent:` line (`parent_of`)."""
    address, source = parent_of(typed, os.environ)
    return f"parent:   {address}  ({source})" if address else "parent:   none"


def claim_key_for(args: argparse.Namespace, launch: Launch) -> str:
    """The name the pane's launch claims under: the seat word for a bare or
    a seat-word start, else the seat the line names, else the agent
    (`seat_role.claim_key`); "" for a plain session with no seat."""
    word = default_seat.word()
    if args.agent is None or args.agent == word:
        return word
    return seat_role.claim_key(launch.agent.name, getattr(args, "seat", None))


def _holder_read(args: argparse.Namespace, launch: Launch, environ: Mapping[str, str]
                 ) -> tuple[bool, holders.Door | None]:
    """(will the pane's launch take the claim, what the read found): the
    seat's check for a seat-word or bare start, else the front door. A read
    only."""
    key = claim_key_for(args, launch)
    if not key or holders.names_the_seat(launch.cli_args):
        return False, None
    if args.agent is None or args.agent == default_seat.word():
        holder = default_seat.check(key, environ, direct=False).holder
        if holder is None:      # free, or unmeasured
            return True, None
        return False, default_seat.door_for(key, holder)
    door = front_door(key, launch.cli_args, environ, direct=False)
    return door is None or not door.held, door


def takes_claim(args: argparse.Namespace, launch: Launch,
                environ: Mapping[str, str]) -> bool:
    """True when the pane's own launch will take the seat's claim: there is
    a name to claim, no `-n`, and no live holder of it (or the door could
    not measure). Writes nothing and refuses nothing."""
    return _holder_read(args, launch, environ)[0]


def _session_for(args: argparse.Namespace, launch: Launch, target: str) -> str:
    """The tmux session a placement of LAUNCH goes in (`choose_session`)."""
    return choose_session(target, args.project, launch.start.tmux_session,
                          claim_key_for(args, launch),
                          default_window_name(launch.agent, launch.start.vendor))


def _window_for(takes: bool, launch: Launch, cwd: str, session: str,
                environ: Mapping[str, str], socket: str) -> str:
    """The window's name when none was typed: the agent's for the launch
    that takes the claim, else its work directory's; free in SESSION."""
    base = default_window_name(launch.agent, launch.start.vendor)
    if not takes:
        base = os.path.basename(cwd) or base
    return unique_window_name(base, window_names(session, environ, socket=socket))


def place(args: argparse.Namespace, argv: list[str], session: str, window: str,
          switch: bool, environ: Mapping[str, str] | None = None,
          warn: Callable[[str], None] = _warn) -> int:
    """THE OUTER LAUNCHER of a tmux placement: the pane runs the
    entered line again, in place, and that launch mints, claims and records.
    Here, only what needs no act, then the window:

    1. resolve (every agent-file refusal, exit 2, at the caller);
    2. a READ of who holds the agent (or the seat `--seat` names: the
       claim's own name): the front door, or for the seat word
       the seat's check; a hand launch that meets a holder is refused here
       (exit 3). NO CLAIM (ruled, 3): a claim naming this launcher would
       refuse its own pane, and the pane claims for itself. Two placements
       racing past this read are accepted: the second pane refuses, and
       its dead pane keeps the reason (`placement.REMAIN_ON_EXIT`);
    3. the home-folder offer (a yes opens the window in the work folder);
    4. the first-message file, when words were typed (ruling 7), and the
       inherit file, when the agent file names `environment: inherit:`:
       the values THIS environment holds, since the pane's is tmux's;
    5. the window (`place_pane`), and the receipt.

    SESSION and WINDOW are the target as typed. With no SESSION it is chosen
    by `choose_session`; with no WINDOW it is named by `_window_for`.

    After the resolve, one warning line per resolution variable the caller set to a
    value tmux's environment does not hold (`environment_warnings`; review
    F1): a placed pane resolves in tmux's environment. Never a refusal."""
    environ = os.environ if environ is None else environ
    if args.agent is None and args.keyed:
        raise LaunchError(KEYED_NEEDS_AN_AGENT, code=EXIT_USAGE)
    launch = resolve(args, environ=environ)
    session = _session_for(args, launch, session)
    # THE SERVER comes from the account (`realm`): another uid's, or one
    # tagged for another realm, is refused here (exit 2), before any file
    # is written; an untagged one is tagged here, before the holder checks,
    # a down one is tagged as the window's session boots it.
    realm = account_realm(environ)
    socket = realm.socket
    for line in environment_warnings(session, environ, socket=socket):
        warn(line)
    boot_tag = ready_server(realm, environ, socket=socket)
    allowed = bool(args.allow_second_holder)
    takes, door = _holder_read(args, launch, environ)
    if args.agent is not None and args.agent == default_seat.word():
        if door is not None and not allowed:
            raise LaunchError(door.refusal(), code=EXIT_HELD)
    elif args.agent is not None:
        enforce(door, allowed, warn=warn)
    else:
        # A bare start is never refused for the default seat's sake; only
        # for a seat its line names.
        named = getattr(args, "seat", None)
        if named and not holders.names_the_seat(launch.cli_args):
            enforce(front_door(named, launch.cli_args, environ, direct=False),
                    allowed, warn=warn)
    try:
        offered, noticed = _offer(launch)
    except _Interrupted:
        print(file=sys.stderr)
        return EXIT_INTERRUPTED
    if not noticed:
        notice = home_folder_notice(offered.work_dir, environ)
        if notice is not None:
            warn(notice)
    typed_in = entered_dir(environ)
    cwd = offered.work_dir if offered.work_dir != launch.work_dir else typed_in
    window = window or _window_for(takes, launch, cwd, session, environ, socket)
    parent, _source = parent_of(args.parent, environ)
    token = new_token()
    words = message_words(argv)
    message_file = None
    if words:
        try:
            message_file = write_message_file(message_text(words), token, environ)
        except OSError as error:
            raise LaunchError(f"the first-message file could not be written "
                              f"({error.strerror or error})") from error
    inherit_file = None
    names = launch.agent_file.environment.inherit
    if names:
        held = {result.name: result.value for result in read_inherited(names, environ)
                if result.ok}
        try:
            inherit_file = write_inherit_file(held, token, environ)
        except OSError as error:
            discard_message_file(message_file)
            raise LaunchError(f"the inherit file could not be written "
                              f"({error.strerror or error})") from error
    line = pane_line(pane_argv(argv, message_file, inherit_file))
    handoff = {ENTERED_ENV: pane_line(argv), ENTERED_DIR_ENV: typed_in}
    trusting = trust_on(args, launch)
    if trusting and launch.start.vendor != "claude":
        raise LaunchError("--trust answers Claude Code's trust dialog; this session "
                          f"runs {launch.start.vendor}, which has none -- drop "
                          "--trust (and `start: trust:`).", code=EXIT_USAGE)
    if args.wait or trusting:
        # The pane's SessionStart hook signals this channel (`session-info up`).
        handoff[upwatch.UP_ENV] = upwatch.channel(token)
    marked = {}
    if parent:
        handoff[PARENT_ENV] = parent
        marked["parent"] = parent
    if inherit_file:
        marked["inherit_file"] = inherit_file
    placed = place_pane(line, cwd, session, window, token, switch, handoff,
                        message_file=message_file, environ=environ,
                        socket=socket, boot_tag=boot_tag, **marked)
    who = launch.agent.name or launch.start.vendor
    print(receipt(who, placed, environ, socket=socket), flush=True)
    try:
        sweep_launches(environ)
    except Exception:  # noqa: BLE001, S110 - the seat is placed; nothing here undoes that
        pass
    if not (args.wait or trusting):
        return EXIT_OK
    return wait_for(who, placed, token, environ, warn, socket=socket,
                    trust=trust_folder(offered.work_dir) if trusting else None)


def wait_for(who: str, placed: TmuxPlacement, token: str, environ: Mapping[str, str],
             warn: Callable[[str], None] = _warn, *,
             socket: str | None = None, trust: str | None = None) -> int:
    """`--wait`: wait in this process for PLACED's session (`upwatch`), and
    say how it went on one line: stdout when it is up, else a warning. The
    exit code is the outcome's. Nothing is sent to the pane, except with
    TRUST (the folder's real path): Down, Enter at its trust dialog."""
    if not placed.pane_id:
        warn("--wait: tmux printed no pane id for the window, so there is "
             "nothing to wait on")
        return EXIT_LAUNCH_FAILED
    try:
        ended = upwatch.wait(upwatch.channel(token), placed.pane_id, host_environ(environ),
                             socket=socket, trust=trust)
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return EXIT_INTERRUPTED
    said = upwatch.line(ended, who, placed.pane_id, placed.window,
                        folder=trust or "")
    if ended.kind == "up":
        print(said)
    else:
        warn(said)
    return upwatch.CODES[ended.kind]


def trust_on(args: argparse.Namespace, launch: Launch) -> bool:
    """Is `--trust` on: the flag, or the agent file's `start: trust:`."""
    return switch_enabled(args.trust, launch.start.trust)


def trust_folder(work_dir: str) -> str:
    """The folder the trust dialog names: the real path of the session's
    work folder. One rule for the live launch and the dry run."""
    return os.path.realpath(work_dir)


def trust_line(args: argparse.Namespace, launch: Launch, cwd: str) -> str | None:
    """A placement dry run's `trust:` value: None when trust is off, else
    the real path of CWD and what turned it on."""
    if not trust_on(args, launch):
        return None
    why = "(--trust)" if args.trust else f"(start: trust: in {launch.agent.file})"
    return f"{trust_folder(cwd)}  {why}"


#: What a dry run shows for a placement's message file: no token is drawn.
DRY_RUN_TOKEN = "<token>"


def _dry_pane(args: argparse.Namespace, argv: list[str],
              inherit: bool = False) -> tuple[str, argparse.Namespace]:
    """A placement's dry run: the `pane:` line a live placement would run
    (no `--dry-run`; its message file, and with INHERIT its inherit file,
    at the representative path), and the args to plan in place, as the pane will:
    with words typed, the vendor gets them by a file (`-over 0`)."""
    words = message_words(argv)
    shown = message_file_path(DRY_RUN_TOKEN) if words else None
    held = inherit_file_path(DRY_RUN_TOKEN) if inherit else None
    live = [token for token in pane_argv(argv, shown, held) if token != "--dry-run"]
    line = f"(cd {shlex.quote(entered_dir(os.environ))}) {pane_line(live)}"
    if words:
        args = argparse.Namespace(**{**vars(args), "first_message_file_over": 0})
    return line, args


class _Interrupted(Exception):
    """Ctrl-C at the home-folder question, and only there: `main` exits 130."""


def _offer(launch: Launch) -> tuple[Launch, bool]:
    """THE HOME-FOLDER OFFER, as every road asks it: the launch (swapped to
    the work folder on a yes) and whether the home-folder notice already
    printed. Ctrl-C at the question becomes `_Interrupted`, so `main` exits
    130 for that Ctrl-C alone."""
    try:
        return offer_work_folder(launch)
    except KeyboardInterrupt:
        raise _Interrupted from None


class SeatStart(NamedTuple):
    """What a seat-word launch resolved to: the launch and its mint, the dry
    run's `seat:` line (None on a live launch), the claim this launch
    WROTE, if any, whether the home-folder offer already printed the
    notice, and the seat that claim is for (the claim file's name: the
    seat `session list` shows, and the identity block's Seat)."""

    launch: Launch
    minted: object
    line: str | None = None
    claim: dict | None = None
    noticed: bool = False
    seat: str | None = None


Offer = Callable[[Launch], tuple[Launch, bool]]


def bare_start(args: argparse.Namespace, in_tmux: bool,
               environ: Mapping[str, str] | None = None,
               warn: Callable[[str], None] = _warn,
               offer: Offer = _offer) -> SeatStart:
    """A bare `session start`: the default seat, or plain with ONE line.

    The order: a bare `--keyed` is
    refused first, exit 2, before the gate runs; then the gate (the box),
    which writes nothing; then, under the seat's lock, the check (the
    claim, then the sidecars) and, on a free seat, the claim. The lock is
    let go there: the claim, naming this pid, is what holds the seat from
    then on. Then resolve as the seat, the home-folder offer (`offer`: a
    question waits on a person, so never under the lock), the mint, the
    claim again with the minted id, and `TAKEN`. Anything else starts plain
    with ONE line, and is offered the work folder the same way, before its
    mint. A dry run takes no lock, writes no claim and asks nothing: it
    reads the same things and reports what a live launch would do. The
    claim names this pid: the direct path execs in place, so it is the
    session's own. A live placement never calls this (`place`):
    its pane's own in-place launch does."""
    environ = os.environ if environ is None else environ
    if args.keyed:
        raise LaunchError(KEYED_NEEDS_AN_AGENT, code=EXIT_USAGE)
    seat = default_seat.word()
    as_seat = argparse.Namespace(**{**vars(args), "agent": seat})
    direct = not in_tmux
    passed = default_seat.gate(seat, environ)
    if args.dry_run:
        said = None
        if not passed.ok:
            said = default_seat.gate_line(seat, passed)
        else:
            found = default_seat.check(seat, environ, direct=direct)
            if found.unmeasured:
                said = default_seat.unsure_line(seat, found.unmeasured)
            elif found.holder is not None:
                said = default_seat.held_line(seat, found.holder)
        launch = resolve(as_seat if said is None else args, environ=environ)
        return SeatStart(launch, mint(launch), default_seat.dry_run_line(seat, said))
    if not passed.ok:
        warn(default_seat.gate_line(seat, passed))
        return _plain(args, environ, offer)
    claimed = None
    with holders.locked(seat, environ, wait=default_seat.SEAT_LOCK_WAIT_S) as lock:
        if not lock.ok:
            said = default_seat.unsure_line(seat, lock.why)
        else:
            found = default_seat.check(seat, environ, direct=direct)
            said = (default_seat.unsure_line(seat, found.unmeasured) if found.unmeasured
                    else default_seat.held_line(seat, found.holder)
                    if found.holder is not None else None)
            if said is None:
                try:
                    fields = default_seat.claim_fields(
                        None, os.getpid(), found.procs, environ)
                except OSError as error:
                    # A bare start never fails for the seat's sake: no
                    # claim, and it starts plain with ONE line.
                    claimed = _unwritten(error)
                else:
                    claimed = _claim(seat, fields, environ)
                if isinstance(claimed, str):
                    said, claimed = default_seat.unsure_line(seat, claimed), None
    if claimed is None:
        warn(said)
        return _plain(args, environ, offer)
    taken = _finish(seat, resolve(as_seat, environ=environ), claimed, None,
                    environ, warn, offer)
    warn(default_seat.taken_line(seat))
    return taken


def named_seat_start(args: argparse.Namespace, in_tmux: bool,
                     environ: Mapping[str, str] | None = None,
                     warn: Callable[[str], None] = _warn,
                     offer: Offer = _offer) -> SeatStart:
    """A NAMED launch of the seat word (`session start <word> [--resume
    ID]`, with or without the vendor's `-n`): the seat's own check decides,
    never the front door's survey alone, because the claim counts (a
    holder still in its start race) and the narrow own-pane rule applies.

    THE ORDER, in this one place (N6):

    1. resolve (it writes nothing: every refusal as today, before anything
       is written; a vendor's preflight, a child, runs in it);
    2. the gate (the box): it decides the LINE only;
    3. a FAILED gate first reads who holds the seat, read-only - no lock,
       no mkdir (N4) - so a held seat, or one that cannot be checked,
       writes nothing;
    4. otherwise, under the seat's lock, the check again and, on a FREE
       seat, the claim (N1, ruled (B): a failed gate takes it too, and its
       line says it holds the seat but cannot hear yet);
    5. with the lock let go, the home-folder offer (`offer`), then the
       mint, then the claim again with the minted id. A launch refused in
       3 or 4 is asked nothing.

    What a HELD seat means (Q3, Q16a, N2, N3: one line, the holder's):
    `--allow-second-holder` starts beside it with the door's override line
    and takes no claim; a hand launch is refused, exit 3, with the door's
    line; a spawner's `-n` launch starts plain with `HELD`. A check that
    cannot run launches as named with the named `UNSURE` line and takes no
    claim (Q17); beside a failed gate, both lines print (B2)."""
    environ = os.environ if environ is None else environ
    seat = default_seat.word()
    launch = resolve(args, environ=environ)
    hand = not holders.names_the_seat(launch.cli_args)
    allowed = bool(args.allow_second_holder)
    direct = not in_tmux
    passed = default_seat.gate(seat, environ)
    if args.dry_run:
        return _named_dry_run(seat, args, launch, passed, hand, allowed,
                              default_seat.check(seat, environ, direct=direct), environ)
    unsure = ""
    holder = claimed = resumed = None
    if not passed.ok:
        found = default_seat.check(seat, environ, direct=direct)
        holder, unsure = found.holder, found.unmeasured
    if holder is None and not unsure:
        with holders.locked(seat, environ, wait=default_seat.SEAT_LOCK_WAIT_S) as lock:
            if not lock.ok:
                unsure = lock.why
            else:
                found = default_seat.check(seat, environ, direct=direct)
                holder, unsure = found.holder, found.unmeasured
                if holder is None and not unsure:
                    # An unkeyed resume keeps its own id (the vendor picks
                    # it when none was named: `--continue`, or the picker,
                    # and the claim names none).
                    if launch.resume is not None:
                        resumed = launch.resume.session_id or None
                    via = (default_seat.VIA_NAMED_RESUME if launch.resume is not None
                           else default_seat.VIA_NAMED)
                    try:
                        fields = default_seat.claim_fields(
                            resumed, os.getpid(), found.procs, environ, via=via)
                    except OSError as error:
                        # Q17 holds for the fields as for the write: no
                        # claim, and the launch goes ahead as named.
                        claimed = _unwritten(error)
                    else:
                        claimed = _claim(seat, fields, environ)
                    if isinstance(claimed, str):
                        unsure, claimed = claimed, None
    if holder is not None:
        return _respect(seat, args, launch, holder, hand, allowed, environ, warn, offer)
    if claimed is not None:
        taken = _finish(seat, launch, claimed, resumed, environ, warn, offer)
        warn(default_seat.taken_line(seat) if passed.ok
             else default_seat.named_gate_line(seat, passed, holds=True))
        return taken
    if not passed.ok:
        warn(default_seat.named_gate_line(seat, passed, holds=False))
    warn(default_seat.named_unsure_line(seat, unsure))
    launch, noticed = offer(launch)
    return SeatStart(launch, mint(launch), noticed=noticed)


def door_start(args: argparse.Namespace, launch: Launch, in_tmux: bool,
               warn: Callable[[str], None] = _warn,
               offer: Offer = _offer) -> tuple[holders.Door | None, SeatStart | None]:
    """THE FRONT DOOR for a named agent that is not the seat word: (the
    door, the claimed start or None).

    THE NAME everything below is kept under is the agent's, or the seat's
    when the launch names one (`--seat`; `seat_role.claim_key`): the door
    reads that name's claim and sidecars, and the lock and the claim are
    that name's files. A seat's claim also records the agent it runs.

    The door does not apply to a plain session with no seat or a spawner's
    `-n` launch: (None, None). A dry run reads the door (the claim and the sidecars,
    under the narrow own-pane rule) and takes no lock, writes nothing. A
    live launch takes the AGENT's lock (`holders.locked`) and, under it,
    runs the door: a measured live holder refuses (exit 3), or with
    `--allow-second-holder` starts beside it and takes no claim. A free
    agent is claimed for this pid (`via` the front door) before the lock is
    let go; then the home-folder offer, the mint and the claim again with
    the minted id (`_finish`). The door's rule is fail OPEN, loudly: a lock
    that cannot be had, a claim that cannot be written, or a name that
    cannot carry one warns once and launches with no claim, and a door
    that could not measure warns once (`enforce`) and takes none."""
    seat_named = getattr(args, "seat", None)
    agent = seat_role.claim_key(launch.agent.name, seat_named)
    environ = launch.environ
    direct = not in_tmux
    allowed = bool(args.allow_second_holder)
    if args.dry_run:
        door = front_door(agent, launch.cli_args, environ, direct=direct)
        if door is not None and door.unmeasured:
            warn(f"the second-holder check could not run: {door.unmeasured}")
        return door, None
    if not agent or holders.names_the_seat(launch.cli_args):
        return None, None
    try:
        holders.claim_paths(agent, environ)
    except ValueError as error:
        door = front_door(agent, launch.cli_args, environ, direct=direct)
        enforce(door, allowed, warn=warn)
        if not door.held and not door.unmeasured:
            warn(_no_claim_line(agent, str(error)))
        return door, None
    table = _once(procs.table)
    resumed = (launch.resume.session_id or None) if launch.resume is not None else None
    with holders.locked(agent, environ) as lock:
        door = front_door(agent, launch.cli_args, environ, table=table, direct=direct)
        enforce(door, allowed, warn=warn)
        if door.held or door.unmeasured:
            return door, None
        if not lock.ok:
            claimed = lock.why
        else:
            try:
                fields = default_seat.claim_fields(resumed, os.getpid(), table(), environ,
                                                   via=default_seat.VIA_DOOR)
                if seat_named:
                    # A seat's claim says which agent holds it; the file's
                    # name is the seat.
                    fields = {**fields, "agent": launch.agent.name or None,
                              "seat": seat_named}
            except Exception as error:   # noqa: BLE001 - fail open on ANY failure, loudly
                claimed = (_unwritten(error) if isinstance(error, OSError)
                           else f"the process table could not be read ({error})")
            else:
                claimed = _claim(agent, fields, environ)
    if isinstance(claimed, str):
        warn(_no_claim_line(agent, claimed))
        return door, None
    return door, _finish(agent, launch, claimed, resumed, environ, warn, offer)


def claim_line(args: argparse.Namespace, launch: Launch) -> str | None:
    """The dry run's `claim:` line for a hand launch that names a seat: the
    seat and the file a live launch would write. None for any other launch
    (no `--seat`, or a spawner's `-n`): its report is as it was."""
    seat_named = getattr(args, "seat", None)
    if not seat_named or holders.names_the_seat(launch.cli_args):
        return None
    try:
        _lock, path = holders.claim_paths(seat_named, launch.environ)
    except ValueError as error:
        return f"claim:    (none: {error})"
    return (f"claim:    {seat_named}  ({path}: a live hand launch takes it before the "
            "vendor starts; --seat names it)")


def _no_claim_line(agent: str, why: str) -> str:
    """The front door's one fail-open line when a free agent's claim cannot
    be taken."""
    return (f"{agent}'s claim could not be taken ({why}) -- launching with no claim, "
            "so a second launch starting now is not held off")


def _once(table: Callable[[], dict]) -> Callable[[], dict]:
    """TABLE, read at most once: the door and the claim share one read."""
    read: dict = {}

    def once() -> dict:
        if "procs" not in read:
            read["procs"] = table()
        return read["procs"]
    return once


def _respect(seat: str, args: argparse.Namespace, launch: Launch, holder, hand: bool,
             allowed: bool, environ: Mapping[str, str],
             warn: Callable[[str], None], offer: Offer = _offer) -> SeatStart:
    """A named seat-word launch that met a live holder: beside it (the
    flag), refused (a hand launch, exit 3, asked nothing), or plain with
    `HELD` (`-n`). A launch that goes ahead is offered the work folder
    before its mint."""
    door = default_seat.door_for(seat, holder)
    if allowed:
        warn(door.override())
        launch, noticed = offer(launch)
        return SeatStart(launch, mint(launch), noticed=noticed)
    if hand:
        raise LaunchError(door.refusal(), code=EXIT_HELD)
    warn(default_seat.held_line(seat, holder))
    return _plain(argparse.Namespace(**{**vars(args), "agent": NO_AGENT}), environ, offer)


def _named_dry_run(seat: str, args: argparse.Namespace, launch: Launch, passed, hand: bool,
                   allowed: bool, found, environ: Mapping[str, str]) -> SeatStart:
    """What a live named seat-word launch WOULD do, read-only (N7)."""
    if found.holder is not None:
        door = default_seat.door_for(seat, found.holder)
        if allowed:
            line = f"seat:     a live launch would start ANYWAY: {door.override()}"
        elif hand:
            line = f"seat:     a live launch would REFUSE (exit {EXIT_HELD}): {door.refusal()}"
        else:
            plain = _plain(argparse.Namespace(**{**vars(args), "agent": NO_AGENT}), environ)
            said = default_seat.held_line(seat, found.holder)
            return plain._replace(line=default_seat.dry_run_line(seat, said))
    elif found.unmeasured:
        said = ([default_seat.named_gate_line(seat, passed, holds=False)]
                if not passed.ok else [])
        said.append(default_seat.named_unsure_line(seat, found.unmeasured))
        line = ("seat:     not checked: a live launch starts as named, takes no claim and "
                f"says: {' / '.join(said)}")
    elif passed.ok:
        line = default_seat.dry_run_line(seat, None)
    else:
        line = (f"seat:     {seat}, the default seat: a live launch takes it and says: "
                f"{default_seat.named_gate_line(seat, passed, holds=True)}")
    return SeatStart(launch, mint(launch), line)


def _no_offer(launch: Launch) -> tuple[Launch, bool]:
    return launch, False


def _plain(args: argparse.Namespace, environ: Mapping[str, str],
           offer: Offer = _no_offer) -> SeatStart:
    """Resolve as ARGS name it, offer the work folder, mint."""
    launch, noticed = offer(resolve(args, environ=environ))
    return SeatStart(launch, mint(launch), noticed=noticed)


def _claim(seat: str, fields: dict, environ: Mapping[str, str]) -> dict | str:
    """Under the seat's lock, a free seat: write the claim for this pid.
    Returns the claim, or why it could not be written (the caller starts
    plain, or launches as named: nothing is resolved or minted for the
    seat then). This write, before the mint, is what closes the start
    race; a refusal or a Ctrl-C after it ends this launcher, and the claim
    goes stale with its pid."""
    try:
        holders.write_claim(seat, fields, environ)
    except OSError as error:
        return _unwritten(error)
    return fields


def _unwritten(error: OSError) -> str:
    """Why the seat's claim could not be written, for the caller's line."""
    return f"the claim could not be written ({error.strerror or error})"


def _finish(seat: str, launch: Launch, fields: dict, session_id: str | None,
            environ: Mapping[str, str], warn: Callable[[str], None],
            offer: Offer) -> SeatStart:
    """After the claim, with SEAT's lock let go (the default seat's, or a
    named agent's at the front door): the home-folder offer, the mint, then
    the claim again with the minted id."""
    launch, noticed = offer(launch)
    minted = mint(launch)
    claim = _record_id(seat, fields, minted, session_id, fields["pid"], environ, warn)
    return SeatStart(launch, minted, None, claim, noticed, seat)


def _record_id(seat: str, fields: dict, minted, session_id: str | None, pid: int,
               environ: Mapping[str, str], warn: Callable[[str], None]) -> dict:
    """Rewrite the claim with the minted id, when the mint made one here (an
    unkeyed resume keeps its own). It runs after the claim's lock was let go (the home-folder
    question sits between them), so it takes the lock again and writes only
    while the claim still names this launcher.
    Returns the claim as it stands."""
    if not isinstance(minted, SessionIdentity) or minted.session_id == session_id:
        return fields
    rewritten = {**fields, "sessionId": minted.session_id}
    why = None
    with holders.locked(seat, environ, wait=default_seat.SEAT_LOCK_WAIT_S) as lock:
        if not lock.ok:
            why = lock.why
        else:
            try:
                now = holders.read_claim(seat, environ)
            except holders.ClaimUnreadable as error:
                now, why = None, str(error)
            if why is None and (not now or (now.get("pid"), now.get("procStart")) != (
                    fields.get("pid"), fields.get("procStart"))):
                why = "the claim no longer names this launcher"
            if why is None:
                try:
                    holders.write_claim(seat, rewritten, environ)
                except OSError as error:
                    why = error.strerror or str(error)
    if why is not None:
        # The first claim stands: it holds the seat by this pid; only the
        # id is missing, and a reader finds it from the sidecar.
        if seat == default_seat.word():
            warn(f"the default seat's claim could not record the session id "
                 f"({why}); it still holds the seat by pid {pid}")
        else:
            warn(f"{seat}'s claim could not record the session id ({why}); "
                 f"it still holds {seat} by pid {pid}")
        return fields
    return rewritten


def _resumed(launch: Launch, in_tmux: bool, warn: Callable[[str], None] = _warn) -> None:
    """`RESUMED`: a '-' resume of a session born as the seat says it takes
    nothing, naming the live holder if one exists (B8, read-only). A '-'
    resume with no id (`--continue`, the picker) has no record to read."""
    if launch.resume is None or not launch.resume.session_id:
        return
    seat = default_seat.word()
    sid = launch.resume.session_id
    if not default_seat.born_as_seat(seat, sid, launch.environ):
        return
    found = default_seat.check(seat, launch.environ, direct=not in_tmux)
    warn(default_seat.resumed_line(seat, sid, found.holder))


__all__ = [
    "EXIT_HELD",
    "EXIT_INTERRUPTED",
    "EXIT_LAUNCH_FAILED",
    "EXIT_OK",
    "EXIT_USAGE",
    "LaunchError",
    "LaunchPlan",
    "assemble",
    "execute",
    "list_agents",
    "main",
    "mint",
    "parse_args",
    "prepare",
    "render_dry_run_report",
    "resolve",
]
