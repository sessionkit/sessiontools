"""`session start`'s own flags and the position trap.

ARGUMENT SHAPE. Launcher flags go BEFORE the agent name; everything
AFTER it is handed on verbatim - bare words become the first message,
vendor flags reach the vendor. Past the agent name the launcher competes
for no part of the vendor's flag namespace, which is what makes "the
launcher never overloads a vendor flag" structural. `allow_abbrev=False`
keeps argparse from quietly claiming `--dry` for `--dry-run`.

Two flags of the old launcher are gone:
`--identity-from-env` and `--window-name`,
neither with a caller. `session start alice --window-name x` is therefore
vendor passthrough now, not the position trap.

The tmux flags are parsed here, so the position trap and the
`--switch`-without-tmux refusal are exactly the old ones; the placement
itself is `placement`. A resume token is claude's own flag, passed on
verbatim; `resume.detect_resume` observes it.
"""

from __future__ import annotations

import argparse
import sys

from sessiontools.start.agents import DEFAULT_AGENTS_DIR, NO_AGENT
from sessiontools.start.errors import PROG

# claude's own resume spellings (`-r, --resume [value]`, `-c, --continue`):
# passthrough the launcher OBSERVES to add what claude cannot do for itself
# (`resume`).
RESUME_TOKENS = frozenset({"--resume", "-r", "--continue", "-c"})


def build_parser() -> argparse.ArgumentParser:
    """The launcher's own flag surface - deliberately tiny: every
    flag here is a name taken OUT of the vendor's namespace."""
    parser = argparse.ArgumentParser(
        prog=PROG,
        allow_abbrev=False,
        description="Launch a coding-agent session from an agent markdown "
                    "file -- or, with no agent named, the host's default seat "
                    "when it is free, else a plain vendor session.",
        epilog=(
            "Launcher flags go BEFORE the agent name. Everything after the "
            "agent name is passed on verbatim: bare words become the initial "
            "message, vendor flags reach the vendor. With no agent at all, "
            "`session start` takes the host's default seat, the one session "
            "named for the vendor (`session agent default` prints the name), "
            "when no live session holds it and it can hear (macOS, its box "
            "found). Otherwise it launches a plain vendor session (a minted "
            "session id, no agent file, no key) and says why on one line. "
            "`-` is always plain: write the agent as `-` for that, or when a "
            "message or vendor flags must follow it."
        ),
    )
    parser.add_argument(
        "agent", nargs="?", default=None,
        help="agent name, resolved to <agents-dir>/<name>.md or "
             "<agents-dir>/<name>/<name>.md (agents-dir: $AGENTS_DIR, else "
             f"the agent leaf's config/ (on a fresh host, before it exists), else {DEFAULT_AGENTS_DIR}); omit it for the default seat (plain when "
             "it is held or cannot hear), or write `-` for a plain vendor "
             "session with no agent file")
    parser.add_argument(
        "rest", nargs=argparse.REMAINDER, metavar="...",
        help="initial message words and/or vendor flags, passed on verbatim")
    parser.add_argument(
        "--directory", metavar="DIR", default=None,
        help="run the session in DIR (the launch script cd's there); beats "
             "the agent's own `start: directory:`, which beats the "
             "directory the command was typed in")
    parser.add_argument(
        "--list-agents", action="store_true",
        help="print the agent names this launcher can resolve, one per "
             "line, and exit -- the same <agents-dir> `agent` resolves "
             "from, so a picker cannot offer a name that will not start; "
             "the default seat's built-in, when no file shadows it, reads "
             "NAME<TAB>built in (the first field is always the name)")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="print the full vendor command with per-flag provenance and "
             "execute nothing: no launch, no session directory, no key "
             "minted, no secret resolved (the agent file's own context "
             "generators do run: their output is the command)")
    parser.add_argument(
        "--idle", action="store_true",
        help="run no context generators: the session boots self-directed "
             "and waits; with an agent file, the first message is one line "
             "telling the agent to boot from it, and with none, nothing is "
             "injected (front matter: start: idle: true)")
    parser.add_argument(
        "--converse", action="store_true",
        help="voice mode: tell the agent this session can speak; a "
             "capability, not an order to speak first (front matter: "
             "start: converse: true)")
    parser.add_argument(
        "--keyed", action="store_true",
        help="mint a fresh Ed25519 session key and derive the session ID "
             "from it (front matter: start: keyed: true)")
    parser.add_argument(
        "--key-label", metavar="NAME", default=None,
        help="label the minted key with NAME instead of the agent name: it is "
             "session-key-init's --agent-name -- the principal in the signers "
             "registry (git's allowed_signers), the name printed beside a "
             "verified signature. A spawner passes the seat's mail address "
             "(voicemode+super) so signature and author agree. Only with --keyed")
    parser.add_argument(
        "--seat", metavar="SEAT", default=None,
        help="the seat this session takes (project+role, e.g. voicemode+super): "
             "written with the agent's name to <session dir>/settings/session.json "
             "at birth, so `session settings` reads the seat's layer. A spawner "
             "passes it; an agent's name is not a seat. On a hand launch (no "
             "claude -n/--name) the seat is also the claim: a second start for "
             "the same seat is refused, exit 3, and the session is told who it "
             "is (SESSION_SEAT; with a plus, EMAIL and a git identity)")
    parser.add_argument(
        "--subscribe", metavar="BOX", action="append", default=None,
        help="subscribe the session to BOX from its birth: added to "
             "SESSIONMAIL_SUBSCRIBE, after the agent file's own value, before "
             "the launch copies it into the session's settings. Repeat it for "
             "more boxes; not with a resume, which has no birth")
    parser.add_argument(
        "--first-message-file-over", metavar="BYTES", type=int, default=None,
        help="carry an initial message longer than BYTES in a 0600 file and "
             "pass a pointer instead, keeping it out of world-readable `ps` "
             "(0 = always; front matter: start: first-message-file-over:)")
    # The pane's re-entry path: a tmux placement moves the
    # bare first-message words into a 0600 file and the pane's line names it
    # here, so no word sits in `ps` or `pane_start_command`. Internal, so
    # hidden from --help; still an option string, so the position trap
    # covers it. Its refusals, each exit 2, are `pane.read_message_file`'s
    # and `plan.resolve`'s.
    parser.add_argument(
        "--first-message-file", metavar="PATH", default=None, help=argparse.SUPPRESS)
    # The pane's re-entry path, its other half: the outer launcher writes the
    # values of the agent file's `environment: inherit:` names that ITS
    # environment holds to a 0600 file, and the pane's line names it here,
    # since a pane's own environment is the tmux server's. Internal and
    # hidden, as above; its refusals are `pane.read_inherit_file`'s.
    parser.add_argument(
        "--inherit-file", metavar="PATH", default=None, help=argparse.SUPPRESS)
    parser.add_argument(
        "--allow-second-holder", action="store_true",
        help="launch even though a live session already holds this agent: "
             "without it, a hand launch (no claude -n/--name) of "
             "an agent a live Claude Code session runs is refused, exit 3, "
             "naming the holder and its age; a named launch of the default "
             "seat starts beside its holder and takes no claim (a bare start "
             "ignores it)")
    # NOT --tmux: claude ships a --tmux flag, and the launcher never shadows
    # a vendor flag (tests/test_start_args.py holds the collision guard).
    parser.add_argument(
        "--in-tmux", action="store_true",
        help="place the session in a tmux window instead of exec-ing in "
             "place (the old launcher's --tmux, renamed: claude owns --tmux). "
             "With no --tmux-target SESSION, --project or agent-file session, "
             "the window goes in the seat's own session (its claim's name), "
             "created if missing, inside tmux or out")
    parser.add_argument(
        "--tmux-target", metavar="SESSION[:WINDOW]",
        help="tmux session (matched by EXACT name) and optional window name "
             "to place into; implies --in-tmux. With no SESSION, --project or "
             "agent-file session, the window goes in the seat's own session "
             "(its claim's name), created if missing, inside tmux or out. The "
             "window is named after the agent unless WINDOW is given; "
             "SESSION:WINDOW replaces the old launcher's window-name flag, "
             "which is gone")
    parser.add_argument(
        "--project", metavar="P",
        help="place the window in tmux session P (each . and : made _), for a "
             "worker in a clone or a worktree of project P; implies --in-tmux")
    parser.add_argument(
        "--parent", metavar="ADDRESS",
        help="the address recorded as this session's parent (who started it); "
             "default: the calling session's own address, else `message "
             "address` here")
    parser.add_argument(
        "--switch", action="store_true",
        help="switch the tmux client to the new window after placing it")
    parser.add_argument(
        "--no-switch", action="store_true",
        help="never switch the tmux client, even from an interactive "
             "terminal inside tmux")
    parser.add_argument(
        "--wait", action="store_true",
        help="after placing the window, wait until its session starts and "
             "say how it went on one line: exit 0 up, 4 a dialog before the "
             "session (the trust dialog or the MCP approval, named with the "
             "keys that answer it; none are sent), 5 a slow start (no sign "
             "of it after 60 s), 6 the pane closed or died first. Only with "
             "--in-tmux or --tmux-target")
    parser.add_argument(
        "--trust", action="store_true",
        help="answer Claude Code's trust dialog of the window it placed: "
             "Down, then Enter, once, when the dialog names the window's own "
             "folder (it writes no byte of ~/.claude.json); implies --wait. "
             "Exit 4 when it could not. Only with --in-tmux, --tmux-target "
             "or --project, and a claude session")
    return parser


def launcher_option_strings(parser: argparse.ArgumentParser | None = None) -> set[str]:
    """Every option string the launcher owns, read off the parser - derived,
    never listed, so a new flag inherits the position trap for free."""
    parser = build_parser() if parser is None else parser
    return {option for action in parser._actions for option in action.option_strings}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse a launcher command line; pure. Two refusals live HERE, exit 2,
    because their failure mode is an ACTION:

    THE POSITION TRAP. `session start alice
    --dry-run` would pass --dry-run to the vendor and perform the LIVE
    launch the operator asked not to have. A launcher flag after the agent
    name is refused, naming the corrected form. -h/--help are exempt: every
    vendor owns them too, and `session start alice --help` reaching `claude
    --help` is harmless.

    --switch/--no-switch/--parent/--wait WITHOUT A TMUX LAUNCH: accepted-and-inert
    is the forbidden shape.
    """
    parser = build_parser()
    if argv is None:
        argv = sys.argv[1:]
    # An empty argv is a launch, not an error: a bare `session start` takes
    # the default seat, or starts plain with one line (`start.bare_start`).
    args = parser.parse_args(argv)
    # The line as ENTERED: the launch record's `launch_command`,
    # carried on the namespace because every road to the plan carries it.
    args.entered_argv = list(argv)
    owned = launcher_option_strings(parser) - {"-h", "--help"}
    for token in args.rest:
        if not token.startswith("-"):
            continue
        name = token.split("=", 1)[0]
        if name in owned:
            agent = args.agent or NO_AGENT
            parser.error(
                f"{token!r} after the agent name {agent!r} is vendor passthrough, "
                "not a launcher flag -- the launch would proceed with it handed "
                "to the vendor (for --dry-run: a LIVE launch you asked not to "
                "have).\n"
                f"  Did you mean:  {PROG} {name} {agent}\n"
                "Launcher flags go BEFORE the agent name; everything after "
                "it reaches the vendor verbatim.")
    if (args.switch or args.no_switch) and not (args.in_tmux or args.tmux_target or args.project):
        parser.error(
            "--switch/--no-switch decide tmux client focus after a tmux "
            "placement; without --in-tmux, --tmux-target or --project there "
            "is nothing to switch. Accepted-and-inert is this launcher's forbidden "
            "shape -- add --in-tmux, --tmux-target or --project, or drop "
            "the flag.")
    if args.parent is not None and not (args.in_tmux or args.tmux_target or args.project):
        parser.error(
            "--parent records who started the session of a window it placed; "
            "without --in-tmux, --tmux-target or --project there is no placement "
            "to record it on -- add --in-tmux, --tmux-target or --project, or "
            "drop the flag.")
    if args.wait and not (args.in_tmux or args.tmux_target or args.project):
        parser.error(
            "--wait waits for the session of a window it placed; without "
            "--in-tmux, --tmux-target or --project the session runs here, "
            "in place, and there is nothing to wait for -- add --in-tmux, "
            "--tmux-target or --project, or drop the flag.")
    if args.trust and not (args.in_tmux or args.tmux_target or args.project):
        parser.error(
            "--trust answers the trust dialog of a window it placed; without "
            "--in-tmux, --tmux-target or --project the session runs here, "
            "in place, and there is no window to answer in -- add --in-tmux, "
            "--tmux-target or --project, or drop the flag.")
    return args

