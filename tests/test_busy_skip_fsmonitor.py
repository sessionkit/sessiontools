"""A harness daemon is not work (`claude_code.HARNESS_DAEMONS`).

Claude Code starts git's file watcher for itself under a `sh -c` wrapper
that ties it to claude's stdin. The wrapper is a DIRECT child of claude, so
`is_tool_shell` took it for a Bash tool call and the daemon under it for
work: a seat that ran one read BUSY in the pane signal and FAIL in park's
`work` check (and so `session reap --class idle` kept it) for as long as
the daemon lived. The shapes below are the measured ones, the git `-c`
list cut short; every table is synthetic.
"""

from __future__ import annotations

import pytest

from sessiontools import claude_code as cc
from sessiontools import park, procs
from sessiontools.claude_code import PANE_BUSY, PANE_FREE, Reading
from sessiontools.procs import Proc

SID = "b05e0000-0000-4000-8000-0000000000f5"
START = "Sun Jun  9 01:00:00 2030"
T0 = procs.parse_ctime(START)
CLAUDE = 6000

GIT_DAEMON = ("/usr/local/bin/git -c protocol.ext.allow=never -c core.alternateRefsCommand=f() "
              "{ git --git-dir=\"$1\" for-each-ref --format='%(objectname)'; }; f "
              "-c gc.auto=0 -c core.askPass= -c core.quotePath=false fsmonitor--daemon run")
#: The wrapper and its stopper subshell: `ps` shows both with this argv.
WRAPPER = ("/bin/sh -c exec 3<&0; \"$@\" & watcher=$!; (read -r _ <&3; kill 0) & "
           "stopper=$!; wait $watcher; kill $stopper sh " + GIT_DAEMON)


def tool_shell(command: str) -> str:
    """A Bash tool call as Claude Code runs it (the shape test_pane_reading pins)."""
    return ("/usr/local/bin/bash -c source /Users/u/.claude/shell-snapshots/"
            "snapshot-bash-1907254800000-zh6e7c.sh 2>/dev/null || true && eval '"
            + command + "' < /dev/null && pwd -P >| /tmp/claude-9096-cwd")


class Seat:
    """A fake idle seat: claude, and what the test hangs under it."""

    def __init__(self):
        self.table: dict[int, Proc] = {1: Proc(1, 0, T0, "/sbin/launchd"),
                                       CLAUDE: Proc(CLAUDE, 1, T0, f"claude --session-id {SID}")}
        self._next = CLAUDE + 10
        self.session = cc.Session(id=SID, harness=cc.HARNESS, busy=False, raw_status="idle",
                                  updated_at=T0 + 60, pid=CLAUDE, proc_start=START)

    def add(self, command: str, parent: int = CLAUDE) -> int:
        pid = self._next
        self._next += 1
        self.table[pid] = Proc(pid, parent, T0 + 2, command)
        return pid

    def fsmonitor(self) -> Seat:
        """The measured tree: wrapper -> the git daemon, and the stopper."""
        wrapper = self.add(WRAPPER)
        self.add(GIT_DAEMON, parent=wrapper)
        self.add(WRAPPER, parent=wrapper)
        return self

    def reading(self) -> Reading:
        return cc.pane_reading(self.session, self.table)

    def work(self) -> park.Check:
        return park.check_work(self.session, self.table, park.Facts())


@pytest.mark.parametrize("command", [WRAPPER, GIT_DAEMON])
def test_the_wrapper_and_its_daemon_are_a_harness_daemon(command):
    assert cc.is_harness_daemon(command)


@pytest.mark.parametrize("command", [
    tool_shell("git fsmonitor--daemon run"),    # a Bash call running it: work
    tool_shell("git status"),
    "/usr/local/bin/git status",
    "/bin/sh -c run",                           # the tail's last word only
    "/bin/sh -c exec watcher fsmonitor--daemon run",     # the tail, no git word
    "/bin/sh -c git fsmonitor--daemon run && sleep 30",  # git and the words, not the tail
    "fsmonitor--daemon run",
    "",
    None,
])
def test_anything_else_is_not(command):
    assert not cc.is_harness_daemon(command)


def test_the_wrapper_is_not_a_tool_shell():
    assert not cc.is_tool_shell(WRAPPER)
    assert cc.is_tool_shell(tool_shell("sleep 1"))


def test_a_seat_running_only_the_daemon_is_free():
    assert Seat().fsmonitor().reading() == Reading(PANE_FREE, "nothing live")


def test_its_work_check_passes():
    got = Seat().fsmonitor().work()
    assert (got.word, got.why) == (park.PASS, "nothing running")


def test_real_work_beside_the_daemon_is_still_work():
    seat = Seat().fsmonitor()
    shell = seat.add(tool_shell("sleep 30"))
    seat.add("sleep 30", parent=shell)
    assert seat.reading() == Reading(PANE_BUSY, "work: sleep 30")
    assert seat.work().word == park.FAIL


def test_the_daemon_under_a_tool_shell_is_still_work():
    """Only the harness's own wrapper is skipped: a Bash call that started
    the daemon still holds it under its tool shell."""
    seat = Seat()
    shell = seat.add(tool_shell("git fsmonitor--daemon run"))
    seat.add(GIT_DAEMON, parent=shell)
    assert seat.reading().word == PANE_BUSY
    assert seat.work().word == park.FAIL
