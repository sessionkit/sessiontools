"""The end atom: a session's end, sent once, at exit or by a sweep.

Three ways an end goes, one sender (`send_end`):

1. the SessionEnd hook (`hooks/session-info end`, verb `hook` here), from a
   detached child so the hook never waits on mail: how is `settled` when the
   settle marker is in the session dir, else `exited`;
2. the sweep at launch, after the birth (`render_sweep_call`, verb `sweep`):
   a session dir with a birth, no end and no live process gets an end,
   `killed` when the key reaper wrote its death cert, else `found-dead`;
3. the same sweep by hand, `session reap --ends`.

The end's Parent is the birth's Message-ID (`<session dir>/birth-atom`);
its own id goes to `<session dir>/end-atom`, so a session has one end. An
end that did not go is one stderr line, and exit 0.
"""

from __future__ import annotations

import argparse
import json
import os
import pwd
import re
import shlex
import subprocess
import sys
import time
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

from sessiontools.start import boot_birth
from sessiontools.start.boot_birth import (
    SEND_SECONDS,
    STORE,
    read_cert,
    sender_environ,
    store_address,
)

PROG = "session end"
MODULE = "sessiontools.end"
#: `-c`, not `-m`: under `-I` the module is imported from the installed
#: package, never from the session's working directory.
ENTRY = f"import sys; from {MODULE} import main; sys.exit(main())"

BIRTH_ATOM_FILE = "birth-atom"
END_ATOM_FILE = "end-atom"
CLAIM_FILE = "end-claim"
DEATH_FILE = "death-cert.txt"
DEATH_MAGIC = "session-death-v1"
SETTLED_FILES = ("settled", "park.json")
CLAIM_STALE_SECONDS = 600
GRACE_SECONDS = 300
TAIL_BYTES = 1048576

SUBJECT_MAX = 69
_UUID_ANY = re.compile(boot_birth._UUID.pattern.lstrip("^").rstrip("$"))


def birth_atom(session_dir) -> str | None:
    """The birth's Message-ID from `<dir>/birth-atom`; None when there is none."""
    try:
        text = (Path(session_dir) / BIRTH_ATOM_FILE).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    lines = text.splitlines()
    first = lines[0].strip() if lines else ""
    if first.startswith("<") and first.endswith(">"):
        return first
    return None


def has_end(session_dir) -> bool:
    """`<dir>/end-atom` exists and is not empty."""
    try:
        return (Path(session_dir) / END_ATOM_FILE).stat().st_size > 0
    except OSError:
        return False


def read_death(path) -> dict[str, str]:
    """The `key: value` lines after a first line that is exactly
    `session-death-v1`; {} when the file is missing, unreadable or differs."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return {}
    lines = text.splitlines()
    if not lines or lines[0] != DEATH_MAGIC:
        return {}
    death: dict[str, str] = {}
    for line in lines[1:]:
        key, sep, value = line.partition(":")
        if sep and key.strip():
            death[key.strip()] = value.strip()
    return death


def settled(session_dir) -> bool:
    """Any of SETTLED_FILES is in the dir."""
    return any(os.path.lexists(Path(session_dir) / name) for name in SETTLED_FILES)


def iso(ts: float) -> str:
    """Local time with its offset, to the second."""
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def model_from_transcript(path) -> str | None:
    """The model of the last assistant row in the transcript's last
    TAIL_BYTES; None when there is none or the file cannot be read."""
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - TAIL_BYTES))
            data = handle.read(TAIL_BYTES)
    except (OSError, TypeError, ValueError):
        return None
    for raw in reversed(data.splitlines()):
        try:
            row = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            continue
        if not isinstance(row, dict) or row.get("type") != "assistant":
            continue
        message = row.get("message")
        model = message.get("model") if isinstance(message, dict) else None
        if isinstance(model, str) and model and model != "<synthetic>":
            return model
    return None


def find_transcript(session_id: str, projects: Path) -> Path | None:
    """The session's transcript under PROJECTS, the first by name."""
    try:
        found = sorted(Path(projects).glob(f"*/{session_id}.jsonl"))
    except OSError:
        return None
    return found[0] if found else None


def end_fields(*, session_id: str, birth: str, ended: str, how: str,
               found_by: str | None = None, last_write: str | None = None,
               model: str | None = None) -> dict[str, str]:
    """The end headers, in order."""
    fields = {
        "Type": "end",
        "Atom-Type": "end",
        "Parent": birth,
        "Session-Id": session_id,
        "Ended": ended,
        "How": how,
    }
    if found_by:
        fields["Found-By"] = found_by
    if last_write:
        fields["Last-Write"] = last_write
    if model:
        fields["Model"] = model
    fields["Project"] = STORE
    fields["Store"] = f"{STORE}-store"
    return fields


def end_subject(seat: str, session_id: str, how: str, host: str) -> str:
    """`End: SEAT SHORT HOW on HOST`, cut to 69 characters."""
    return f"End: {seat} {session_id[:8]} {how} on {host}"[:SUBJECT_MAX]


def _make_claim(path: Path) -> bool:
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    return True


def claim(session_dir, now: float) -> bool:
    """Take `<dir>/end-claim`: True when this caller made it. A claim older
    than CLAIM_STALE_SECONDS is a dead sender's, and is taken once."""
    path = Path(session_dir) / CLAIM_FILE
    try:
        return _make_claim(path)
    except FileExistsError:
        pass
    except OSError:
        return False
    try:
        if path.stat().st_mtime >= now - CLAIM_STALE_SECONDS:
            return False
        path.unlink()
        return _make_claim(path)
    except OSError:
        return False


def _unclaim(session_dir) -> None:
    try:
        (Path(session_dir) / CLAIM_FILE).unlink()
    except OSError:
        pass


def send_end(session_dir, *, how: str, ended: str, sender_seat: str,
             found_by: str | None = None, last_write: str | None = None,
             model: str | None = None, environ: Mapping[str, str],
             run=subprocess.run, now: float | None = None) -> tuple[str | None, str]:
    """Send the end once: (its message id, ""), or (None, why not). The why is
    "" when an end is already there or another sender holds the claim."""
    birth = birth_atom(session_dir)
    if birth is None:
        return None, f"no {BIRTH_ATOM_FILE}"
    if has_end(session_dir):
        return None, ""
    cert = read_cert(Path(session_dir) / boot_birth.CERT_FILE)
    session_id = cert.get("session-id", "")
    host = cert.get("machine", "")
    if not (session_id and host):
        return None, f"no {boot_birth.CERT_FILE}"
    if not claim(session_dir, time.time() if now is None else now):
        return None, ""
    address = store_address(run)
    if address is None:
        _unclaim(session_dir)
        return None, "postconf named no host for the store's address"
    fields = end_fields(session_id=session_id, birth=birth, ended=ended, how=how,
                        found_by=found_by, last_write=last_write, model=model)
    subject = end_subject(cert.get("agent") or sender_seat, session_id, how, host)
    argv = ["message", "send", address, "-s", subject, "--no-body", "-r", birth]
    for name, value in fields.items():
        argv += ["--header", f"{name}: {value}"]
    try:
        done = run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                   timeout=SEND_SECONDS, env=sender_environ(environ, sender_seat))
    except (OSError, subprocess.SubprocessError) as error:
        _unclaim(session_dir)
        return None, f"message send failed ({type(error).__name__})"
    if done.returncode != 0:
        _unclaim(session_dir)
        last = (done.stderr or "").strip().splitlines()[-1:]
        return None, f"message send exit {done.returncode}" + (f": {last[0]}" if last else "")
    ids = [ln.strip() for ln in (done.stdout or "").splitlines() if ln.startswith("<")]
    if not ids:
        _unclaim(session_dir)
        return None, "message send printed no id"
    try:
        (Path(session_dir) / END_ATOM_FILE).write_text(ids[-1] + "\n", encoding="utf-8")
    finally:
        _unclaim(session_dir)
    return ids[-1], ""


def hook_end(session_dir, payload: Mapping[str, object], *, environ,
             run=subprocess.run, now: float | None = None) -> tuple[str | None, str]:
    """The SessionEnd path: a /clear or a subagent sends nothing."""
    if payload.get("reason") == "clear" or "agent_id" in payload:
        return None, ""
    how = "settled" if settled(session_dir) else "exited"
    ended = iso(time.time() if now is None else now)
    transcript = payload.get("transcript_path")
    model = model_from_transcript(transcript) if isinstance(transcript, str) else None
    cert = read_cert(Path(session_dir) / boot_birth.CERT_FILE)
    return send_end(session_dir, how=how, ended=ended, sender_seat=cert.get("agent", ""),
                    model=model, environ=environ, run=run, now=now)


def sweep_how(session_dir, now: float) -> tuple[str, str]:
    """(how, ended) for a session found with no process."""
    died = read_death(Path(session_dir) / DEATH_FILE).get("died")
    if settled(session_dir):
        how = "settled"
    elif died:
        how = "killed"
    else:
        how = "found-dead"
    return how, died or iso(now)


def live_ids(table: Mapping[int, object]) -> set[str]:
    """Every session id named in a process's command line."""
    ids: set[str] = set()
    for proc in table.values():
        command = getattr(proc, "command", None)
        if command:
            ids.update(_UUID_ANY.findall(command))
    return ids


def table_read(table: Mapping[int, object], self_pid: int) -> bool:
    """TABLE holds this process's own row, with its command: ps ran and its
    commands were read. An empty table (ps failed, timed out or was denied)
    proves no session dead, so the sweep must not read it as none live."""
    return bool(getattr(table.get(self_pid), "command", None))


def candidates(root: Path, live: set[str], now: float) -> list[Path]:
    """Session dirs under ROOT with a birth older than GRACE_SECONDS, no end,
    and no live process."""
    found: list[Path] = []
    try:
        entries = sorted(Path(root).iterdir())
    except OSError:
        return found
    for path in entries:
        if not path.is_dir() or path.name in live:
            continue
        if birth_atom(path) is None or has_end(path):
            continue
        try:
            born = (path / BIRTH_ATOM_FILE).stat().st_mtime
        except OSError:
            continue
        if born <= now - GRACE_SECONDS:
            found.append(path)
    return found


def _mtime(path) -> float | None:
    try:
        return Path(path).stat().st_mtime
    except OSError:
        return None


NO_TABLE = (f"{PROG}: the process table has no row for this process; "
            "no session can be proven dead, so none is swept")


def sweep(root: Path, *, found_by: str, environ, projects: Path,
          table: Mapping[int, object], run=subprocess.run,
          now: float | None = None,
          self_pid: int | None = None) -> list[tuple[str, str, str]]:
    """Send an end for each session under ROOT found dead: (short, how, id).
    It fails closed: a TABLE without this process's own row sends nothing."""
    now = time.time() if now is None else now
    sent: list[tuple[str, str, str]] = []
    if not table_read(table, os.getpid() if self_pid is None else self_pid):
        print(NO_TABLE, file=sys.stderr)
        return sent
    for path in candidates(root, live_ids(table), now):
        how, ended = sweep_how(path, now)
        transcript = find_transcript(path.name, projects)
        model = model_from_transcript(transcript) if transcript else None
        extra: dict[str, str] = {}
        if how == "found-dead":
            written = (_mtime(transcript) if transcript else None) or _mtime(path) or now
            extra = {"found_by": found_by, "last_write": iso(written)}
        atom, why = send_end(path, how=how, ended=ended, sender_seat=found_by,
                             model=model, environ=environ, run=run, now=now, **extra)
        if atom:
            sent.append((path.name[:8], how, atom))
        elif why:
            print(f"{PROG}: {path.name[:8]} not sent ({why})", file=sys.stderr)
    return sent


def detach() -> bool:
    """Fork: True in the parent; the child leaves the session and its fds."""
    if os.fork():
        return True
    os.setsid()
    null = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(null, fd)
    if null > 2:
        os.close(null)
    return False


def render_sweep_call(*, seat: str | None, keyed: bool, python: str | None = None) -> str:
    """The launch script's sweep lines, after the birth; "" when not KEYED."""
    if not keyed:
        return ""
    python = python or sys.executable
    parts = [shlex.quote(python), "-I", "-c", shlex.quote(ENTRY), "sweep", "--detach"]
    if seat:
        parts += ["--seat", shlex.quote(seat)]
    return "\n".join([
        "# end atoms: sweep this host for sessions found dead",
        " ".join(parts) + " || :",
    ])


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=PROG)
    verbs = parser.add_subparsers(dest="verb", required=True)
    hook = verbs.add_parser("hook")
    hook.add_argument("--dir", required=True)
    sweeper = verbs.add_parser("sweep")
    sweeper.add_argument("--seat", default=None)
    sweeper.add_argument("--detach", action="store_true")
    return parser


def _user() -> str:
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return str(os.getuid())


def main(argv: list[str] | None = None, *, stdin=None,
         environ: Mapping[str, str] | None = None, fork=detach,
         table=None, run=subprocess.run) -> int:
    """Always 0: an end that did not go is a stderr line."""
    forked = False
    try:
        args = _parser().parse_args(list(sys.argv[1:] if argv is None else argv))
        environ = os.environ if environ is None else environ
        if args.verb == "hook":
            try:
                payload = json.loads((stdin or sys.stdin).read())
            except (ValueError, OSError):
                return 0
            if not isinstance(payload, dict):
                return 0
            if fork is not None:
                if fork():
                    return 0
                forked = fork is detach
            _sent, why = hook_end(args.dir, payload, environ=environ, run=run)
            if why:
                print(f"{PROG}: not sent ({why})", file=sys.stderr)
        else:
            from sessiontools import procs, settings
            found_by = args.seat or environ.get("CLAUDE_CODE_AGENT") or _user()
            root = settings.sessions_root(environ)
            projects = Path.home() / ".claude" / "projects"
            if args.detach and fork is not None:
                if fork():
                    return 0
                forked = fork is detach
            if table is None:
                table = procs.table(commands=True)
            if not table_read(table, os.getpid()):
                print(NO_TABLE, file=sys.stderr)
                return 0
            sent = sweep(root, found_by=found_by, environ=environ, projects=projects,
                         table=table, run=run)
            for short, how, atom in sent:
                print(f"end sent: {short} {how} {atom}")
            if not sent:
                print("no session found dead")
    except SystemExit:
        print(f"{PROG}: bad arguments; not sent", file=sys.stderr)
    except Exception as error:  # noqa: BLE001 - an end never costs anything
        print(f"{PROG}: not sent ({type(error).__name__}: {error})", file=sys.stderr)
    if forked:
        os._exit(0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
