"""A vendor's preflight: start runs the vendor's own setup check before the
claim and the mint, so a refusal costs no session, key, claim or box."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from sessiontools.start import policy
from sessiontools.start.environment import CREDENTIAL_VARS
from sessiontools.start.errors import EXIT_USAGE, LaunchError
from sessiontools.start.vendor import VENDORS


class Recorder:
    """A stand-in for subprocess.run: records each call, answers CODE."""

    def __init__(self, code=0, stderr=""):
        self.code, self.stderr, self.calls = code, stderr, []

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        return subprocess.CompletedProcess(cmd, self.code, stdout="", stderr=self.stderr)


@pytest.fixture(autouse=True)
def _own_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("TMPDIR", str(tmp_path))


def test_only_the_codex_row_has_a_preflight():
    assert [name for name, row in VENDORS.items() if "preflight" in row] == ["codex"]
    assert VENDORS["codex"]["preflight"] == ["--check"]
    assert list(VENDORS["codex"])[-1] == "preflight"


@pytest.mark.parametrize("vendor", ["claude", "pi"])
def test_a_row_with_no_preflight_runs_nothing(vendor):
    run = Recorder(code=2, stderr="no")
    policy.run_preflight(vendor, ["--x"], {}, environ={}, run=run)
    assert run.calls == []


def test_the_command_is_the_row_then_the_vendor_args():
    run = Recorder()
    policy.run_preflight("codex", ["--model", "m", "--search"], {"CODEX_HOME": "/c"},
                         environ={"PATH": "/bin"}, run=run)
    [(cmd, kw)] = run.calls
    assert cmd == [sys.executable, "-m", "sessiontools.codex.driver", "--check",
                   "--model", "m", "--search"]
    assert kw["stdin"] is subprocess.DEVNULL
    assert kw["capture_output"] is True and kw["text"] is True
    assert kw["timeout"] == 30


def test_declared_vars_lie_over_the_launchers_environment():
    run = Recorder()
    policy.run_preflight("codex", [], {"CODEX_HOME": "/declared"},
                         environ={"CODEX_HOME": "/launcher", "PATH": "/bin"}, run=run)
    env = run.calls[0][1]["env"]
    assert env["CODEX_HOME"] == "/declared"
    assert env["PATH"] == "/bin"


def test_an_undeclared_codex_home_does_not_appear_from_nowhere():
    run = Recorder()
    policy.run_preflight("codex", [], {}, environ={"PATH": "/bin"}, run=run)
    assert "CODEX_HOME" not in run.calls[0][1]["env"]


def test_the_preflight_gets_no_credential_of_the_launchers():
    run = Recorder()
    held = {name: "secret" for name in CREDENTIAL_VARS}
    policy.run_preflight("codex", [], {"CODEX_HOME": "/c"},
                         environ={**held, "PATH": "/bin"}, run=run)
    env = run.calls[0][1]["env"]
    assert len(CREDENTIAL_VARS) == 3 and not set(CREDENTIAL_VARS) & set(env)
    assert env["PATH"] == "/bin"


def test_the_preflight_does_not_see_the_launchers_venv():
    run = Recorder()
    path = os.pathsep.join(["/v/bin", "/usr/bin", "/bin"])
    policy.run_preflight("codex", [], {"CODEX_HOME": "/c"},
                         environ={"VIRTUAL_ENV": "/v", "PATH": path}, run=run)
    env = run.calls[0][1]["env"]
    assert "VIRTUAL_ENV" not in env
    assert env["PATH"] == os.pathsep.join(["/usr/bin", "/bin"])


def test_the_preflight_gets_no_session_identity_but_a_declared_name_wins():
    run = Recorder()
    policy.run_preflight("codex", [], {"CODEX_HOME": "/c", "CLAUDE_CODE_AGENT": "declared"},
                         environ={"CLAUDE_PID": "1", "GIT_CONFIG_KEY_0": "k",
                                  "CLAUDE_CODE_AGENT": "caller", "PATH": "/bin"}, run=run)
    env = run.calls[0][1]["env"]
    assert not {"CLAUDE_PID", "GIT_CONFIG_KEY_0"} & set(env)
    assert env["CLAUDE_CODE_AGENT"] == "declared"


def test_a_refusal_carries_the_commands_stderr():
    run = Recorder(code=2, stderr="codex-driver: is codex on PATH?\n")
    with pytest.raises(LaunchError) as err:
        policy.run_preflight("codex", [], {"CODEX_HOME": "/c"}, environ={}, run=run)
    assert str(err.value) == "codex-driver: is codex on PATH?"
    assert err.value.code == EXIT_USAGE


def test_a_silent_refusal_says_the_exit():
    run = Recorder(code=3, stderr="  \n")
    with pytest.raises(LaunchError) as err:
        policy.run_preflight("codex", [], {"CODEX_HOME": "/c"}, environ={}, run=run)
    assert str(err.value) == "codex preflight failed (exit 3)"
    assert err.value.code == EXIT_USAGE


@pytest.mark.parametrize("exc", [subprocess.TimeoutExpired(["x"], 30), OSError("gone")])
def test_a_preflight_that_cannot_run_is_refused(exc):
    def run(cmd, **kw):
        raise exc
    with pytest.raises(LaunchError) as err:
        policy.run_preflight("codex", [], {"CODEX_HOME": "/c"}, environ={}, run=run)
    assert "codex preflight" in str(err.value)
    assert err.value.code == EXIT_USAGE


# ---------- wired into a real start, before the claim and the mint -----------

CODEX_FRONT = ("start:\n  vendor: codex\n"
               "codex:\n  model: m\n"
               "environment:\n  variables:\n    CODEX_HOME: /declared/codex\n")


def _start(monkeypatch, tmp_path, *head, preflight, mint_fatal=True):
    """`session start` in process for a one-agent codex folder; the claim,
    the mint (unless MINT_FATAL is false: a dry run projects one), every
    exec and placement fatal; PREFLIGHT stands in for the
    module's run_preflight."""
    from start_support import make_agents_root, pretend_a_terminal

    from sessiontools import start
    monkeypatch.setenv("AGENTS_DIR", make_agents_root(tmp_path, front_matter=CODEX_FRONT))
    monkeypatch.setenv("SESSIONS_DIR", str(tmp_path / "sessions"))
    monkeypatch.chdir(tmp_path)
    pretend_a_terminal(monkeypatch)
    for name in ("execve", "execvpe", "execv", "execvp"):
        monkeypatch.setattr(os, name, lambda *a: pytest.fail("a refused launch exec'd"))
    monkeypatch.setattr(start, "place_pane",
                        lambda *a, **k: pytest.fail("a refused launch was placed"))
    if mint_fatal:
        monkeypatch.setattr(start, "mint", lambda *a, **k: pytest.fail("mint was reached"))
    monkeypatch.setattr(policy, "run_preflight", preflight)
    return start.main([*head, "scout", "--search"])


def test_a_refused_preflight_mints_nothing_and_takes_no_claim(monkeypatch, tmp_path, capsys):
    from sessiontools.start import holders
    seen = []
    real = policy.run_preflight

    def refusing(vendor, vendor_args, declared_vars, environ=None):
        seen.append((vendor, vendor_args, dict(declared_vars)))
        return real(vendor, vendor_args, declared_vars, environ=environ,
                    run=Recorder(code=2, stderr="codex-driver: CODEX_HOME is not set\n"))

    assert _start(monkeypatch, tmp_path, preflight=refusing) == EXIT_USAGE
    assert "codex-driver: CODEX_HOME is not set" in capsys.readouterr().err
    assert seen == [("codex", ["--model", "m", "--search"],
                     {"CODEX_HOME": "/declared/codex"})]
    sessions = tmp_path / "sessions"
    assert not sessions.exists() or list(sessions.iterdir()) == []
    _lock, claim = holders.claim_paths("scout")
    assert not claim.exists()


def test_a_start_hands_the_preflight_the_launchs_child_environment(monkeypatch, tmp_path):
    venv_bin = str(tmp_path / "venv" / "bin")
    monkeypatch.setenv("VIRTUAL_ENV", str(tmp_path / "venv"))
    monkeypatch.setenv("PATH", os.pathsep.join([venv_bin, os.environ["PATH"]]))
    monkeypatch.setenv("CLAUDE_PID", "1")
    for name in CREDENTIAL_VARS:
        monkeypatch.setenv(name, "secret")
    run = Recorder(code=2, stderr="no\n")
    real = policy.run_preflight

    def recording(vendor, vendor_args, declared_vars, environ=None):
        return real(vendor, vendor_args, declared_vars, environ=environ, run=run)

    assert _start(monkeypatch, tmp_path, preflight=recording) == EXIT_USAGE
    env = run.calls[0][1]["env"]
    assert not {"VIRTUAL_ENV", "CLAUDE_PID", *CREDENTIAL_VARS} & set(env)
    assert env["PATH"] and venv_bin not in env["PATH"].split(os.pathsep)
    assert env["CODEX_HOME"] == "/declared/codex"


def test_a_dry_run_runs_no_preflight(monkeypatch, tmp_path):
    def never(*a, **k):
        pytest.fail("a dry run ran the preflight")
    assert _start(monkeypatch, tmp_path, "--dry-run", preflight=never,
                  mint_fatal=False) == 0
