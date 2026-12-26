"""The pi row and its launch gate."""

from __future__ import annotations

import pytest

from sessiontools.start import agentfile
from sessiontools.start.errors import LaunchError
from sessiontools.start.identity import SessionIdentity
from sessiontools.start.plan import build_vendor_argv
from sessiontools.start.policy import check_vendor_gate

ENV = {"PI_CODING_AGENT_DIR": "/x"}


def _argv(vendor, tmp_path):
    return build_vendor_argv(
        vendor, {}, identity=SessionIdentity("sid-9", str(tmp_path), False, {}),
        initial_message="hello", directory=str(tmp_path), dry_run=True)


def test_pi_argv(tmp_path):
    argv = _argv("pi", tmp_path)
    assert argv[:2] == ["pi", "--no-extensions"]
    at = argv.index("--session-id")
    assert argv[at + 1] == "sid-9"
    assert "--" not in argv


def test_claude_argv_has_no_fixed_args(tmp_path):
    assert "--no-extensions" not in _argv("claude", tmp_path)


@pytest.mark.parametrize("message", ["@x", "-x"])
def test_message_refused(message):
    with pytest.raises(LaunchError, match="would read"):
        check_vendor_gate("pi", {}, ENV, message)


@pytest.mark.parametrize("message", ["hello", ""])
def test_message_passes(message):
    check_vendor_gate("pi", {}, ENV, message)


def test_required_env_missing():
    with pytest.raises(LaunchError, match="PI_CODING_AGENT_DIR") as err:
        check_vendor_gate("pi", {}, {}, "hello")
    assert "environment: variables:" in str(err.value)


def test_prompt_path_missing(tmp_path):
    missing = tmp_path / "gone.md"
    with pytest.raises(LaunchError, match="system-prompt") as err:
        check_vendor_gate("pi", {"system-prompt": str(missing)}, ENV, "")
    assert str(missing) in str(err.value)


def test_prompt_path_relative():
    with pytest.raises(LaunchError, match="absolute"):
        check_vendor_gate("pi", {"system-prompt": "rel/p.md"}, ENV, "")


def test_prompt_path_exists(tmp_path):
    f = tmp_path / "p.md"
    f.write_text("x")
    check_vendor_gate("pi", {"system-prompt": str(f)}, ENV, "")


def test_claude_is_not_gated():
    check_vendor_gate("claude", {}, {}, "@x")


def test_parse_start_pi():
    assert agentfile.parse_start({"vendor": "pi"}).vendor == "pi"


# ---------- the gate is wired into a real start, before anything is minted ----

PI_FRONT = "start:\n  vendor: pi\n"
PI_FRONT_DIR = PI_FRONT + "environment:\n  variables:\n    PI_CODING_AGENT_DIR: /x\n"


def _dry_start(monkeypatch, tmp_path, front_matter, *tail, head=()):
    """A dry run of a one-agent folder, every exec and placement fatal;
    HEAD's flags go before the agent's name, TAIL after it."""
    import os

    from start_support import make_agents_root

    from sessiontools import start
    monkeypatch.setenv("AGENTS_DIR", make_agents_root(tmp_path, front_matter=front_matter))
    monkeypatch.chdir(tmp_path)
    for name in ("execve", "execvpe"):
        monkeypatch.setattr(os, name, lambda *a: pytest.fail("a refused launch exec'd"))
    monkeypatch.setattr(start, "place_pane",
                        lambda *a, **k: pytest.fail("a refused launch was placed"))
    return start.main(["--dry-run", *head, "scout", *tail])


def test_a_pi_start_without_its_agent_dir_is_refused(monkeypatch, tmp_path, capsys):
    from sessiontools.start.errors import EXIT_USAGE
    assert _dry_start(monkeypatch, tmp_path, PI_FRONT) == EXIT_USAGE
    assert "PI_CODING_AGENT_DIR" in capsys.readouterr().err


def test_a_pi_start_whose_first_message_starts_with_at_is_refused(
        monkeypatch, tmp_path, capsys):
    from sessiontools.start.errors import EXIT_USAGE
    assert _dry_start(monkeypatch, tmp_path, PI_FRONT_DIR, "@x") == EXIT_USAGE
    assert "would read the text as a file" in capsys.readouterr().err


def test_a_pi_start_whose_first_message_file_starts_with_a_dash_is_refused(
        monkeypatch, tmp_path, capsys):
    """The real CLI's only road to the dash guard: a bare "-x" after the agent
    is read as a vendor flag before any gate (split_rest), so the guard is
    reached through --first-message-file, a 0600 file."""
    import os

    from sessiontools.start.errors import EXIT_USAGE
    f = tmp_path / "first.txt"
    f.write_text("-x then text\n")
    os.chmod(f, 0o600)
    code = _dry_start(monkeypatch, tmp_path, PI_FRONT_DIR,
                      head=("--first-message-file", str(f)))
    assert code == EXIT_USAGE
    assert "would read the text as a flag" in capsys.readouterr().err


def test_the_same_file_without_a_dash_starts(monkeypatch, tmp_path):
    import os
    f = tmp_path / "first.txt"
    f.write_text("x then text\n")
    os.chmod(f, 0o600)
    assert _dry_start(monkeypatch, tmp_path, PI_FRONT_DIR,
                      head=("--first-message-file", str(f))) == 0


# ---------- the extensions sessiontools carries, and the seat's env -----------

def test_pi_argv_carries_each_extension_after_no_extensions(tmp_path):
    from sessiontools.start import vendor as v
    argv = _argv("pi", tmp_path)
    paths = v.extension_paths("pi")
    assert [p.rsplit("/", 1)[1] for p in paths] == ["seat.ts", "pager.ts"]
    assert argv[2:6] == ["-e", paths[0], "-e", paths[1]]


def test_each_carried_extension_is_a_pi_extension_file():
    from pathlib import Path

    from sessiontools.start import vendor as v
    for path in v.extension_paths("pi"):
        text = Path(path).read_text()
        assert "export default function (pi: ExtensionAPI)" in text, path


def test_claude_argv_carries_no_extension(tmp_path):
    assert "-e" not in _argv("claude", tmp_path)


def test_a_pi_seat_gets_what_claude_code_sets_itself():
    import sys

    from sessiontools.start import vendor as v
    env = v.seat_env("pi", "scout", "sid-1")
    assert env["CLAUDE_CODE_AGENT"] == "scout"
    assert env["CLAUDE_CODE_SESSION_ID"] == "sid-1"
    assert env["SESSIONTOOLS_PYTHON"] == sys.executable
    from sessiontools.claude_code import pi_sidecar_dir
    assert env["SESSION_PI_SIDECAR_DIR"] == str(pi_sidecar_dir())
    from sessiontools.settings import session_dir
    assert env["SESSION_PI_PAGER_LOG"] == str(session_dir("sid-1") / "pi" / "pager.log")


def test_a_pi_seat_with_no_session_id_gets_no_pager_log():
    from sessiontools.start import vendor as v
    assert "SESSION_PI_PAGER_LOG" not in v.seat_env("pi", "scout", None)


def test_a_claude_seat_env_is_its_row_env_alone():
    from sessiontools.start import vendor as v
    assert v.seat_env("claude", "scout", "sid-1") == v.VENDORS["claude"]["env"]


def test_a_pi_dry_run_script_exports_the_seat_env(monkeypatch, tmp_path, capsys):
    assert _dry_start(monkeypatch, tmp_path, PI_FRONT_DIR) == 0
    out = capsys.readouterr().out
    assert "export CLAUDE_CODE_AGENT=scout" in out
    assert "export SESSIONTOOLS_PYTHON=" in out
