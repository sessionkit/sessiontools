"""The birth atom: a new session announces itself, once, at launch.

The launch script runs this module after the identity block and before the
vendor. It reads `<session dir>/birth-cert.txt` (written by the key mint),
and sends a `Type: birth` message to the store's address with
`message send`, so it works wherever mail does. The id it prints goes to
`<session dir>/birth-atom`; a respawned pane replays its launch script and
finds that file, so a session has one birth.

A seat must never fail to start because a mail did not go: a birth that
did not go is one stderr line saying why, and exit 0. On a machine with no
box for the store there is nobody to tell: nothing is sent and nothing said.
"""

from __future__ import annotations

import argparse
import os
import pwd
import re
import shlex
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

PROG = "session start: birth atom"
MODULE = "sessiontools.start.boot_birth"
#: `-c`, not `-m`: under `-I` the module is imported from the installed
#: package, never from the session's working directory.
ENTRY = f"import sys; from {MODULE} import main; sys.exit(main())"

CERT_FILE = "birth-cert.txt"
BIRTH_ATOM_FILE = "birth-atom"
STORE = "sessionkit"
SEND_SECONDS = 10.0
SUCCEEDS_VAR = "SESSION_SUCCEEDS"
#: `message send` reads its From from these, the declared address first. The
#: launch script names no seat for an agent with none (a worker), so From
#: would be the session id, which the cert's agent never matches under
#: `--trust`; the birth names its Seat here then.
SENDER_VAR = "CLAUDE_CODE_AGENT"
ADDRESS_VARS = ("EMAIL", "TM_AGENT_ADDRESS")

CERT_MAGIC = "session-birth-v1"
SUBJECT_MAX = 69
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def read_cert(path) -> dict[str, str]:
    """The `key: value` lines after a first line that is exactly
    `session-birth-v1`; {} when the file is missing, unreadable or differs."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return {}
    lines = text.splitlines()
    if not lines or lines[0] != CERT_MAGIC:
        return {}
    cert: dict[str, str] = {}
    for line in lines[1:]:
        key, sep, value = line.partition(":")
        if sep and key.strip():
            cert[key.strip()] = value.strip()
    return cert


def model_of(argv: Sequence[object]) -> str | None:
    """The value of the LAST `--model X` or `--model=X` in ARGV, the one the
    vendor runs (an agent file's pin, then a launch's own); stops at `--`."""
    tokens = list(argv)
    found = None
    for i, token in enumerate(tokens):
        if not isinstance(token, str):
            continue
        if token == "--":
            break
        if token == "--model":
            nxt = tokens[i + 1] if i + 1 < len(tokens) else None
            if isinstance(nxt, str) and nxt:
                found = nxt
        elif token.startswith("--model=") and token[len("--model="):]:
            found = token[len("--model="):]
    return found


def succeeds_of(environ: Mapping[str, str], session_id: str) -> str | None:
    """SUCCEEDS_VAR's value when it is a lower-case uuid other than SESSION_ID."""
    value = environ.get(SUCCEEDS_VAR)
    if value and _UUID.match(value) and value != session_id:
        return value
    return None


def birth_fields(cert: Mapping[str, str], *, seat: str | None, user: str,
                 model: str | None, succeeds: str | None) -> dict[str, str] | None:
    """The birth headers in order; None when the cert is short or no seat."""
    session_id = cert.get("session-id", "")
    if not (session_id and cert.get("pubkey") and cert.get("born") and cert.get("machine")):
        return None
    if not _UUID.match(session_id):
        return None
    seat = seat or cert.get("agent") or None
    if not seat:
        return None
    fields = {
        "Type": "birth",
        "Atom-Type": "birth",
        "Name": session_id[:8],
        "Session-Id": session_id,
        "Seat": seat,
        "Host": cert["machine"],
        "User": user,
        "Born": cert["born"],
        "Pubkey": cert["pubkey"],
    }
    if succeeds:
        fields["Succeeds"] = succeeds
    if model:
        fields["Model"] = model
    fields["Project"] = STORE
    fields["Store"] = f"{STORE}-store"
    return fields


def birth_subject(fields: Mapping[str, str]) -> str:
    """`Birth: SEAT NAME on HOST`, cut to 69 characters."""
    text = f"Birth: {fields['Seat']} {fields['Name']} on {fields['Host']}"
    return text[:SUBJECT_MAX]


def no_store(run=subprocess.run) -> bool:
    """This machine has no box for the store: `message path` says so by its
    exit 2, or there is no `message`. Any other trouble is told, not hidden."""
    try:
        return run(["message", "path", STORE], stdin=subprocess.DEVNULL,
                   capture_output=True, text=True, timeout=SEND_SECONDS).returncode == 2
    except FileNotFoundError:
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def store_address(run=subprocess.run) -> str | None:
    """`sessionkit@<postconf myhostname>`; None when it cannot be had."""
    try:
        done = run(["postconf", "-h", "myhostname"], stdin=subprocess.DEVNULL,
                   capture_output=True, text=True, timeout=SEND_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    host = (done.stdout or "").strip()
    if not host or " " in host or "@" in host or any(c.isspace() for c in host):
        return None
    return f"{STORE}@{host}"


def sender_environ(environ: Mapping[str, str], seat: str) -> dict[str, str]:
    """ENVIRON for `message send`, with SEAT as SENDER_VAR when it names
    none. A declared address (ADDRESS_VARS) still decides the From address;
    SENDER_VAR names the seat, and so the From's display name. Without it
    a plus seat, whose launch declares EMAIL, went From its session id
    title-cased (`2572703E-3967-... <github+maintainer@...>`)."""
    env = dict(environ)
    if not (env.get(SENDER_VAR) or "").strip():
        env[SENDER_VAR] = seat
    return env


def send_birth(session_dir: str, *, seat: str | None, model: str | None,
               environ: Mapping[str, str], run=subprocess.run) -> tuple[str | None, str]:
    """Send the birth once: (its message id, ""), or (None, why not). The why
    is "" when a birth-atom already holds one (a replay, not a failure), or
    when this machine has no box for the store."""
    atom_path = Path(session_dir) / BIRTH_ATOM_FILE
    try:
        if atom_path.stat().st_size > 0:
            return None, ""
    except OSError:
        pass
    cert = read_cert(Path(session_dir) / CERT_FILE)
    if not cert:
        return None, f"no {CERT_FILE} in {session_dir}"
    try:
        user = pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return None, f"no user name for uid {os.getuid()}"
    fields = birth_fields(cert, seat=seat, user=user, model=model,
                          succeeds=succeeds_of(environ, cert.get("session-id", "")))
    if fields is None:
        return None, f"{CERT_FILE} lacks a field a birth needs"
    if no_store(run):
        return None, ""
    address = store_address(run)
    if address is None:
        return None, "postconf named no host for the store's address"
    argv = ["message", "send", address, "-s", birth_subject(fields), "--no-body"]
    for name, value in fields.items():
        argv += ["--header", f"{name}: {value}"]
    try:
        done = run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                   timeout=SEND_SECONDS, env=sender_environ(environ, fields["Seat"]))
    except (OSError, subprocess.SubprocessError) as error:
        return None, f"message send failed ({type(error).__name__})"
    if done.returncode != 0:
        last = (done.stderr or "").strip().splitlines()[-1:]
        return None, f"message send exit {done.returncode}" + (f": {last[0]}" if last else "")
    ids = [ln.strip() for ln in (done.stdout or "").splitlines() if ln.startswith("<")]
    if not ids:
        return None, "message send printed no id"
    atom_path.write_text(ids[-1] + "\n", encoding="utf-8")
    return ids[-1], ""


def render_birth_atom_call(session_dir: str, argv: Sequence[object], *,
                           seat: str | None, keyed: bool,
                           python: str | None = None) -> str:
    """The script lines: the soft send when KEYED, then the unset. SESSION_DIR
    is the launch record's, already shell-quoted (plan.py), so it goes in as
    it is, as render_identity_call passes it."""
    unset = f"unset {SUCCEEDS_VAR}"
    if not keyed:
        return unset
    python = python or sys.executable
    parts = [shlex.quote(python), "-I", "-c", shlex.quote(ENTRY), "--dir", session_dir]
    if seat:
        parts += ["--seat", shlex.quote(seat)]
    model = model_of(argv)
    if model:
        parts += ["--model", shlex.quote(model)]
    return "\n".join([
        f"# birth atom: this session announces itself -> <session dir>/{BIRTH_ATOM_FILE}",
        " ".join(parts) + " || :",
        unset,
    ])


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog=MODULE, add_help=True)
    parser.add_argument("--dir", required=True, help="the session directory")
    parser.add_argument("--seat", default=None)
    parser.add_argument("--model", default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, environ: Mapping[str, str] | None = None) -> int:
    """Always 0: a birth that did not go is a stderr line, never a failed start."""
    try:
        args = parse_args(list(sys.argv[1:] if argv is None else argv))
        environ = os.environ if environ is None else environ
        _sent, why = send_birth(args.dir, seat=args.seat or None,
                                model=args.model or None, environ=environ)
        if why:
            print(f"{PROG}: not sent ({why})", file=sys.stderr)
    except SystemExit:
        print(f"{PROG}: bad arguments; not sent", file=sys.stderr)
    except Exception as error:  # noqa: BLE001 - a birth never costs a session
        print(f"{PROG}: not sent ({type(error).__name__}: {error})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
