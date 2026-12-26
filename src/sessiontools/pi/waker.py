"""The pi seat's waker: pages a pi seat when mail arrives.

Runs as a child of the pi extension; each JSON line it prints becomes one
user turn. Exits when its stdin closes (the parent pi died).

The pager's own notes (the "listening" mail each `pager listen` arm sends
to its session's box, and their kin) are told, never paged: a Claude seat
never sees them as mail either. Only a note sessionmail PROVES is one
(`genuine_note`, a per-session MAC) is skipped; a bare `Pager-Note` header
can be forged, so an unproven one pages like any mail.

Deafness is announced, never silent: when `pager listen` cannot look
DEAF_AFTER times in a row, one line says so, once until it looks again.
"""

from __future__ import annotations

import argparse
import email.parser
import email.policy
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple, TextIO


class Mail(NamedTuple):
    message_id: str
    sender: str
    subject: str
    path: Path
    arrived: float = 0.0    # its file's mtime: when it was delivered


#: `pager listen` could not look this many times in a row: say so, once.
DEAF_AFTER = 3


_child: subprocess.Popen | None = None


def read_new(box: Path, told: set[str]) -> list[Mail]:
    found: list[tuple[float, str, Mail]] = []
    for folder in ("new", "cur"):
        d = Path(box) / folder
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for name in names:
            p = d / name
            try:
                if not p.is_file():
                    continue
                mtime = p.stat().st_mtime
                with p.open("rb") as fh:
                    msg = email.parser.BytesHeaderParser(policy=email.policy.default).parse(fh)
            except OSError:
                continue
            mid = str(msg.get("Message-ID") or "").strip()
            if not mid or mid in told:
                continue
            sender = " ".join(str(msg.get("From") or "").split())
            subject = " ".join(str(msg.get("Subject") or "").split())
            found.append((mtime, name, Mail(mid, sender, subject, p, mtime)))
    found.sort(key=lambda t: (t[0], t[1]))
    return [m for _, _, m in found]


def render(mails: list[Mail]) -> str:
    lines = [f"Mail for you ({len(mails)}):"]
    lines += [f"- {m.message_id} from {m.sender}: {m.subject}" for m in mails]
    lines.append("Read one with: message read MESSAGE-ID")
    return "\n".join(lines)


def deaf_line(code: int, times: int) -> str:
    text = (f"Mail may not wake you now: `pager listen` could not look {times} "
            f"times in a row (exit {code}). The waker keeps trying every 5 s. "
            "Until then read mail by hand: message list --unread")
    return json.dumps({"kind": "deaf", "ids": [], "text": text})


def note_checker(session: str) -> Callable[[Mail], bool] | None:
    """A test of whether a mail is the pager's own note, by sessionmail's one
    reader of `Pager-Note` (`genuine_note`), at the time the mail arrived.
    None when sessionmail is not installed beside us: then every mail pages,
    notes too, which is loud but never silent. The import is here, not at
    the top, so `import sessiontools` still reaches nothing outside the
    standard library."""
    try:
        from sessionmail.pager import genuine_note
    except ImportError:
        return None

    def is_note(m: Mail) -> bool:
        try:
            raw = Path(m.path).read_bytes()
            at = datetime.fromtimestamp(m.arrived, UTC)
            return genuine_note(raw, session, at) is not None
        except Exception:  # noqa: BLE001 - a mail we cannot prove pages
            return False

    return is_note


def page_line(mails: list[Mail]) -> str:
    return json.dumps(
        {"kind": "mail", "ids": [m.message_id for m in mails], "text": render(mails)}
    )


def load_told(path: Path) -> set[str]:
    try:
        text = Path(path).read_text()
    except OSError:
        return set()
    return {line.strip() for line in text.splitlines() if line.strip()}


def add_told(path: Path, ids: list[str]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        for i in ids:
            fh.write(i + "\n")


def _tell(box: Path, told_path: Path, out: TextIO,
          is_note: Callable[[Mail], bool] | None = None,
          on_page: Callable[[list[Mail]], None] | None = None) -> bool:
    """Page every new mail but the pager's own notes, which are told
    unpaged. True when a page was written (or handed to ON_PAGE).

    With no ON_PAGE the page line goes to OUT and the batch is told at
    once. With one, ON_PAGE gets the pages and the batch is told only after
    it returns: a driver that runs a whole turn on a page tells nothing it
    has not answered. If it raises, nothing in the batch is told and the
    exception propagates."""
    mails = read_new(box, load_told(told_path))
    notes = [m for m in mails if is_note is not None and is_note(m)]
    pages = [m for m in mails if m not in notes]
    if pages:
        if on_page is None:
            out.write(page_line(pages) + "\n")
            out.flush()
        else:
            on_page(pages)
    if mails:
        add_told(told_path, [m.message_id for m in mails])
    return bool(pages)


def serve(
    box: Path,
    told_path: Path,
    listen: Callable[[], int],
    out: TextIO,
    sleep: Callable[[float], None],
    rounds: int | None = None,
    is_note: Callable[[Mail], bool] | None = None,
    on_page: Callable[[list[Mail]], None] | None = None,
) -> int:
    """Page new mail each time `listen` says some came. With ON_PAGE (a
    driver that runs a turn per page) the box is looked at again after each
    page until nothing new is left, since mail that arrived during a long
    turn may have woken no listen."""
    while _tell(box, told_path, out, is_note, on_page) and on_page is not None:
        pass
    n = 0
    failed = 0    # could-not-look results in a row
    while rounds is None or n < rounds:
        n += 1
        code = listen()
        if code == 0:
            failed = 0
            if not _tell(box, told_path, out, is_note, on_page):
                sleep(1)
            elif on_page is not None:
                while _tell(box, told_path, out, is_note, on_page):
                    pass
        elif code in (2, 3):
            failed += 1
            if failed == DEAF_AFTER:
                out.write(deaf_line(code, failed) + "\n")
                out.flush()
            sleep(5)
        else:
            return code
    return 0


def watch_stdin(stream: TextIO, on_eof: Callable[[], None]) -> threading.Thread:
    def run() -> None:
        try:
            while stream.read(4096):
                pass
        except (OSError, ValueError):
            pass
        on_eof()

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def _listen() -> int:
    global _child
    env = dict(os.environ, SESSIONMAIL_PAGE_AGE_SECONDS="0")
    # Its stdout is our JSON stream to pi, and our stdin is pi's pipe:
    # the pager gets neither.
    try:
        _child = subprocess.Popen(["pager", "listen", "--quiet"], env=env,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    except OSError as exc:    # no `pager` on PATH: could not look, as exit 2
        print(f"waker: pager listen did not start: {exc}", file=sys.stderr, flush=True)
        return 2
    try:
        return _child.wait()
    finally:
        _child = None


def _on_eof() -> None:
    child = _child
    if child is not None:
        try:
            child.kill()
        except OSError:
            pass
    os._exit(0)


def main(argv: list[str] | None = None) -> int:
    from sessiontools import claude_code, settings

    ap = argparse.ArgumentParser(prog="python -m sessiontools.pi.waker")
    ap.add_argument("--box", type=Path)
    ap.add_argument("--told", type=Path)
    args = ap.parse_args(argv)
    sid = claude_code.session_id()
    if not sid:
        print("waker: no session id in the environment", file=sys.stderr)
        return 2
    box = args.box or Path.home() / ".mail" / "agents" / sid
    told = args.told or settings.session_dir(sid) / "pi" / "waker-told"
    is_note = note_checker(sid)
    if is_note is None:
        print("waker: no sessionmail here, so the pager's own notes page too",
              file=sys.stderr, flush=True)
    watch_stdin(sys.stdin, _on_eof)
    return serve(box, told, _listen, sys.stdout, time.sleep, is_note=is_note)


if __name__ == "__main__":
    sys.exit(main())
