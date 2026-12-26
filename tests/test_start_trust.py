"""`session start --trust` (sessiontools.start.upwatch's answer_trust and the
launcher's wiring): a fake tmux, no claude, no sleeping, no real config."""

from __future__ import annotations

import json
import os
import subprocess
from types import SimpleNamespace

import pytest
from start_support import make_agents_root, plan_for

from sessiontools.start import (
    pane,
    render_dry_run_report,
    trust_line,
    trust_on,
    upwatch,
    wait_for,
)
from sessiontools.start.agentfile import parse_start
from sessiontools.start.args import parse_args
from sessiontools.start.errors import AuthoringError
from sessiontools.start.placement import TmuxPlacement
from sessiontools.start.plan import resolve

FOLDER = "/private/var/folders/wl/m_kyb0kd3j742727bq5966xm0000gn/T/tmp.YNebHu9vDG"

WIDE = f"""\
 Accessing workspace:

 {FOLDER}

 Quick safety check: Is this a project you created or one you trust? (Like your own code, a well-known open source project, or
 work from your team). If not, take a moment to review what's in this folder first.

 Claude Code'll be able to read, edit, and execute files here.

 Security guide

 ❯ No, exit
   Yes, I trust this folder

 enter to confirm · esc to cancel
"""

NARROW = """\
 Accessing workspace:

 /private/var/folders/wl/m_kyb0kd3j742727bq59
 66xm0000gn/T/tmp.YNebHu9vDG

 Quick safety check: Is this a project you
 created or one you trust? (Like your own
 code, a well-known open source project, or
 work from your team). If not, take a moment
 to review what's in this folder first.

 Claude Code'll be able to read, edit, and
 execute files here.

 Security guide

 ❯ No, exit
   Yes, I trust this folder

 enter to confirm · esc to cancel
"""

# The question as Claude Code 2.1.358 words it, captured in tmux on a new Mac.
NEW_WIDE = f"""\
────────────────────────────────────────────────────────────────────────────────────────────────
 Trust this folder?

 {FOLDER}

 Files here can run code without asking. Learn more

 ❯ No, exit
   Yes, I trust this folder

 enter to confirm · esc to cancel
"""

LONG = "/Users/robin/dl/a-long-folder-name-of-many-letters/and-another-one-below-it/and-a-third-below-that"
NEW_NARROW = """\
────────────────────────────────────────────
 Trust this folder?

 │ /Users/robin/dl/a-long-folder-name-of-ma
 │ ny-letters/and-another-one-below-it/and-
 │ a-third-below-that

 Files here can run code without asking.
 Learn more

 ❯ No, exit
   Yes, I trust this folder

 enter to confirm · esc to cancel
"""

# asked in a linked worktree: the yes would be for the whole repository
NEW_REPOSITORY = """\
────────────────────────────────────────────────────────────────────────────────────────────────
 Trust this repository?

 /Users/robin/dl/repo
 Opened from /Users/robin/dl/tree

 Files here can run code without asking. Learn more

 ❯ No, exit
   Yes, I trust this repository

 enter to confirm · esc to cancel
"""


def after_down(screen):
    return screen.replace("❯ No, exit\n   Yes,", "  No, exit\n ❯ Yes,")


AFTER_DOWN = after_down(WIDE)
BOTH_WORDINGS = pytest.mark.parametrize("wide", [WIDE, NEW_WIDE], ids=["accessing", "trust-this"])


class Tmux:
    """A fake tmux. `screens` is what capture-pane shows, in order (the last
    one stays); `after_down` is what it shows once Down was taken."""

    def __init__(self, screens, after_down=None, take_keys=True, on_call=None):
        self.screens, self.after_down = list(screens), after_down
        self.take_keys, self.on_call = take_keys, on_call
        self.keys, self.sockets, self.calls, self.down = [], [], [], False

    def __call__(self, arguments, socket=None, env=None, timeout=None):
        self.calls.append(arguments[0])
        self.sockets.append(socket)
        if self.on_call:
            self.on_call(arguments)
        verb = arguments[0]
        if verb == "wait-for":
            raise subprocess.TimeoutExpired(arguments, timeout)
        if verb == "display-message":
            return SimpleNamespace(returncode=0, stdout="0\t\t\n")
        if verb == "send-keys":
            if not self.take_keys:
                return SimpleNamespace(returncode=1, stdout="")
            self.keys.append((arguments[2], arguments[3], socket))
            self.down = self.down or arguments[3] == "Down"
            return SimpleNamespace(returncode=0, stdout="")
        if self.down and self.after_down is not None:
            return SimpleNamespace(returncode=0, stdout=self.after_down)
        screen = self.screens.pop(0) if len(self.screens) > 1 else self.screens[0]
        return SimpleNamespace(returncode=0, stdout=screen)


def no_sleep(_seconds):
    pass


def launch_for(tmp_path, front_matter="", flags=()):
    root = make_agents_root(tmp_path, front_matter=front_matter)
    environ = {"AGENTS_DIR": root, "PATH": os.environ.get("PATH", ""),
               "SESSIONS_DIR": os.path.join(root, "sessions")}
    args = parse_args([*flags, "scout"])
    return args, resolve(args, environ=environ)


# ---- the flag, the key, the lines ---------------------------------------------------------

def test_trust_flag_without_a_placement_is_refused(capsys):
    with pytest.raises(SystemExit) as stop:
        parse_args(["--trust", "scout"])
    assert stop.value.code == 2
    assert "--trust answers the trust dialog of a window it placed;" in capsys.readouterr().err
    for placed in (["--in-tmux"], ["--tmux-target", "s"], ["--project", "p"]):
        assert parse_args([*placed, "--trust", "scout"]).trust is True


def test_the_start_trust_key_parses_and_a_non_boolean_is_refused():
    assert parse_start({"trust": True}).trust is True
    assert parse_start({}).trust is False
    assert parse_start({"idle": True}).trust is False
    with pytest.raises(AuthoringError) as refused:
        parse_start({"trust": "yes please"})
    assert "start: trust:" in str(refused.value)


def test_the_pane_line_never_carries_trust():
    assert "--trust" in pane.PLACEMENT_FLAGS
    kept = pane.pane_argv(["--in-tmux", "--trust", "--wait", "scout"], None)
    assert "--trust" not in kept and "--in-tmux" not in kept and "scout" in kept


def test_the_dry_run_names_the_real_path_for_the_flag_and_the_key(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    args, launch = launch_for(tmp_path, flags=["--in-tmux", "--trust"])
    flag = trust_line(args, launch, str(link))
    assert flag == f"{os.path.realpath(real)}  (--trust)"
    (tmp_path / "k").mkdir()
    (tmp_path / "off").mkdir()
    (tmp_path / "p").mkdir()
    args, launch = launch_for(tmp_path / "k", "start:\n  trust: true\n", ["--in-tmux"])
    assert trust_on(args, launch) is True
    key = trust_line(args, launch, str(link))
    assert key == f"{os.path.realpath(real)}  (start: trust: in {launch.agent.file})"
    args, launch = launch_for(tmp_path / "off", flags=["--in-tmux"])
    assert trust_line(args, launch, str(link)) is None
    plan = plan_for(tmp_path / "p", "", flags=["--dry-run"])
    with_line = render_dry_run_report(plan, trust=flag).splitlines()
    at = next(i for i, text in enumerate(with_line) if text.startswith("workdir:"))
    assert with_line[at + 1] == f"trust:    {flag}"
    assert "trust:" not in render_dry_run_report(plan)


# ---- reading the dialog --------------------------------------------------------------------

def test_the_dialog_folder_reads_wide_and_wrapped():
    assert upwatch.dialog_folder(WIDE) == FOLDER
    assert upwatch.dialog_folder(NARROW) == FOLDER
    assert upwatch.names_folder(NARROW, FOLDER)
    assert upwatch.dialog_folder("no dialog here\n") is None
    assert upwatch.dialog_folder(" Accessing workspace:\n\n") is None


def test_the_new_wording_reads_wide_and_wrapped_behind_its_bar():
    assert upwatch.dialog_folder(NEW_WIDE) == FOLDER
    assert upwatch.dialog_folder(NEW_NARROW) == LONG
    assert upwatch.names_folder(NEW_NARROW, LONG)
    assert upwatch.dialog_folder(" Trust this folder?\n\n") is None
    assert upwatch.dialog(NEW_WIDE) == upwatch.dialog(NEW_REPOSITORY) == ("trust", "")


def test_the_folder_is_read_from_the_question_that_stands():
    """Words further up the pane are not the dialog."""
    above = " Trust this folder?\n\n /x/other\n\n"
    assert upwatch.dialog_folder(above + NEW_WIDE) == FOLDER
    said = "session start: do you Trust this folder? /x\n"
    assert upwatch.dialog_folder(said) is None


@pytest.mark.parametrize("asks", ["Accessing workspace:", "Trust this folder?"])
def test_a_longer_folder_is_another_folder(asks):
    screen = f" {asks}\n\n /x/ab\n\n Yes, I trust this folder\n"
    assert upwatch.names_folder(screen, "/x/ab")
    assert not upwatch.names_folder(screen, "/x/a")
    assert not upwatch.names_folder(screen.replace("/x/ab", "/x/a"), "/x/ab")


# ---- answering it --------------------------------------------------------------------------

@BOTH_WORDINGS
def test_trust_answers_down_then_enter_to_the_placed_pane(wide):
    fake = Tmux([wide], after_down=after_down(wide))
    signals = []

    def run(arguments, socket=None, env=None, timeout=None):
        # the SessionStart hook signals once Enter has answered the dialog
        if arguments[0] == "wait-for" and signals:
            return SimpleNamespace(returncode=0, stdout="")
        if arguments[0] == "send-keys" and arguments[3] == "Enter":
            signals.append(True)
        return fake(arguments, socket=socket, env=env, timeout=timeout)

    ended = upwatch.wait("up-t", "%7", None, step=0.01, slow=0.05, run=run,
                         socket="sock", trust=FOLDER, sleep=no_sleep)
    assert ended == upwatch.Outcome("up", "trusted")
    assert fake.keys == [("%7", "Down", "sock"), ("%7", "Enter", "sock")]
    said = upwatch.line(ended, "scout", "%7", "w", folder=FOLDER)
    assert f"It trusted {FOLDER}: Down, Enter answered the dialog." in said


@pytest.mark.parametrize("folder", ["/Users/robin/dl/tree", "/Users/robin/dl/repo/sub"])
def test_a_yes_for_a_whole_repository_is_never_given_for_a_folder_of_it(folder):
    fake = Tmux([NEW_REPOSITORY], after_down=after_down(NEW_REPOSITORY))
    ended = upwatch.wait("up-t", "%7", None, step=0.01, slow=0.05, run=fake,
                         trust=folder, sleep=no_sleep)
    assert ended == ("untrusted", "the dialog asks for a whole repository")
    assert fake.keys == []


@BOTH_WORDINGS
def test_another_folder_sends_no_key(wide):
    fake = Tmux([wide], after_down=after_down(wide))
    why = upwatch.answer_trust("%7", FOLDER + "x", wide, None, fake, sleep=no_sleep)
    assert why == "the dialog names another folder"
    assert fake.keys == [] and fake.calls == []
    ended = upwatch.wait("up-t", "%7", None, step=0.01, slow=0.05, run=fake,
                         trust="/elsewhere", sleep=no_sleep)
    assert ended == ("untrusted", "the dialog names another folder")
    assert fake.keys == []


def test_a_cursor_not_on_yes_sends_no_enter():
    fake = Tmux([WIDE])    # Down is taken, the cursor stays on No
    naps = []
    why = upwatch.answer_trust("%7", FOLDER, WIDE, None, fake, sleep=naps.append)
    assert why == "the cursor did not reach Yes"
    assert [key for _, key, _ in fake.keys] == ["Down"]
    assert sum(naps) == pytest.approx(upwatch.CURSOR_WAIT, abs=0.5)
    refused = Tmux([WIDE], take_keys=False)
    assert upwatch.answer_trust("%7", FOLDER, WIDE, None, refused,
                                sleep=no_sleep) == "tmux took no keys"


def test_unsettled_exits_4_names_the_folder_and_ends_in_time(monkeypatch):
    import time
    start = time.monotonic()
    fake = Tmux([WIDE], after_down=AFTER_DOWN)
    placed = TmuxPlacement("s", "w", "@1", False, pane_id="%7")
    monkeypatch.setattr(upwatch, "STEP", 0.01)
    monkeypatch.setattr(upwatch, "wait_up", lambda *a, **k: False)
    monkeypatch.setattr(upwatch, "capture", _stuck(fake))
    monkeypatch.setattr(upwatch, "pane_state", lambda *a, **k: None)
    monkeypatch.setattr(
        upwatch, "send_keys",
        lambda pane_id, key, env, run=None, *, socket=None: fake(
            ["send-keys", "-t", pane_id, key], socket=socket).returncode == 0)
    warned = []
    code = wait_for("scout", placed, "tok", {"PATH": ""}, warned.append,
                    socket="sock", trust=FOLDER)
    assert code == 4
    assert FOLDER in warned[0] and "by hand" in warned[0]
    assert "still there after Down, Enter" in warned[0]
    assert time.monotonic() - start < 5


def _stuck(fake):
    """capture-pane through the fake: the dialog that never goes."""
    def capture(pane_id, env, run=None, *, socket=None):
        return fake(["capture-pane", "-p", "-t", pane_id], socket=socket).stdout
    return capture


def test_keeps_others_session_start_writes_no_config(tmp_path, monkeypatch):
    config = tmp_path / "claude-config"
    config.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    target = config / ".claude.json"
    target.write_text(json.dumps({"projects": {}, "other": 1}))
    left = {}

    def another_writer(arguments):
        if arguments[0] == "send-keys" and arguments[3] == "Down":
            left["text"] = json.dumps({"projects": {}, "other": 2, "theirs": True})
            target.write_text(left["text"])

    fake = Tmux([WIDE], after_down=AFTER_DOWN, on_call=another_writer)
    signals = []

    def run(arguments, socket=None, env=None, timeout=None):
        if arguments[0] == "send-keys" and arguments[3] == "Enter":
            signals.append(1)
        if arguments[0] == "wait-for" and signals:
            return SimpleNamespace(returncode=0, stdout="")
        return fake(arguments, socket=socket, env=env, timeout=timeout)

    ended = upwatch.wait("up-t", "%7", None, step=0.01, slow=0.05, run=run,
                         trust=FOLDER, sleep=no_sleep)
    assert ended == ("up", "trusted")
    assert target.read_text() == left["text"]
    assert json.loads(target.read_text())["theirs"] is True


def test_without_trust_the_dialog_ends_the_wait_and_no_key_is_sent():
    fake = Tmux([WIDE], after_down=AFTER_DOWN)
    ended = upwatch.wait("up-t", "%7", None, step=0.01, slow=0.05, run=fake)
    assert ended == ("trust", "")
    assert fake.keys == []
    assert "Nothing was sent" in upwatch.line(ended, "scout", "%7")
    assert upwatch.CODES["untrusted"] == 4


def test_a_placement_trusts_the_directory_not_the_typing_folder(tmp_path, monkeypatch):
    from sessiontools import start

    work = tmp_path / "work"
    work.mkdir()
    typing = tmp_path / "typing"
    typing.mkdir()
    root = make_agents_root(tmp_path)
    environ = {"AGENTS_DIR": root, "PATH": os.environ.get("PATH", ""),
               "SESSIONS_DIR": os.path.join(root, "sessions"),
               "HOME": str(tmp_path), "TMPDIR": str(tmp_path)}
    args = parse_args(["--tmux-target", "main:x", "--trust", "--directory", str(work),
                       "scout"])
    placed = SimpleNamespace()
    seen = {}
    monkeypatch.setattr(start, "account_realm", lambda _environ=None: SimpleNamespace(socket=None))
    monkeypatch.setattr(start, "environment_warnings", lambda *a, **k: [])
    monkeypatch.setattr(start, "ready_server", lambda *a, **k: None)
    monkeypatch.setattr(start, "_holder_read", lambda *a, **k: (False, None))
    monkeypatch.setattr(start, "_offer", lambda launch: (launch, True))
    monkeypatch.setattr(start, "entered_dir", lambda _environ, cwd=None: str(typing))
    monkeypatch.setattr(start, "place_pane", lambda *a, **k: placed)
    monkeypatch.setattr(start, "receipt", lambda *a, **k: "placed")
    monkeypatch.setattr(start, "wait_for",
                        lambda *a, **k: seen.update(k) or 0)
    code = start.place(args, ["--directory", str(work), "scout"], "main", "x", False,
                       environ=environ, warn=lambda _line: None)
    assert code == 0
    assert seen["trust"] == os.path.realpath(work)
    assert seen["trust"] != os.path.realpath(typing)
