"""`session start --wait` (sessiontools.start.upwatch) and the hook it waits
on (hooks/session-info up).

A seat stuck on a dialog before its session starts fires no hook, so the
placing launcher waits on the tmux channel the SessionStart hook signals,
and when it never comes, reads the pane and ends with what it found. The
pure parts run on a fake tmux; the channel, the hook and a pane showing a
dialog run on the private tmux server conftest gives every test (its own
TMUX_TMPDIR).
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from sessiontools.start import upwatch

HOOK = Path(__file__).resolve().parent.parent / "hooks" / "session-info"

TRUST_SCREEN = """\
 Accessing workspace:
 /tmp/scratch/project
 Quick safety check: Is this a project you created or one you trust?
 Claude Code'll be able to read, edit, and execute files here.
 ❯ No, exit
   Yes, I trust this folder
 enter to confirm · esc to cancel
"""

MCP_SCREEN = """\
  New MCP server found in this project: mailbridge
  MCP servers may execute code or access system resources.
    Use this MCP server
    Use this and all future MCP servers in this project
  ❯ Continue without using this MCP server
  enter to confirm · esc to reject
"""


# ---- the screen ------------------------------------------------------------------------------

def test_the_trust_dialog_is_named():
    assert upwatch.dialog(TRUST_SCREEN) == ("trust", "")


def test_the_mcp_approval_is_named_with_its_server():
    assert upwatch.dialog(MCP_SCREEN) == ("mcp", "mailbridge")


def test_a_screen_with_neither_is_none():
    assert upwatch.dialog("╭──╮\n│ > │\n╰──╯\n") is None


def test_the_channel_is_the_launch_token():
    assert upwatch.channel("0123456789abcdef") == "up-0123456789abcdef"


# ---- the rounds, on a fake tmux ----------------------------------------------------------------

class FakeTmux:
    """Answers wait-for from SIGNALS (one bool per round), capture-pane from
    SCREENS (one string, or None for a pane that is gone) and
    display-message from STATE (the program state) and DEAD (a dead
    pane's status, or None for a live one)."""

    def __init__(self, signals, screens, state="", dead=None):
        self.signals, self.screens, self.calls = list(signals), list(screens), []
        self.sockets = []
        self.state, self.dead = state, dead

    def __call__(self, arguments, socket=None, env=None, timeout=None):
        self.calls.append(arguments[0])
        self.sockets.append(socket)
        if arguments[0] == "wait-for":
            if self.signals and self.signals.pop(0):
                return SimpleNamespace(returncode=0, stdout="")
            raise subprocess.TimeoutExpired(arguments, timeout)
        if arguments[0] == "display-message":
            dead = "0\t\t" if self.dead is None else f"1\t{self.dead}\t"
            return SimpleNamespace(returncode=0, stdout=dead + self.state + "\n")
        screen = self.screens.pop(0) if self.screens else ""
        if screen is None:
            return SimpleNamespace(returncode=1, stdout="")
        return SimpleNamespace(returncode=0, stdout=screen)


def run_wait(signals, screens, state="", dead=None, slow=0.05):
    fake = FakeTmux(signals, screens, state, dead)
    ended = upwatch.wait("up-t", "%3", None, step=0.01, slow=slow, run=fake)
    return ended, fake


def test_a_signal_in_the_first_round_is_up_and_reads_no_screen():
    ended, fake = run_wait([True], [])
    assert ended == ("up", "")
    assert fake.calls == ["wait-for"]


def test_the_trust_dialog_ends_the_wait_at_once():
    ended, fake = run_wait([False] * 9, [TRUST_SCREEN] * 9)
    assert ended == ("trust", "")
    assert fake.calls == ["wait-for", "capture-pane", "display-message"]


def test_the_mcp_approval_ends_it_with_the_servers_name():
    ended, _ = run_wait([False, False], ["plain", MCP_SCREEN])
    assert ended == ("mcp", "mailbridge")


def test_quiet_rounds_until_slow_end_it_as_a_slow_start():
    ended, fake = run_wait([False] * 9, ["plain"] * 9, slow=0.05)
    assert ended == ("slow", "")
    assert fake.calls.count("wait-for") == 5


def test_a_signal_before_slow_is_up():
    ended, _ = run_wait([False, False, True], ["plain"] * 2, slow=0.05)
    assert ended == ("up", "")


def test_a_running_program_with_no_signal_is_a_start_not_a_slow_one():
    """A seat whose plugin has no `up` verb yet never signals; tmux 3.9's
    program state says it runs, and that is a start."""
    for state in upwatch.RUNNING:
        ended, _ = run_wait([False] * 9, ["plain"] * 9, state=state)
        assert ended == ("up", ""), state


def test_a_blocked_program_on_the_trust_dialog_is_still_the_dialog():
    ended, _ = run_wait([False], [TRUST_SCREEN], state="blocked")
    assert ended == ("trust", "")


def test_a_dialog_on_screen_beats_a_running_state():
    ended, _ = run_wait([False], [MCP_SCREEN], state="idle")
    assert ended == ("mcp", "mailbridge")


def test_a_pane_that_is_gone_ends_it():
    ended, fake = run_wait([False, False], [None])
    assert ended == ("gone", "")
    assert fake.calls == ["wait-for", "capture-pane"]


def test_a_dead_pane_ends_it_with_its_status_whatever_its_screen_shows():
    ended, _ = run_wait([False], [TRUST_SCREEN], dead="3")
    assert ended == ("dead", "3")


def test_a_tmux_that_cannot_be_read_is_gone_not_a_spin():
    def broken(arguments, socket=None, env=None, timeout=None):
        raise OSError("no tmux")
    assert upwatch.wait("up-t", "%3", None, step=0.01, slow=0.05, run=broken) == ("gone", "")


def test_wait_asks_the_socket():
    """Every call of a wait, through all three readers, goes to SOCKET."""
    fake = FakeTmux([False, False], ["plain", "plain"])
    ended = upwatch.wait("up-t", "%3", None, step=0.01, slow=0.02, run=fake, socket="/s/kin")
    assert ended == ("slow", "")
    assert fake.calls == ["wait-for", "capture-pane", "display-message"] * 2
    assert fake.sockets == ["/s/kin"] * 6


# ---- the line and the code -----------------------------------------------------------------------

def test_each_end_has_its_code():
    assert upwatch.CODES == {"up": 0, "trust": 4, "mcp": 4, "slow": 5, "gone": 6, "dead": 6,
                             "untrusted": 4}


def test_a_dialogs_line_names_seat_pane_window_and_keys_and_sends_nothing():
    said = upwatch.line(upwatch.Outcome("trust"), "scout", "%3", "scout")
    assert said.startswith("scout (pane %3, window scout) is on the trust dialog: ")
    assert "Down then Enter trusts the folder" in said
    assert "Nothing was sent: tmux send-keys -t %3 ..." in said
    said = upwatch.line(upwatch.Outcome("mcp", "mailbridge"), "scout", "%3")
    assert said.startswith("scout (pane %3) is on the MCP approval for mailbridge: Enter ")
    assert "\n" not in said


def test_the_other_lines_send_no_keys_hint():
    for ended, words in [(upwatch.Outcome("up"), "is up: its session started."),
                         (upwatch.Outcome("slow"), "has not started after 60 s"),
                         (upwatch.Outcome("gone"), "closed before its session started."),
                         (upwatch.Outcome("dead", "3"), "(status 3): tmux capture-pane -p -t %3")]:
        said = upwatch.line(ended, "scout", "%3")
        assert words in said, said
        assert "send-keys" not in said


# ---- the registration ----------------------------------------------------------------------

def test_up_is_registered_for_startup_and_resume_only():
    """A /clear or a compaction keeps SESSIONTOOLS_UP in the pane: signalled
    again with nobody waiting, the channel would stay woken on the server."""
    import json
    entries = json.loads((HOOK.parent / "hooks.json").read_text())["hooks"]["SessionStart"]
    up = [e for e in entries if e["hooks"][0]["command"].endswith(" up")]
    assert [e.get("matcher") for e in up] == ["startup|resume"]
    others = [e.get("matcher") for e in entries if e not in up]
    assert others == [None, None, None]


# ---- the real channel, the real hook, a real pane ---------------------------------------------

def tmux(*arguments, env=None):
    return subprocess.run(["tmux", *arguments], capture_output=True, text=True, timeout=10,
                          env=env, check=False)


@pytest.fixture
def server():
    if not shutil_which("tmux"):
        pytest.skip("needs tmux")
    r = tmux("new-session", "-d", "-s", "upw", "-x", "80", "-y", "24")
    assert r.returncode == 0, r.stderr
    yield
    tmux("kill-server")


def shutil_which(name):
    import shutil
    return shutil.which(name)


def test_a_signal_before_the_wait_is_kept(server):
    assert tmux("wait-for", "-S", "up-early").returncode == 0
    t = time.monotonic()
    assert upwatch.wait_up("up-early", 3, None) is True
    assert time.monotonic() - t < 2


def test_the_hook_signals_its_channel_and_is_silent_without_it(server):
    env = dict(os.environ)
    env.pop("SESSIONTOOLS_UP", None)
    r = subprocess.run([str(HOOK), "up"], check=False, input="{}", capture_output=True, text=True,
                       timeout=10, env=env)
    assert (r.returncode, r.stdout) == (0, "")
    assert upwatch.wait_up("up-hooked", 0.5, None) is False
    r = subprocess.run([str(HOOK), "up"], check=False, input="{}", capture_output=True, text=True,
                       timeout=10, env={**env, "SESSIONTOOLS_UP": "up-hooked"})
    assert (r.returncode, r.stdout) == (0, "")
    assert upwatch.wait_up("up-hooked", 3, None) is True


def test_a_real_pane_on_the_trust_dialog_then_closed_then_dead(server, tmp_path):
    screen = tmp_path / "trust.txt"
    screen.write_text(TRUST_SCREEN)
    pane = tmux("new-window", "-d", "-P", "-F", "#{pane_id}", f"cat {screen}; sleep 30"
                ).stdout.strip()
    time.sleep(0.5)
    assert upwatch.wait("up-never", pane, None, step=0.3, slow=0.6) == ("trust", "")
    tmux("kill-pane", "-t", pane)
    assert upwatch.wait("up-never", pane, None, step=0.3, slow=0.6) == ("gone", "")
    dead = tmux("new-window", "-d", "-P", "-F", "#{pane_id}", "sleep 0.5; exit 3"
                ).stdout.strip()
    tmux("set-option", "-p", "-t", dead, "remain-on-exit", "on")
    time.sleep(1.5)
    if tmux("display-message", "-p", "-t", dead, "#{pane_dead}").stdout.strip() != "1":
        pytest.skip("the pane closed before remain-on-exit was set")
    assert upwatch.wait("up-never", dead, None, step=0.3, slow=0.6) == ("dead", "3")
