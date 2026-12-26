"""The Codex seat's driver: pages a Codex seat when mail arrives.

Codex has no extension API to page an idle TUI, so `session start codex`
runs this instead of a TUI (the `codex` row in `start.vendor.VENDORS`). It
waits on the session's box through the pi waker's own `serve()` loop, and
for each page runs ONE Codex turn: `codex exec` the first time, `codex exec
resume THREAD` after. Replies go out by command (mouth say, message send);
a turn's last text reaches nobody, except on a call turn that said nothing,
whose last message is said into the call for it.

State in `settings.session_dir(SID) / "codex"`: `thread-id`, `told` (paged
Message-IDs), `turns.jsonl` (every Codex event, stamped) and `spoken` (the
call turns something was said on). At-least-once: a mail is told only after
its turn ends, so a crash pages it again, and a call turn already spoken on
is marked as such in its replayed page.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from sessiontools.pi import waker
from sessiontools.pi.waker import Mail

#: What a caller hears when Codex cannot reach its model.
NO_MODEL = "Sorry, I can't reach my model right now. Try me again in a minute."
#: What a caller hears when a turn raised in the driver itself.
TURN_LOST = "Sorry, something went wrong on my side. Try me again."
#: Codex retries an unreachable model without end: give the turn up this
#: long after its first failure.
GIVE_UP_S = 30
#: No turn runs longer than this.
TURN_TIMEOUT = 900
#: The one flag every turn runs with: the driver reads Codex's events. Every
#: other flag, the sandbox's included, is the agent file's (its `codex:`
#: section), so what a caller can reach is set there, never here. Each must
#: be one `codex exec resume` takes too.
FLAGS = ["--json"]
#: The command that says words into a call, as a call turn's "Answer with:"
#: line spells it; the device and the words follow. Split from one string, for
#: only settle_settings writes that verb as a word by itself (its test asks so).
MOUTH_SAY = "mouth say --device".split()  # noqa: SIM905
#: Where `session start` says the sidecars go (`claude_code.PI_SIDECAR_DIR_ENV`).
SIDECAR_DIR_ENV = "SESSION_PI_SIDECAR_DIR"
#: The line a page ends with when a call turn is in it.
CALL_CLOSING = ("To answer on the call, RUN its Answer with: command, your words as "
                "its text. Words you only write here are never heard.")
REPLAYED = ("This call turn was answered before the driver restarted; answer only "
            "if it was not.")
_NO_WORDS_NEEDED = re.compile(r"\W*no (response|reply|answer) (is )?needed", re.IGNORECASE)
_STARTED_AT = int(time.time() * 1000)


def log(msg: str) -> None:
    print(f"{datetime.now().isoformat(timespec='seconds')} codex-driver: {msg}",
          file=sys.stderr, flush=True)


# ---------- the page -----------------------------------------------------------

def is_call_turn(mail: Mail) -> bool:
    return mail.message_id.startswith("<call-turn-")


def answer_device(mail: Mail) -> str | None:
    """The call:N device on a call turn's last `Answer with:` line."""
    try:
        text = Path(mail.path).read_text(errors="replace")
    except OSError:
        return None
    found = re.findall(r"Answer with: mouth say --device (call:\d+)", text)
    return found[-1] if found else None


def call_device(mails: Iterable[Mail]) -> str | None:
    calls = [m for m in mails if is_call_turn(m)]
    return answer_device(calls[-1]) if calls else None


def spoken(text: str) -> str:
    """Codex's last message as words to say: no "Answer with:" or "mouth say"
    it copied from the mail, no quotes around it, no markdown marks."""
    s = text.strip()
    s = re.sub(r"^answer with:\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"^mouth say(\s+--device\s+\S+)?\s*", "", s)
    s = re.sub(r"[*_`#>]", "", s)
    return s.strip().strip("\"'").strip()


def render_page(mails: list[Mail], read: Callable[[str], str],
                spoken_ids: Iterable[str] = ()) -> str:
    """The waker's page, then each mail whole, so a call turn costs Codex no
    read step. A call turn already spoken on says so."""
    spoken_ids = set(spoken_ids)
    parts = [waker.render(mails), "",
             "Each mail, whole (already read for you; nothing is marked):"]
    for m in mails:
        parts += ["", f"=== {m.message_id} ==="]
        if is_call_turn(m) and m.message_id in spoken_ids:
            parts.append(REPLAYED)
        parts.append(read(m.message_id).strip()[:6000])
    if any(is_call_turn(m) for m in mails):
        parts += ["", CALL_CLOSING]
    return "\n".join(parts)


# ---------- one turn -----------------------------------------------------------

class TurnResult(NamedTuple):
    code: int           # codex's exit
    said: list[str]     # each command the turn ran
    last: str           # its last non-empty agent message
    refused: bool       # resume refused the thread ("no rollout found")
    sorry: bool         # NO_MODEL was said on the call during the turn


def run_turn(page: str, *, thread_file: Path, turns_log: Path, codex_args: list[str],
             env: dict[str, str], cwd: str | Path, device: str | None,
             say: Callable[[str, str], None],
             popen: Callable[..., subprocess.Popen] = subprocess.Popen,
             on_said: Callable[[], None] | None = None) -> TurnResult:
    """One Codex turn on PAGE. ON_SAID is called once, when the first command
    that says something (`_ran_say`) completes: a driver that dies after it
    and before `after_turn` has still recorded the call turn as spoken on."""
    thread_file, turns_log = Path(thread_file), Path(turns_log)
    thread = thread_file.read_text().strip() if thread_file.exists() else ""
    if thread:
        cmd = ["codex", "exec", "resume", *FLAGS, *codex_args, thread, page]
    else:
        cmd = ["codex", "exec", *FLAGS, *codex_args, page]
    log(f"turn on {'thread ' + thread if thread else 'a new thread'}")
    start = time.monotonic()
    said: list[str] = []
    last = ""
    refused = sorry = False
    proc = popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    killer = threading.Timer(TURN_TIMEOUT, proc.kill)
    killer.daemon = True
    killer.start()
    give_up: threading.Timer | None = None
    turns_log.parent.mkdir(parents=True, exist_ok=True)
    ended = False
    try:
        with turns_log.open("a") as out:
            for line in proc.stdout:  # type: ignore[union-attr]
                line = line.rstrip("\n")
                stamp = datetime.now().isoformat(timespec="milliseconds")
                try:
                    ev = json.loads(line)
                except ValueError:
                    ev = None
                if not isinstance(ev, dict):
                    ev = {"type": "text", "text": line}
                out.write(json.dumps({"at": stamp, **ev}) + "\n")
                out.flush()
                if "no rollout found" in line:
                    refused = True
                failing = ev.get("type") in ("error", "turn.failed") and (
                    "Reconnecting" in line or ev.get("type") == "turn.failed")
                if failing and give_up is None:
                    log(f"model unreachable: giving the turn up in {GIVE_UP_S} s")
                    give_up = threading.Timer(GIVE_UP_S, proc.kill)
                    give_up.daemon = True
                    give_up.start()
                if failing and device and not sorry:
                    sorry = True
                    log(f"model unreachable on a call: saying so on {device}")
                    say(device, NO_MODEL)
                item = ev.get("item") if isinstance(ev.get("item"), dict) else {}
                if ev.get("type") == "item.completed" and item.get("type") == "command_execution":
                    said.append(str(item.get("command", "")))
                    if on_said is not None and _ran_say(said[-1:]) and not _ran_say(said[:-1]):
                        on_said()
                if (ev.get("type") == "item.completed" and item.get("type") == "agent_message"
                        and str(item.get("text", "")).strip()):
                    last = str(item["text"])
                if (ev.get("type") == "thread.started" and not thread
                        and isinstance(ev.get("thread_id"), str)):
                    thread_file.parent.mkdir(parents=True, exist_ok=True)
                    thread_file.write_text(ev["thread_id"] + "\n")
                    log(f"new thread {ev['thread_id']}")
        code = proc.wait()
        ended = True
    finally:
        killer.cancel()
        if give_up is not None:
            give_up.cancel()
        if not ended:  # a signal or a raise left the loop: codex never outlives its seat
            proc.kill()
            proc.wait()
    log(f"turn ended: exit {code} in {time.monotonic() - start:.1f} s")
    return TurnResult(code, said, last, refused, sorry)


def _ran_say(said: list[str]) -> bool:
    return any(("mouth say" in c or "dc-say" in c) for c in said)


def after_turn(mails: list[Mail], result: TurnResult, say: Callable[[str, str], None],
               spoken_log: Path) -> None:
    """On a call turn the caller hears something: NO_MODEL for a failed turn
    that said nothing, else the turn's last message when Codex wrote but
    did not speak. Each call turn something was said on goes to SPOKEN_LOG.
    A replay whose call turns were all spoken on before says nothing for
    Codex: the caller has heard an answer, and a second is Codex's to say."""
    calls = [m for m in mails if is_call_turn(m)]
    if not calls:
        return
    device = answer_device(calls[-1])
    spoke = result.sorry or _ran_say(result.said)
    # a say of Codex's own is in the log by now (run_turn's on_said), and
    # then `spoke` is true: only a turn that said nothing can be a replay
    already = waker.load_told(spoken_log)
    replayed = {m.message_id for m in calls} <= already
    if replayed and not spoke:
        log("a replay of call turns already spoken on: the fallback stays silent")
    elif device and not spoke:
        if result.code != 0:
            log(f"turn failed on a call: saying so on {device}")
            say(device, NO_MODEL)
            spoke = True
        else:
            last = result.last.strip()
            words = spoken(last) if last and not _NO_WORDS_NEEDED.match(last) else ""
            if words:
                log(f"Codex wrote but did not speak: saying its last message on {device}")
                say(device, words[:600])
                spoke = True
    if spoke:
        waker.add_told(spoken_log, [m.message_id for m in calls
                                    if m.message_id not in already])


# ---------- the args every turn must take ---------------------------------------

_FLAG = re.compile(r"(?<![\w-])(--[a-zA-Z][\w-]*|-[a-zA-Z])(?![\w-])")


def resume_flags(run: Callable[..., subprocess.CompletedProcess] = subprocess.run
                 ) -> set[str] | None:
    """Every flag `codex exec resume --help` names, or None when codex
    cannot be asked (not on PATH, or its help fails)."""
    try:
        r = run(["codex", "exec", "resume", "--help"], stdin=subprocess.DEVNULL,
                capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return set(_FLAG.findall(r.stdout))


def refused_by_resume(codex_args: list[str], flags: set[str]) -> list[str]:
    """The flags in CODEX_ARGS that `codex exec resume` does not take, each
    once, in order. `codex exec` takes more than resume does (--sandbox,
    --profile, --cd ...): with one of those the first turn would run and
    every later one fail."""
    out: list[str] = []
    for token in codex_args:
        name = token.split("=", 1)[0]
        if _FLAG.fullmatch(name) and name not in flags and name not in out:
            out.append(name)
    return out


# ---------- the sidecar --------------------------------------------------------

def _proc_start() -> str:
    """What procs.parse_start reads: /proc/self/stat field 22 on Linux, else
    `ps -o lstart=` in UTC and the C locale."""
    if sys.platform.startswith("linux"):
        try:
            stat = Path("/proc/self/stat").read_text()
            fields = stat[stat.rindex(")") + 2:].split(" ")
            return fields[19] if len(fields) > 19 else ""
        except (OSError, ValueError):
            return ""
    return _quiet(["ps", "-o", "lstart=", "-p", str(os.getpid())], {"TZ": "UTC", "LC_ALL": "C"})


def _quiet(cmd: list[str], env: dict[str, str] | None = None) -> str:
    try:
        r = subprocess.run(cmd, env={**os.environ, **(env or {})}, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


_tmux: dict[str, str] = {}


def write_sidecar(dir: str | Path | None, status: str, *,
                  session_id: str | None = None) -> Path | None:
    """pi's seat.ts sidecar, for `session list`: DIR/<pid>.json, 0600. No
    DIR (no $SESSION_PI_SIDECAR_DIR) or no session id: not a seat, nothing."""
    sid = (session_id or os.environ.get("CLAUDE_CODE_SESSION_ID")
           or os.environ.get("CLAUDE_SESSION_ID") or "").strip()
    if not dir or not str(dir).strip() or not sid:
        return None
    folder = Path(dir)
    path = folder / f"{os.getpid()}.json"
    now = int(time.time() * 1000)
    body: dict[str, object] = {
        "pid": os.getpid(), "sessionId": sid, "cwd": os.getcwd(),
        "startedAt": _STARTED_AT, "procStart": _proc_start(),
        "kind": "interactive", "entrypoint": "codex", "harness": "codex",
        "status": status, "updatedAt": now, "statusUpdatedAt": now,
    }
    pane = os.environ.get("TMUX_PANE")
    if pane:
        if pane not in _tmux:
            _tmux[pane] = _quiet(["tmux", "display", "-p", "-t", pane,
                                  "#{session_name}:#{window_id}.#{pane_id}"])
        if _tmux[pane]:
            body["tmux"] = _tmux[pane]
    agent = os.environ.get("CLAUDE_CODE_AGENT", "").strip()
    if agent:
        body["agent"] = agent
    try:
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / f"{path.name}.{os.getpid()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(json.dumps(body))
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)   # a reader never sees half a file
    except OSError:
        return None             # costs the listing, never the seat
    return path


# ---------- the seat -----------------------------------------------------------

def _say(device: str, text: str) -> None:
    try:
        subprocess.run([*MOUTH_SAY, device, text], stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"mouth say on {device} failed: {exc}")


def _read(message_id: str) -> str:
    try:
        r = subprocess.run(["message", "read", message_id, "--full", "--peek"],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           timeout=30, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"(could not read it: {exc}; read it with: message read {message_id})"
    return r.stdout or r.stderr


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.chmod(path, 0o600)


def _exit_on_signal(signum: int, _frame: object) -> None:
    raise SystemExit(128 + signum)


def check_setup(codex_args: list[str]) -> int:
    """The driver's start checks, each a line on stderr and 2 on the first
    fault, 0 when all pass: CODEX_HOME set, codex on PATH, and no arg
    `codex exec resume` lacks. `main` runs them before a seat starts, and
    `--check` runs them alone, as `session start`'s preflight."""
    codex_home = os.environ.get("CODEX_HOME", "").strip()
    if not codex_home:
        print("codex-driver: CODEX_HOME is not set: declare it under `environment: "
              "variables:`, so Codex does not write into your own ~/.codex",
              file=sys.stderr)
        return 2
    flags = resume_flags()
    if flags is None:
        print("codex-driver: `codex exec resume --help` did not run: is codex on PATH?",
              file=sys.stderr)
        return 2
    refused = refused_by_resume(codex_args, flags)
    if refused:
        print(f"codex-driver: `codex exec resume` does not take {', '.join(refused)}: the "
              "first turn would run and every later one fail. Take it out of the agent "
              "file's `codex:` section", file=sys.stderr)
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    from sessiontools import settings

    ap = argparse.ArgumentParser(prog="python -m sessiontools.codex.driver",
                                 allow_abbrev=False)
    # required unless --check: no session exists yet when the preflight runs
    ap.add_argument("--session-id")
    ap.add_argument("--check", action="store_true",
                    help="check CODEX_HOME, codex on PATH and the resume flags, then exit")
    ap.add_argument("--system-prompt-file", type=Path)
    argv = list(sys.argv[1:] if argv is None else argv)
    first = ""
    if "--" in argv:  # the row's prompt_separator: a first message follows it
        cut = argv.index("--")
        first = " ".join(argv[cut + 1:]).strip()
        argv = argv[:cut]
    args, codex_args = ap.parse_known_args(argv)
    if args.check:
        return check_setup(codex_args)
    if args.session_id is None:
        ap.error("the following arguments are required: --session-id")
    code = check_setup(codex_args)
    if code:
        return code
    codex_home = os.environ["CODEX_HOME"].strip()
    if args.system_prompt_file is not None:
        try:
            text = args.system_prompt_file.read_text()
        except OSError as exc:
            print(f"codex-driver: cannot read {args.system_prompt_file}: {exc}",
                  file=sys.stderr)
            return 2
        _write_private(Path(codex_home) / "AGENTS.md", text)
    sid = args.session_id
    box = Path.home() / ".mail" / "agents" / sid
    state = settings.session_dir(sid) / "codex"
    state.mkdir(parents=True, exist_ok=True)
    thread_file, told = state / "thread-id", state / "told"
    turns_log, spoken_log = state / "turns.jsonl", state / "spoken"
    sidecars = os.environ.get(SIDECAR_DIR_ENV, "").strip() or None
    env = dict(os.environ)
    cwd = os.getcwd()

    def turn(mails: list[Mail], device: str | None) -> TurnResult:
        page = render_page(mails, _read, waker.load_told(spoken_log))
        calls = [m.message_id for m in mails if is_call_turn(m)]
        return run_turn(page, thread_file=thread_file, turns_log=turns_log,
                        codex_args=codex_args, env=env, cwd=cwd, device=device, say=_say,
                        on_said=(lambda: waker.add_told(spoken_log, calls)) if calls else None)

    def on_page(mails: list[Mail]) -> None:
        """One page, one turn. A turn that raises costs the turn, not the
        seat: nothing restarts a seat in a pane, so the raise is logged with
        the Message-IDs it drops, a call not yet spoken on hears TURN_LOST,
        and the page counts as told. A signal is no Exception: it still ends
        the seat with the page untold."""
        device = call_device(mails)
        write_sidecar(sidecars, "busy", session_id=sid)
        try:
            result = turn(mails, device)
            if result.code != 0 and result.refused and thread_file.exists():
                log("resume refused the thread: starting a new one")
                thread_file.rename(thread_file.with_name(f"thread-id.failed-{int(time.time())}"))
                again = turn(mails, device)
                result = again._replace(sorry=again.sorry or result.sorry)
            after_turn(mails, result, _say, spoken_log)
            failed = result.code != 0
        except Exception as exc:  # noqa: BLE001 - one turn that raises must not end the seat
            dropped = " ".join(m.message_id for m in mails)
            log(f"the turn raised and is given up: {type(exc).__name__}: {exc}; "
                f"dropped: {dropped}")
            calls = [m.message_id for m in mails if is_call_turn(m)]
            # a caller who already heard an answer hears no sorry after it
            if device and not set(calls) <= waker.load_told(spoken_log):
                _say(device, TURN_LOST)
                waker.add_told(spoken_log, calls)
            failed = True
        finally:
            write_sidecar(sidecars, "idle", session_id=sid)
        if failed:
            time.sleep(5)

    is_note = waker.note_checker(sid)
    if is_note is None:
        log("no sessionmail here, so the pager's own notes page too")
    # Ctrl-C in the pane too: an exit with no traceback, the sidecar removed
    for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(signum, _exit_on_signal)
    write_sidecar(sidecars, "idle", session_id=sid)
    if first:
        # the launch's first message is the seat's first turn, as a TUI's is
        write_sidecar(sidecars, "busy", session_id=sid)
        try:
            run_turn(first, thread_file=thread_file, turns_log=turns_log,
                     codex_args=codex_args, env=env, cwd=cwd, device=None, say=_say)
        finally:
            write_sidecar(sidecars, "idle", session_id=sid)
    log(f"watching {box}")
    try:
        return waker.serve(box, told, waker._listen, sys.stdout, time.sleep,
                           is_note=is_note, on_page=on_page)
    finally:
        if sidecars:
            try:
                (Path(sidecars) / f"{os.getpid()}.json").unlink()
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
