"""A placed start sweeps the launch dirs no live pane names.

A token dir is live while some pane on some live tmux server has a start
command that names it; unknown is keep. No real tmux and no real socket:
a plain file stands in for each socket, and `tmux.run` is faked.
"""

from __future__ import annotations

import os
import subprocess

import pytest
from test_placed_inherit import outer

from sessiontools import start, tmux
from sessiontools.start import pane
from sessiontools.start.errors import EXIT_OK

NOW = 2_000_000_000.0
TOKEN = "0123456789abcdef"


@pytest.fixture(autouse=True)
def private_home(tmp_path, monkeypatch):
    for name in ("HOME", "TMPDIR"):
        folder = tmp_path / name.lower()
        folder.mkdir()
        monkeypatch.setenv(name, str(folder))


@pytest.fixture
def env(tmp_path):
    return {"SESSION_STATE_DIR": str(tmp_path / "state"),
            "TMUX_TMPDIR": str(tmp_path / "tmux")}


def launch_dir(env, token=TOKEN, age=pane.SWEEP_AGE_SECONDS + 60):
    """A token dir holding both files, AGE seconds older than NOW."""
    pane.write_message_file("hello", token, env)
    path = os.path.dirname(pane.write_inherit_file({}, token, env))
    os.utime(path, (NOW - age, NOW - age))
    return path


def whole(path):
    return set(os.listdir(path)) == {pane.INHERIT_FILE, pane.MESSAGE_FILE}


@pytest.fixture
def commands(monkeypatch):
    """What `start_commands` answers (set `.value`), and how often asked."""
    class Fake:
        def __init__(self):
            self.value: list[str] | None = []
            self.asked = 0

        def __call__(self, env=None):
            self.asked += 1
            return self.value

    fake = Fake()
    monkeypatch.setattr(tmux, "start_commands", fake)
    return fake


def sweep(env):
    return pane.sweep_launches(env, now=NOW)


# ---------- the sweep -----------------------------------------------------------

def test_an_old_dir_no_command_names_is_swept(env, commands):
    path = launch_dir(env)
    commands.value = ["zsh", "session start --inherit-file /elsewhere/inherit.json scout"]
    assert sweep(env) == [path]
    assert not os.path.exists(path)


def test_a_dir_under_an_hour_old_is_kept(env, commands):
    young = launch_dir(env, age=pane.SWEEP_AGE_SECONDS - 60)
    old = launch_dir(env, token="f" * 16)
    assert sweep(env) == [old]
    assert whole(young)


def test_a_dir_a_command_names_is_kept(env, commands):
    named = launch_dir(env)
    other = launch_dir(env, token="f" * 16)
    commands.value = [f'"session start --inherit-file {named}/inherit.json scout"']
    assert sweep(env) == [other]
    assert whole(named)


def test_unknown_commands_keep_every_dir(env, commands):
    path = launch_dir(env)
    commands.value = None
    assert sweep(env) == []
    assert commands.asked == 1
    assert whole(path)


def test_a_stray_file_keeps_the_dir(env, commands):
    path = launch_dir(env)
    with open(os.path.join(path, "stray"), "w") as handle:
        handle.write("x")
    os.utime(path, (NOW - 7200, NOW - 7200))
    assert sweep(env) == []
    assert commands.asked == 1
    assert os.path.exists(os.path.join(path, "stray"))
    assert os.path.exists(os.path.join(path, pane.MESSAGE_FILE))
    assert os.path.exists(os.path.join(path, pane.INHERIT_FILE))


def test_a_dir_that_is_not_ours_is_kept(env, commands, monkeypatch):
    path = launch_dir(env)
    monkeypatch.setattr(pane.os, "getuid", lambda: os.lstat(path).st_uid + 1)
    assert sweep(env) == []
    assert whole(path)


def test_a_symlink_to_an_old_dir_is_kept(tmp_path, env, commands):
    target = launch_dir(env)
    elsewhere = str(tmp_path / "elsewhere")
    os.rename(target, elsewhere)
    os.symlink(elsewhere, target)
    os.utime(target, (NOW - 7200, NOW - 7200), follow_symlinks=False)
    assert sweep(env) == []
    assert os.path.islink(target) and whole(elsewhere)


@pytest.mark.parametrize("name", ["not-a-hex-token!", "0123456789abcde", "0123456789ABCDEF"])
def test_a_name_that_is_no_token_is_kept(env, commands, name):
    path = launch_dir(env, token=name)
    assert sweep(env) == []
    assert whole(path)


def test_with_no_old_dir_tmux_is_never_asked(env, commands):
    assert sweep(env) == []  # no launches folder at all
    launch_dir(env, age=0)
    assert sweep(env) == []
    assert commands.asked == 0


def test_an_error_returns_what_was_removed_so_far(env, commands, monkeypatch):
    paths = {launch_dir(env), launch_dir(env, token="f" * 16)}
    real, done = os.rmdir, []

    def once(path):
        if done:
            raise RuntimeError("boom")
        done.append(path)
        real(path)

    with monkeypatch.context() as patch:  # teardown needs the real rmdir
        patch.setattr(os, "rmdir", once)
        assert sweep(env) == done
    assert len(done) == 1 and done[0] in paths


# ---------- start_commands ------------------------------------------------------

@pytest.fixture
def stand_ins(tmp_path, env, monkeypatch):
    """A uid folder and a realm folder of stand-in sockets. `.outputs` maps
    what tmux is told (a name, or a path) to (exit code, stdout)."""
    class Servers:
        named = tmp_path / "tmux" / f"tmux-{os.getuid()}"
        realm = tmp_path / "realm"

        def __init__(self):
            self.outputs: dict[str, tuple[int, str]] = {}
            self.dead: set[str] = set()
            self.calls: list[tuple] = []

        def add(self, folder, name, stdout="", code=0):
            folder.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text("")
            told = name if folder == self.named else str(folder / name)
            self.outputs[told] = (code, stdout)
            return told

    fake = Servers()

    def run(arguments, socket=None, env=None, timeout=None):
        fake.calls.append((arguments, socket, timeout))
        code, stdout = fake.outputs[socket]
        return subprocess.CompletedProcess(arguments, code, stdout, "")

    monkeypatch.setattr(tmux, "run", run)
    monkeypatch.setattr(tmux, "_socket_kind", lambda path: path.is_file())
    monkeypatch.setattr(tmux, "answers", lambda path: path.name not in fake.dead)
    monkeypatch.setattr(tmux, "realm_dir", lambda env=None: fake.realm)
    return fake


def test_every_live_server_is_read_by_name_or_by_path(env, stand_ins):
    stand_ins.add(stand_ins.named, "default", "one\n\ntwo\n")
    shared = stand_ins.add(stand_ins.realm, "gold", "three\n")
    stand_ins.add(stand_ins.named, "gone", code=1)
    stand_ins.dead.add("gone")
    assert tmux.start_commands(env) == ["one", "two", "three"]
    listing = ["list-panes", "-a", "-F", "#{pane_start_command}"]
    assert stand_ins.calls == [(listing, "default", 5), (listing, shared, 5)]


def test_an_unreadable_realm_dir_is_unknown(env, stand_ins):
    stand_ins.add(stand_ins.named, "default", "one\n")
    stand_ins.realm.write_text("a file: it exists and cannot be listed")
    assert tmux.start_commands(env) is None


def test_a_missing_realm_dir_adds_no_servers(env, stand_ins):
    assert not stand_ins.realm.exists()
    stand_ins.add(stand_ins.named, "default", "one\n")
    assert tmux.start_commands(env) == ["one"]


def test_a_live_server_that_exits_1_is_unknown(env, stand_ins):
    stand_ins.add(stand_ins.named, "default", "one\n")
    stand_ins.add(stand_ins.named, "work", code=1)
    assert tmux.start_commands(env) is None


@pytest.mark.parametrize("error", [OSError("no tmux"), subprocess.TimeoutExpired("tmux", 5)])
def test_a_server_that_cannot_be_asked_is_unknown(env, stand_ins, monkeypatch, error):
    stand_ins.add(stand_ins.named, "default")

    def broken(*args, **kwargs):
        raise error

    monkeypatch.setattr(tmux, "run", broken)
    assert tmux.start_commands(env) is None


def test_a_socket_that_cannot_be_stated_is_unknown(env, stand_ins, monkeypatch):
    stand_ins.add(stand_ins.named, "default", "one\n")
    stand_ins.add(stand_ins.realm, "locked", "two\n")
    monkeypatch.setattr(tmux, "_socket_kind",
                        lambda path: None if path.name == "locked" else path.is_file())
    assert tmux.start_commands(env) is None


def test_socket_kind_is_none_only_for_a_stat_that_fails_otherwise(tmp_path):
    shut = tmp_path / "shut"
    shut.mkdir()
    (shut / "s").write_text("")
    assert tmux._socket_kind(shut / "s") is False          # a file, not a socket
    assert tmux._socket_kind(tmp_path / "gone") is False   # gone since the listing
    shut.chmod(0o600)                                      # no search: stat is EACCES
    try:
        assert tmux._socket_kind(shut / "s") is None
    finally:
        shut.chmod(0o700)


def test_a_pane_on_a_realm_socket_keeps_the_dir_it_names(env, stand_ins):
    named = launch_dir(env)
    other = launch_dir(env, token="f" * 16)
    shared = stand_ins.add(stand_ins.realm, "gold",
                         f"session start --inherit-file {named}/inherit.json scout\n")
    assert "/" in shared
    assert sweep(env) == [other]
    assert whole(named)
    assert [call[1] for call in stand_ins.calls] == [shared]


# ---------- the placed start ----------------------------------------------------

def test_a_placed_start_whose_sweep_raises_still_succeeds(tmp_path, monkeypatch, capsys):
    swept = []

    def broken(environ=None):
        swept.append(capsys.readouterr().out)
        raise RuntimeError("the sweep broke")

    monkeypatch.setattr(start, "sweep_launches", broken)
    code, _call, _state = outer(tmp_path, monkeypatch, "--in-tmux", "--no-switch", "scout")
    assert code == EXIT_OK
    [before] = swept  # called once, after the receipt
    assert "scout" in before
    after = capsys.readouterr()
    assert after.out == "" and "the sweep broke" not in after.err
