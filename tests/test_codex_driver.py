"""The Codex seat's driver: page, turn, after-turn, sidecar and the row."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from sessiontools.codex import driver as d
from sessiontools.pi import waker
from sessiontools.pi.waker import Mail
from sessiontools.start.identity import SessionIdentity
from sessiontools.start.plan import build_vendor_argv


REAL_RESUME_FLAGS = d.resume_flags   # the autouse fixture replaces it on the module
#: `codex exec resume --help` of codex-cli 0.174.0, word for word
RESUME_HELP = (Path(__file__).parent / "fixtures" / "codex-exec-resume-help.txt").read_text()


def help_run(text=RESUME_HELP, code=0):
    def run(cmd, **kw):
        assert cmd == ["codex", "exec", "resume", "--help"]
        return subprocess.CompletedProcess(cmd, code, stdout=text, stderr="")
    return run


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    # main() asks codex for resume's flags at start: no test runs a real codex
    monkeypatch.setattr(d, "resume_flags", lambda: set(d._FLAG.findall(RESUME_HELP)))
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setenv("SESSIONS_DIR", str(tmp_path / "sessions"))
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.setattr(d, "_proc_start", lambda: "Sun Jun  9 17:00:00 2030")


def mail(tmp_path, mid, body="hello\n"):
    p = tmp_path / f"m{abs(hash(mid))}"
    p.write_text(f"Message-ID: {mid}\nFrom: a@x\nSubject: s\n\n{body}")
    return Mail(mid, "a@x", "s", p)


def call(tmp_path, mid="<call-turn-1@x>", device="call:7"):
    return mail(tmp_path, mid, f"Hi there\nAnswer with: mouth say --device call:1 TEXT\n"
                               f"Answer with: mouth say --device {device} TEXT\n")


# ---------- the page -----------------------------------------------------------

@pytest.mark.parametrize(("text", "want"), [
    ("Answer with: It is three o'clock.", "It is three o'clock."),
    ("mouth say --device call:3 Hello there", "Hello there"),
    ('"Quoted words"', "Quoted words"),
    ("**Bold** and `code` # > _x_", "Bold and code   x"),
    ("  Plain words.  ", "Plain words."),
])
def test_spoken(text, want):
    assert d.spoken(text) == want


def test_is_call_turn_and_answer_device(tmp_path):
    c = call(tmp_path)
    assert d.is_call_turn(c)
    assert d.answer_device(c) == "call:7"     # the last one
    plain = mail(tmp_path, "<x@y>")
    assert not d.is_call_turn(plain)
    assert d.answer_device(plain) is None
    assert d.answer_device(Mail("<call-turn-9>", "", "", tmp_path / "gone")) is None


def test_render_page_carries_each_mail_whole(tmp_path):
    plain = mail(tmp_path, "<x@y>")
    page = d.render_page([plain], lambda mid: f"BODY OF {mid}", [])
    assert page.startswith(waker.render([plain]))
    assert "=== <x@y> ===" in page and "BODY OF <x@y>" in page
    assert d.CALL_CLOSING not in page and d.REPLAYED not in page


def test_render_page_marks_a_replayed_call_turn(tmp_path):
    c = call(tmp_path)
    fresh = d.render_page([c], lambda mid: "words", [])
    assert fresh.rstrip().endswith(d.CALL_CLOSING) and d.REPLAYED not in fresh
    replay = d.render_page([c], lambda mid: "words", ["<call-turn-1@x>"])
    assert d.REPLAYED in replay and replay.rstrip().endswith(d.CALL_CLOSING)


# ---------- one turn -----------------------------------------------------------

class FakeProc:
    def __init__(self, lines, code=0, hold=False):
        self.killed = threading.Event()
        self._lines, self._code, self._hold = lines, code, hold
        self.stdout = self._out()

    def _out(self):
        for line in self._lines:
            yield line + "\n"
        if self._hold:     # a turn that hangs until it is killed
            self.killed.wait(10)

    def kill(self):
        self.killed.set()

    def wait(self):
        return -9 if self.killed.is_set() else self._code


def fake_popen(proc, calls):
    def popen(cmd, **kw):
        calls.append((cmd, kw))
        return proc
    return popen


def turn(tmp_path, proc, device=None, says=None, **kw):
    calls = []
    says = [] if says is None else says
    r = d.run_turn("PAGE", thread_file=tmp_path / "st" / "thread-id",
                   turns_log=tmp_path / "st" / "turns.jsonl", codex_args=["-m", "gpt"],
                   env={"X": "1"}, cwd=tmp_path, device=device,
                   say=lambda dev, text: says.append((dev, text)),
                   popen=fake_popen(proc, calls), **kw)
    return r, calls, says


def ev(**kw):
    return json.dumps(kw)


def test_a_new_thread_writes_its_id(tmp_path):
    proc = FakeProc([ev(type="thread.started", thread_id="T1"),
                     ev(type="item.completed", item={"type": "command_execution",
                                                     "command": "message send x"}),
                     ev(type="item.completed", item={"type": "agent_message", "text": "done"}),
                     "not json"])
    r, calls, _ = turn(tmp_path, proc)
    assert r == d.TurnResult(0, ["message send x"], "done", False, False)
    assert (tmp_path / "st" / "thread-id").read_text() == "T1\n"
    cmd, kw = calls[0]
    assert cmd == ["codex", "exec", *d.FLAGS, "-m", "gpt", "PAGE"]
    assert kw["env"] == {"X": "1"} and kw["cwd"] == tmp_path
    logged = (tmp_path / "st" / "turns.jsonl").read_text().splitlines()
    assert len(logged) == 4 and json.loads(logged[3])["text"] == "not json"


def test_a_resume_names_the_thread(tmp_path):
    (tmp_path / "st").mkdir()
    (tmp_path / "st" / "thread-id").write_text("T1\n")
    r, calls, _ = turn(tmp_path, FakeProc([ev(type="thread.started", thread_id="T2")]))
    assert calls[0][0] == ["codex", "exec", "resume", *d.FLAGS, "-m", "gpt", "T1", "PAGE"]
    assert (tmp_path / "st" / "thread-id").read_text() == "T1\n"
    assert r.code == 0


def test_no_rollout_found_is_refused(tmp_path):
    r, _, _ = turn(tmp_path, FakeProc(["Error: thread/resume: no rollout found for T1"], code=1))
    assert r.refused and r.code == 1


def test_reconnecting_says_no_model_once_and_gives_up(tmp_path, monkeypatch):
    monkeypatch.setattr(d, "GIVE_UP_S", 0.05)
    proc = FakeProc([ev(type="error", message="Reconnecting... 1/5"),
                     ev(type="error", message="Reconnecting... 2/5"),
                     ev(type="turn.failed")], hold=True)
    r, _, says = turn(tmp_path, proc, device="call:4")
    assert says == [("call:4", d.NO_MODEL)]
    assert proc.killed.is_set() and r.code != 0 and r.sorry


def ran(command):
    return ev(type="item.completed", item={"type": "command_execution", "command": command})


def test_the_first_say_is_told_when_it_runs_and_only_once(tmp_path):
    """on_said fires at the say's own event, not at the end of the turn."""
    log = tmp_path / "st" / "turns.jsonl"
    at = []
    proc = FakeProc([ran("hostname"), ran("mouth say --device call:7 hi"),
                     ran("dc-say --text-only 13 hi"), ev(type="turn.completed")])
    r, _, _ = turn(tmp_path, proc, on_said=lambda: at.append(len(log.read_text().splitlines())))
    assert at == [2] and len(r.said) == 3


def test_a_turn_that_says_nothing_tells_no_say(tmp_path):
    at = []
    turn(tmp_path, FakeProc([ran("hostname"), ev(type="turn.completed")]),
         on_said=lambda: at.append(1))
    assert at == []


class StoppedProc(FakeProc):
    """A turn the seat is signalled in: `_exit_on_signal` raises in the read loop."""

    def _out(self):
        yield ev(type="thread.started", thread_id="T1") + "\n"
        raise SystemExit(143)


def test_a_signal_mid_turn_kills_the_codex_child(tmp_path):
    proc = StoppedProc([])
    with pytest.raises(SystemExit):
        turn(tmp_path, proc)
    assert proc.killed.is_set()


def test_a_turn_that_ends_is_not_killed(tmp_path):
    proc = FakeProc([ev(type="thread.started", thread_id="T1")])
    r, _, _ = turn(tmp_path, proc)
    assert r.code == 0 and not proc.killed.is_set()


# ---------- after the turn -----------------------------------------------------

def result(code=0, said=(), last="", sorry=False):
    return d.TurnResult(code, list(said), last, False, sorry)


def after(tmp_path, mails, res):
    says = []
    log = tmp_path / "spoken"
    d.after_turn(mails, res, lambda dev, text: says.append((dev, text)), log)
    return says, waker.load_told(log)


def test_a_failed_call_turn_says_no_model(tmp_path):
    says, spoke = after(tmp_path, [call(tmp_path)], result(code=1))
    assert says == [("call:7", d.NO_MODEL)] and spoke == {"<call-turn-1@x>"}


def test_a_call_turn_that_only_wrote_is_said_for_it(tmp_path):
    says, spoke = after(tmp_path, [call(tmp_path)], result(last="**It is** sunny."))
    assert says == [("call:7", "It is sunny.")] and spoke == {"<call-turn-1@x>"}


def test_silent_after_codex_said_it_itself(tmp_path):
    says, spoke = after(tmp_path, [call(tmp_path)],
                        result(said=["mouth say --device call:7 hi"], last="said hi"))
    assert says == [] and spoke == {"<call-turn-1@x>"}


def test_silent_when_no_response_is_needed(tmp_path):
    says, spoke = after(tmp_path, [call(tmp_path)], result(last="No response needed."))
    assert says == [] and spoke == set()


def test_silent_on_a_mail_that_is_no_call(tmp_path):
    says, spoke = after(tmp_path, [mail(tmp_path, "<x@y>")], result(code=1, last="words"))
    assert says == [] and spoke == set()


@pytest.mark.parametrize("res", [result(last="I answered that already: blue."),
                                 result(code=1)])
def test_silent_on_a_replay_of_a_call_turn_already_spoken(tmp_path, res):
    """Neither the last message nor NO_MODEL: the caller heard an answer
    before the driver restarted."""
    waker.add_told(tmp_path / "spoken", ["<call-turn-1@x>"])
    says, spoke = after(tmp_path, [call(tmp_path)], res)
    assert says == [] and spoke == {"<call-turn-1@x>"}


def test_a_replay_beside_a_new_call_turn_is_still_said_for(tmp_path):
    waker.add_told(tmp_path / "spoken", ["<call-turn-1@x>"])
    mails = [call(tmp_path), call(tmp_path, "<call-turn-2@x>", device="call:8")]
    says, spoke = after(tmp_path, mails, result(last="It is blue."))
    assert says == [("call:8", "It is blue.")]
    assert spoke == {"<call-turn-1@x>", "<call-turn-2@x>"}


# ---------- the args every turn must take ---------------------------------------

def test_resume_flags_reads_codex_own_help():
    flags = REAL_RESUME_FLAGS(help_run())
    assert {"--json", "--skip-git-repo-check",
            "--dangerously-bypass-approvals-and-sandbox", "--model", "-m"} <= flags
    assert "--sandbox" not in flags and "--profile" not in flags


def test_resume_flags_is_none_when_codex_cannot_be_asked():
    def missing(cmd, **kw):
        raise FileNotFoundError("codex")
    assert REAL_RESUME_FLAGS(missing) is None
    assert REAL_RESUME_FLAGS(help_run(code=2)) is None


def test_refused_by_resume_names_each_flag_resume_lacks_once():
    flags = REAL_RESUME_FLAGS(help_run())
    args = ["--skip-git-repo-check", "--sandbox", "workspace-write", "--profile=x",
            "--sandbox", "read-only", "-m", "gpt", "-1"]
    assert d.refused_by_resume(args, flags) == ["--sandbox", "--profile"]
    assert d.refused_by_resume(["--dangerously-bypass-approvals-and-sandbox",
                                "--skip-git-repo-check"], flags) == []


def test_main_refuses_an_arg_resume_does_not_take(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    prompt = tmp_path / "p.md"
    prompt.write_text("You are codex.")
    argv = ["--session-id", "s1", "--system-prompt-file", str(prompt)]
    assert d.main([*argv, "--sandbox", "workspace-write"]) == 2
    err = capsys.readouterr().err
    assert "`codex exec resume` does not take --sandbox" in err
    assert not (tmp_path / "codex-home" / "AGENTS.md").exists()


def test_main_refuses_when_codex_cannot_be_asked(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    monkeypatch.setattr(d, "resume_flags", lambda: None)
    assert d.main(["--session-id", "s1"]) == 2
    assert "is codex on PATH?" in capsys.readouterr().err


# ---------- the seat -----------------------------------------------------------

def test_main_refuses_without_codex_home(monkeypatch, tmp_path):
    monkeypatch.delenv("CODEX_HOME", raising=False)
    prompt = tmp_path / "p.md"
    prompt.write_text("You are codex.")
    assert d.main(["--session-id", "s1", "--system-prompt-file", str(prompt)]) == 2


def test_main_writes_agents_md_and_serves_the_session_box(monkeypatch, tmp_path):
    home = tmp_path / "codex-home"
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("SESSION_PI_SIDECAR_DIR", str(tmp_path / "cars"))
    prompt = tmp_path / "p.md"
    prompt.write_text("You are codex.")
    monkeypatch.setattr(waker, "note_checker", lambda sid: None)
    got = {}

    def serve(box, told, listen, out, sleep, **kw):
        got.update(box=box, told=told, **kw)
        return 0

    monkeypatch.setattr(waker, "serve", serve)
    monkeypatch.setattr(d.signal, "signal", lambda *a: None)
    assert d.main(["--session-id", "s1", "--system-prompt-file", str(prompt)]) == 0
    agents = home / "AGENTS.md"
    assert agents.read_text() == "You are codex."
    assert stat.S_IMODE(agents.stat().st_mode) == 0o600
    assert got["box"] == tmp_path / "home" / ".mail" / "agents" / "s1"
    assert got["told"] == tmp_path / "sessions" / "s1" / "codex" / "told"
    assert callable(got["on_page"])


def served_page(monkeypatch, tmp_path):
    """main()'s own on_page, with the turn replaced: what it hands run_turn."""
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    monkeypatch.delenv("SESSION_PI_SIDECAR_DIR", raising=False)
    monkeypatch.setattr(waker, "note_checker", lambda sid: None)
    monkeypatch.setattr(d.signal, "signal", lambda *a: None)
    monkeypatch.setattr(d, "_read", lambda mid: "body")
    says = []
    monkeypatch.setattr(d, "_say", lambda dev, text: says.append((dev, text)))
    monkeypatch.setattr(d.time, "sleep", lambda s: None)
    got = {}
    monkeypatch.setattr(waker, "serve", lambda *a, **kw: got.update(kw) or 0)
    assert d.main(["--session-id", "s1"]) == 0
    return got["on_page"], tmp_path / "sessions" / "s1" / "codex" / "spoken", says


def test_a_say_marks_the_call_turn_before_the_turn_ends(monkeypatch, tmp_path):
    on_page, spoken_log, _ = served_page(monkeypatch, tmp_path)
    seen = []

    def run_turn(page, **kw):
        kw["on_said"]()
        seen.append(waker.load_told(spoken_log))   # in the log mid-turn
        return d.TurnResult(0, ["mouth say --device call:7 hi"], "", False, False)

    monkeypatch.setattr(d, "run_turn", run_turn)
    on_page([call(tmp_path)])
    assert seen == [{"<call-turn-1@x>"}]
    assert spoken_log.read_text() == "<call-turn-1@x>\n"   # and written once


def test_a_page_with_no_call_turn_has_nothing_to_mark(monkeypatch, tmp_path):
    on_page, spoken_log, _ = served_page(monkeypatch, tmp_path)
    seen = []
    monkeypatch.setattr(d, "run_turn", lambda page, **kw: seen.append(kw["on_said"])
                        or d.TurnResult(0, [], "", False, False))
    on_page([mail(tmp_path, "<x@y>")])
    assert seen == [None] and not spoken_log.exists()


def raising(exc):
    def run_turn(page, **kw):
        raise exc
    return run_turn


def test_a_turn_that_raises_costs_the_turn_not_the_seat(monkeypatch, tmp_path):
    on_page, spoken_log, says = served_page(monkeypatch, tmp_path)
    monkeypatch.setattr(d, "run_turn", raising(OSError("No space left on device")))
    assert on_page([call(tmp_path)]) is None      # returns, so serve tells the page
    assert says == [("call:7", d.TURN_LOST)]
    assert waker.load_told(spoken_log) == {"<call-turn-1@x>"}


def test_a_raise_after_codex_answered_says_no_sorry(monkeypatch, tmp_path):
    """The caller heard the answer: TURN_LOST after it would be a second voice."""
    on_page, spoken_log, says = served_page(monkeypatch, tmp_path)

    def run_turn(page, **kw):
        kw["on_said"]()            # Codex's own say ran
        raise OSError("No space left on device")

    monkeypatch.setattr(d, "run_turn", run_turn)
    assert on_page([call(tmp_path)]) is None
    assert says == [] and spoken_log.read_text() == "<call-turn-1@x>\n"


def test_a_given_up_turn_logs_the_mail_it_drops(monkeypatch, tmp_path, capsys):
    on_page, _, _ = served_page(monkeypatch, tmp_path)
    monkeypatch.setattr(d, "run_turn", raising(OSError("No space left on device")))
    on_page([mail(tmp_path, "<x@y>"), call(tmp_path)])
    line = [ln for ln in capsys.readouterr().err.splitlines() if "given up" in ln]
    assert len(line) == 1
    assert line[0].endswith("dropped: <x@y> <call-turn-1@x>")


def test_a_raise_on_a_plain_mail_says_nothing(monkeypatch, tmp_path):
    on_page, spoken_log, says = served_page(monkeypatch, tmp_path)
    monkeypatch.setattr(d, "run_turn", raising(OSError("No space left on device")))
    assert on_page([mail(tmp_path, "<x@y>")]) is None
    assert says == [] and not spoken_log.exists()


def test_a_signal_mid_page_still_ends_the_seat(monkeypatch, tmp_path):
    on_page, _, says = served_page(monkeypatch, tmp_path)
    monkeypatch.setattr(d, "run_turn", raising(SystemExit(143)))
    with pytest.raises(SystemExit):
        on_page([call(tmp_path)])
    assert says == []


def test_main_exits_on_term_hup_and_ctrl_c(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    monkeypatch.delenv("SESSION_PI_SIDECAR_DIR", raising=False)
    monkeypatch.setattr(waker, "note_checker", lambda sid: None)
    monkeypatch.setattr(waker, "serve", lambda *a, **kw: 0)
    seen = {}
    monkeypatch.setattr(d.signal, "signal", lambda signum, handler: seen.update({signum: handler}))
    assert d.main(["--session-id", "s1"]) == 0
    assert set(seen) == {d.signal.SIGTERM, d.signal.SIGHUP, d.signal.SIGINT}
    with pytest.raises(SystemExit) as stopped:
        seen[d.signal.SIGINT](d.signal.SIGINT, None)
    assert stopped.value.code == 128 + d.signal.SIGINT


def test_write_sidecar(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_AGENT", "codex")
    cars = tmp_path / "cars"
    path = d.write_sidecar(cars, "busy", session_id="s1")
    assert path == cars / f"{os.getpid()}.json"
    body = json.loads(path.read_text())
    assert body["sessionId"] == "s1" and body["status"] == "busy"
    assert body["pid"] == os.getpid() and body["cwd"] == os.getcwd()
    assert body["procStart"] == "Sun Jun  9 17:00:00 2030" and body["agent"] == "codex"
    for key in ("startedAt", "updatedAt", "statusUpdatedAt", "kind", "harness"):
        assert key in body
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    d.write_sidecar(cars, "idle", session_id="s1")
    assert json.loads(path.read_text())["status"] == "idle"
    assert sorted(p.name for p in cars.iterdir()) == [path.name]


def test_write_sidecar_without_a_dir_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert d.write_sidecar(None, "idle", session_id="s1") is None
    assert d.write_sidecar("", "idle", session_id="s1") is None
    assert list(tmp_path.rglob("*.json")) == []


def test_the_codex_argv_carries_no_extension(tmp_path):
    argv = build_vendor_argv(
        "codex", {}, identity=SessionIdentity("sid-9", str(tmp_path), False, {}),
        directory=str(tmp_path), dry_run=True)
    assert argv[:3] == [sys.executable, "-m", "sessiontools.codex.driver"]
    assert "-e" not in argv
    assert argv[argv.index("--session-id") + 1] == "sid-9"


def test_flags_hold_no_sandbox_choice():
    # the sandbox is the agent file's call (its `codex:` section), never the driver's
    assert d.FLAGS == ["--json"]


def test_main_takes_a_first_message_after_the_separator(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    monkeypatch.delenv("SESSION_PI_SIDECAR_DIR", raising=False)
    monkeypatch.setattr(waker, "note_checker", lambda sid: None)
    monkeypatch.setattr(waker, "serve", lambda *a, **kw: 0)
    monkeypatch.setattr(d.signal, "signal", lambda *a: None)
    turns = []
    monkeypatch.setattr(d, "run_turn", lambda page, **kw: turns.append((page, kw["codex_args"])))
    argv = ["--session-id", "s1", "--dangerously-bypass-approvals-and-sandbox",
            "--", "hello", "Codex"]
    assert d.main(argv) == 0
    assert turns == [("hello Codex", ["--dangerously-bypass-approvals-and-sandbox"])]


def test_main_without_a_first_message_runs_no_turn(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    monkeypatch.delenv("SESSION_PI_SIDECAR_DIR", raising=False)
    monkeypatch.setattr(waker, "note_checker", lambda sid: None)
    monkeypatch.setattr(waker, "serve", lambda *a, **kw: 0)
    monkeypatch.setattr(d.signal, "signal", lambda *a: None)
    turns = []
    monkeypatch.setattr(d, "run_turn", lambda page, **kw: turns.append(page))
    assert d.main(["--session-id", "s1"]) == 0
    assert turns == []


# ---------- --check: the preflight session start runs ---------------------------

def _no_serve(monkeypatch):
    def serve(*a, **kw):
        raise AssertionError("--check started a watch")
    monkeypatch.setattr(waker, "serve", serve)


def test_check_needs_no_session_id_and_passes_a_good_setup(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    _no_serve(monkeypatch)
    assert d.main(["--check", "--skip-git-repo-check"]) == 0
    assert capsys.readouterr().err == ""


def test_check_refuses_without_codex_home(monkeypatch, capsys):
    monkeypatch.delenv("CODEX_HOME", raising=False)
    _no_serve(monkeypatch)
    assert d.main(["--check"]) == 2
    assert "codex-driver: CODEX_HOME is not set" in capsys.readouterr().err


def test_check_refuses_when_codex_cannot_be_asked(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    monkeypatch.setattr(d, "resume_flags", lambda: None)
    _no_serve(monkeypatch)
    assert d.main(["--check"]) == 2
    assert "`codex exec resume --help` did not run: is codex on PATH?" in (
        capsys.readouterr().err)


def test_check_refuses_an_arg_resume_does_not_take(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    _no_serve(monkeypatch)
    assert d.main(["--check", "--sandbox", "workspace-write"]) == 2
    assert "`codex exec resume` does not take --sandbox" in capsys.readouterr().err


def test_check_writes_nothing_under_codex_home(monkeypatch, tmp_path):
    home = tmp_path / "codex-home"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    prompt = tmp_path / "p.md"
    prompt.write_text("You are codex.")
    _no_serve(monkeypatch)
    assert d.main(["--check", "--system-prompt-file", str(prompt)]) == 0
    assert list(home.iterdir()) == []
    assert not (tmp_path / "sessions").exists()


def test_check_setup_is_the_start_checks(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    assert d.check_setup([]) == 0
    assert d.check_setup(["--sandbox", "x"]) == 2
    assert "does not take --sandbox" in capsys.readouterr().err


def test_without_check_a_missing_session_id_is_refused_by_argparse(monkeypatch, tmp_path,
                                                                  capsys):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    _no_serve(monkeypatch)
    with pytest.raises(SystemExit) as exc:
        d.main([])
    assert exc.value.code == 2
    assert "the following arguments are required: --session-id" in capsys.readouterr().err
