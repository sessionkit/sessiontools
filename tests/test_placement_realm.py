"""Placement into sessions with dots in their names, `sockets()` over the
shared socket folder, and the server's realm (`start.realm`): real tmux,
scratch servers only; `place` and the dry run run on stubs."""

from __future__ import annotations

import os
import pwd
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest
import settings_support
from _shorttmp import short_tmp
from test_start_placement import outer

from sessiontools import tmux
from sessiontools.start import placement, realm
from sessiontools.start.errors import EXIT_OK, EXIT_USAGE, LaunchError

pytestmark = pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")


@pytest.fixture
def scratch(monkeypatch):
    """A short TMPDIR (a socket path is capped near 104 bytes, so not
    tmp_path) and a list of servers to kill, each by `-L` name or path."""
    folder = Path(short_tmp("st-realm-"))
    monkeypatch.setenv("TMPDIR", str(folder))
    servers: list[str] = []
    yield folder, servers
    for server in servers:
        tmux.run(["kill-server"], server, timeout=10)
    shutil.rmtree(folder, ignore_errors=True)


def _name() -> str:
    return f"st-{uuid.uuid4().hex[:8]}"


def _ok(arguments: list[str], server: str) -> str:
    done = tmux.run(arguments, server, timeout=10)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


@pytest.mark.needs_host
def test_near_match(scratch):
    folder, servers = scratch
    server = _name()
    servers.append(server)
    names = [".tess", "a.b", "a"]
    _ok(["-f", "/dev/null", "new-session", "-d", "-s", names[0], "sleep 60"], server)
    for name in names[1:]:
        _ok(["new-session", "-d", "-s", name, "sleep 60"], server)
    made = _ok(["list-sessions", "-F", "#{session_name}"], server).splitlines()
    if sorted(made) != sorted(names):
        pytest.skip(f"this tmux renames dotted session names: {made}")
    # session_exists asks the AMBIENT server: make that the scratch one.
    ambient = _ok(["display-message", "-p", "#{socket_path},#{pid},0"], server)
    environ = dict(os.environ, TMUX=ambient)

    for name in names:
        assert placement.session_exists(name, environ) is True, name
    assert placement.session_exists(".tes", environ) is False

    for name in (".tess", "a.b"):
        sequence = placement.placement_sequence("sleep 60", str(folder), name, "seat",
                                                uuid.uuid4().hex[:8], {})
        pane_id = _ok(sequence, server).split()[1]
        landed = _ok(["display-message", "-p", "-t", pane_id, "#{session_name}"], server)
        assert landed == name


@pytest.mark.needs_host
def test_shared_socket(scratch):
    folder, servers = scratch
    realm = folder / "realm"
    realm.mkdir()
    settings_support.write_session_settings(Path(os.environ["HOME"]),
                                            {"tmux": {"realm-dir": str(realm)}})
    shared = str(realm / "r1")
    mine = _name()
    servers += [mine, shared]
    _ok(["-f", "/dev/null", "new-session", "-d", "sleep 60"], mine)
    subprocess.run([tmux.TMUX_BIN, "-S", shared, "-f", "/dev/null",
                    "new-session", "-d", "sleep 60"],
                   check=True, capture_output=True, timeout=10)

    assert tmux.sockets() == [mine, shared]


@pytest.fixture
def realm_server(scratch, monkeypatch):
    """The settings name realm `mine` and a scratch socket PATH; no server
    is there yet. HOME is the wall's, and nothing else feeds the server a
    config file or a shell."""
    folder, servers = scratch
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setenv("SHELL", "/bin/sh")
    path = str(folder / "s")
    servers.append(path)
    settings_support.write_session_settings(Path(os.environ["HOME"]),
                                            {"tmux": {"realm": "mine", "socket": path}})
    return folder, realm.account_realm()


def _up(server: str, tag: str | None = None) -> None:
    _ok(["-f", "/dev/null", "new-session", "-d", "-s", "there", "sleep 60"], server)
    if tag:
        _ok(["set-option", "-s", "@realm", tag], server)


def _windows(server: str) -> int:
    return len(_ok(["list-windows", "-a", "-F", "#{window_id}"], server).splitlines())


def _tag(server: str) -> str:
    return _ok(["show-options", "-sv", "@realm"], server)


@pytest.mark.needs_host
def test_down(realm_server):
    folder, mine = realm_server
    assert realm.server_tag(mine.socket) is None

    boot_tag = realm.ready_server(mine)
    assert boot_tag == "mine"
    placed = placement.place_pane("sleep 60", str(folder), "home", "seat",
                                  uuid.uuid4().hex[:8], False, {},
                                  socket=mine.socket, boot_tag=boot_tag)

    assert placed.created_session
    assert _tag(mine.socket) == "mine"


@pytest.mark.needs_host
def test_untagged(realm_server):
    _folder, mine = realm_server
    _up(mine.socket)
    assert realm.server_tag(mine.socket) == ""
    before = _windows(mine.socket)

    assert realm.ready_server(mine) is None

    assert _tag(mine.socket) == "mine"
    assert _windows(mine.socket) == before
    # Tagged for this realm now: nothing more to do.
    assert realm.ready_server(mine) is None


@pytest.mark.needs_host
def test_wrong_realm(realm_server):
    _folder, mine = realm_server
    _up(mine.socket, tag="other")
    before = _windows(mine.socket)

    with pytest.raises(LaunchError) as refused:
        realm.ready_server(mine)

    assert refused.value.code == EXIT_USAGE
    assert "realm other" in str(refused.value)
    assert "realm mine" in str(refused.value)
    assert _tag(mine.socket) == "other"
    assert _windows(mine.socket) == before


@pytest.mark.needs_host
def test_other_owner(realm_server, monkeypatch):
    _folder, mine = realm_server
    _up(mine.socket)
    before = _windows(mine.socket)
    monkeypatch.setattr(realm, "socket_owner", lambda *_a, **_k: os.getuid() + 1)

    with pytest.raises(LaunchError) as refused:
        realm.ready_server(mine)

    assert refused.value.code == EXIT_USAGE
    assert "sudo -n -u" in str(refused.value)
    assert _windows(mine.socket) == before
    assert realm.server_tag(mine.socket) == ""


def test_account_realm_defaults():
    login = pwd.getpwuid(os.getuid()).pw_name
    assert realm.account_realm() == realm.Realm(name=login, socket="default")

    settings_support.write_session_settings(
        Path(os.environ["HOME"]), {"tmux": {"realm": "gold", "socket": "shared"}})
    assert realm.account_realm() == realm.Realm(name="gold", socket="shared")


# ---------- `place` and the dry run, through `start.main`: no real tmux ----------


@pytest.fixture
def stubbed(tmp_path, monkeypatch):
    """A HOME and TMPDIR of the test's own, a server this uid owns, and every
    tmux call recorded instead of run. Returns the calls, `(arguments, socket)`."""
    for variable, name in (("HOME", "home"), ("TMPDIR", "tmp")):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(variable, str(tmp_path / name))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(realm, "socket_owner", lambda *a, **k: os.getuid())
    ran = []

    def run(arguments, socket=None, env=None, timeout=None):
        ran.append((list(arguments), socket))
        code = 0 if arguments[0] == "set-option" else 1
        return subprocess.CompletedProcess(arguments, code, "", "")

    monkeypatch.setattr(tmux, "run", run)
    return ran


def _server(monkeypatch, name: str, tag: str | None, socket: str = "/s/kin") -> None:
    """The settings name realm NAME and SOCKET; the server's tag reads TAG."""
    settings_support.write_session_settings(Path(os.environ["HOME"]),
                                            {"tmux": {"realm": name, "socket": socket}})
    monkeypatch.setattr(realm, "server_tag", lambda *a, **k: tag)


def _tagged(ran) -> list:
    return [(arguments, socket) for arguments, socket in ran if "set-option" in arguments]


def _place(tmp_path, monkeypatch):
    return outer(tmp_path, monkeypatch, "--tmux-target", "eng", "scout")


def test_place_refuses_a_wrong_realm_before_place_pane(stubbed, tmp_path, monkeypatch,
                                                       capsys):
    _server(monkeypatch, "mine", "other")
    code, call, _state = _place(tmp_path, monkeypatch)
    assert code == EXIT_USAGE
    assert "tagged for realm other, not realm mine" in capsys.readouterr().err
    assert call is None
    assert _tagged(stubbed) == []


def test_place_hands_place_pane_the_socket_and_boot_tag(stubbed, tmp_path, monkeypatch,
                                                        capsys):
    _server(monkeypatch, "kin", None)
    code, call, _state = _place(tmp_path, monkeypatch)
    assert code == EXIT_OK, capsys.readouterr().err
    assert (call.socket, call.boot_tag) == ("/s/kin", "kin")
    monkeypatch.setattr(realm, "server_tag", lambda *a, **k: "kin")
    (tmp_path / "again").mkdir()
    code, call, _state = _place(tmp_path / "again", monkeypatch)
    assert code == EXIT_OK, capsys.readouterr().err
    assert (call.socket, call.boot_tag) == ("/s/kin", None)
    assert _tagged(stubbed) == []


def test_place_tags_an_untagged_server(stubbed, tmp_path, monkeypatch, capsys):
    _server(monkeypatch, "kin", "")
    code, call, _state = _place(tmp_path, monkeypatch)
    assert code == EXIT_OK, capsys.readouterr().err
    assert _tagged(stubbed) == [(["set-option", "-s", "@realm", "kin"], "/s/kin")]
    assert (call.socket, call.boot_tag) == ("/s/kin", None)


def test_dry_run_refuses_a_wrong_realm(stubbed, tmp_path, monkeypatch, capsys):
    _server(monkeypatch, "mine", "other")
    code, call, _state = outer(tmp_path, monkeypatch,
                               "--dry-run", "--tmux-target", "eng", "scout")
    assert code == EXIT_USAGE
    assert "tagged for realm other, not realm mine" in capsys.readouterr().err
    assert call is None
    assert _tagged(stubbed) == []
