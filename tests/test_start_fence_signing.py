"""A seat launched inside a fence cannot reach its signer: its identity's
git env pairs carry `commit.gpgsign`/`tag.gpgsign` = false, the key block
stays, and the dry run says so (`identity.git_signing_off`, `plan.fenced`)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sessiontools.maintainer import fence
from sessiontools.start import plan
from sessiontools.start.args import parse_args
from sessiontools.start.identity import SessionIdentity, git_signing_off
from sessiontools.start.run import render_dry_run_report

SOCK = "/fake/agent.sock"
LINE = "git signing: off in the fence"


def block(**extra: str) -> dict[str, str]:
    """A keyed identity's env: the handles and six git pairs."""
    env = {
        "CLAUDE_SESSION_ID": "deadbeef00000000",
        "CLAUDE_SESSION_AGENT_SOCK": SOCK,
        "GIT_CONFIG_COUNT": "6",
        "GIT_CONFIG_KEY_0": "gpg.format", "GIT_CONFIG_VALUE_0": "ssh",
        "GIT_CONFIG_KEY_1": "user.signingkey", "GIT_CONFIG_VALUE_1": "key::ssh-ed25519 AAAA",
        "GIT_CONFIG_KEY_2": "commit.gpgsign", "GIT_CONFIG_VALUE_2": "true",
        "GIT_CONFIG_KEY_3": "tag.gpgsign", "GIT_CONFIG_VALUE_3": "true",
        "GIT_CONFIG_KEY_4": "gpg.ssh.program", "GIT_CONFIG_VALUE_4": "/x/ssh-keygen",
        "GIT_CONFIG_KEY_5": "gpg.ssh.allowedSignersFile", "GIT_CONFIG_VALUE_5": "/x/signers",
    }
    env.update(extra)
    return env


# ---------- git_signing_off ---------------------------------------------------

def test_both_signing_keys_go_false_and_nothing_else_moves():
    env = block()
    out = git_signing_off(env)
    assert out["GIT_CONFIG_VALUE_2"] == "false"
    assert out["GIT_CONFIG_VALUE_3"] == "false"
    moved = ("GIT_CONFIG_VALUE_2", "GIT_CONFIG_VALUE_3")
    assert {k: v for k, v in out.items() if k not in moved} \
        == {k: v for k, v in env.items() if k not in moved}
    assert set(out) == set(env)
    assert env["GIT_CONFIG_VALUE_2"] == "true"      # a copy: the input is untouched


def test_key_case_does_not_matter():
    env = block(GIT_CONFIG_KEY_2="Commit.GpgSign", GIT_CONFIG_KEY_3="TAG.GPGSIGN")
    out = git_signing_off(env)
    assert (out["GIT_CONFIG_VALUE_2"], out["GIT_CONFIG_VALUE_3"]) == ("false", "false")
    assert out["GIT_CONFIG_KEY_2"] == "Commit.GpgSign"
    assert out["GIT_CONFIG_COUNT"] == "6"


def test_no_pairs_is_an_equal_copy():
    env = {"CLAUDE_SESSION_ID": "x", "CLAUDE_SESSION_AGENT_SOCK": SOCK}
    out = git_signing_off(env)
    assert out == env
    assert out is not env


# ---------- through mint, for a launch in a fence -------------------------------

@pytest.fixture
def walled(tmp_path, monkeypatch):
    """Own HOME and TMPDIR, and mint_identity answering a hand-built
    keyed identity: no key-init runs."""
    home = tmp_path / "home"
    home.mkdir()
    temp = tmp_path / "tmp"
    temp.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("TMPDIR", str(temp))
    identity = SessionIdentity(session_id="deadbeef00000000",
                               session_dir=str(tmp_path / "sessions" / "deadbeef00000000"),
                               keyed=True, env=block(), minted=False)
    monkeypatch.setattr(plan, "mint_identity", lambda *_a, **_k: identity)
    return tmp_path


def launch_with(tmp_path: Path, settings_data: dict, dry_run: bool = False):
    """(launch, plan) for a disposable agent with `--settings FILE` typed."""
    agents = tmp_path / "agents"
    agents.mkdir(exist_ok=True)
    (agents / "scout.md").write_text("You are.\n")
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    settings_file = tmp_path / "settings.json"
    settings_file.write_text(json.dumps(settings_data))
    environ = {"HOME": str(tmp_path / "home"), "AGENTS_DIR": str(agents),
               "SESSIONS_DIR": str(tmp_path / "sessions"), "PATH": "/usr/bin:/bin",
               "SESSION_KEY_INIT": str(tmp_path / "no-key-init")}
    flags = ["--dry-run"] if dry_run else []
    args = parse_args([*flags, "scout", "--settings", str(settings_file)])
    launch = plan.resolve(args, environ=environ, work_dir=str(work))
    return launch, plan.assemble(launch, plan.mint(launch))


def a_fence(tmp_path: Path) -> dict:
    template_file = fence.template_path(fence.DEFAULT_AGENT,
                                        {"HOME": str(tmp_path / "home"),
                                         "AGENTS_DIR": str(tmp_path / "agents")})
    template = json.loads(template_file.read_text())
    return fence.render_checked(template, (tmp_path / "work").resolve())


def signing_values(env) -> tuple[str, str]:
    return env["GIT_CONFIG_VALUE_2"], env["GIT_CONFIG_VALUE_3"]


def test_a_fenced_launch_signs_nothing_and_keeps_the_socket(walled):
    (walled / "work").mkdir()
    walled_fence = a_fence(walled)
    # the work dir as plan resolves it: the fence is rendered for it
    launch, launched = launch_with(walled, walled_fence)
    assert plan.fenced(launch)
    assert signing_values(launched.identity.env) == ("false", "false")
    script = launched.script
    assert "export GIT_CONFIG_VALUE_2=false" in script
    assert "export GIT_CONFIG_VALUE_3=false" in script
    assert f"export CLAUDE_SESSION_AGENT_SOCK={SOCK}" in script
    child = plan.generator_environ(launch, launched.identity)
    assert signing_values(child) == ("false", "false")
    assert child["CLAUDE_SESSION_AGENT_SOCK"] == SOCK
    assert child["GIT_CONFIG_COUNT"] == "6"


def test_a_settings_file_that_is_no_fence_keeps_signing(walled):
    launch, launched = launch_with(walled, {"env": {"A": "b"}})
    assert not plan.fenced(launch)
    assert signing_values(launched.identity.env) == ("true", "true")
    assert "export GIT_CONFIG_VALUE_2=true" in launched.script
    assert signing_values(plan.generator_environ(launch, launched.identity)) \
        == ("true", "true")


def test_fenced_is_false_for_no_file_or_a_broken_one(walled):
    launch, _ = launch_with(walled, {"env": {}})
    (walled / "settings.json").write_text("[1, 2")
    assert plan.fenced(launch) is False
    (walled / "settings.json").unlink()
    assert plan.fenced(launch) is False


def test_the_dry_run_says_so_only_in_a_fence(walled):
    (walled / "work").mkdir()
    _, fenced_plan = launch_with(walled, a_fence(walled), dry_run=True)
    assert LINE in render_dry_run_report(fenced_plan).splitlines()
    _, plain_plan = launch_with(walled, {"env": {"A": "b"}}, dry_run=True)
    assert LINE not in render_dry_run_report(plain_plan)


def test_a_keyed_resume_in_a_fence_mints_signing_off(walled, monkeypatch):
    (walled / "work").mkdir()
    (walled / "agents").mkdir()
    (walled / "agents" / "scout.md").write_text("You are.\n")
    settings_file = walled / "settings.json"
    settings_file.write_text(json.dumps(a_fence(walled)))
    identity = SessionIdentity(session_id="deadbeef00000000",
                               session_dir=str(walled / "sessions" / "deadbeef00000000"),
                               keyed=True, env=block(), minted=False)
    # the resume path mints through mint_for_resume: answer it by hand
    monkeypatch.setattr(plan, "mint_for_resume", lambda *_a, **_k: identity)
    environ = {"HOME": str(walled / "home"), "AGENTS_DIR": str(walled / "agents"),
               "SESSIONS_DIR": str(walled / "sessions"), "PATH": "/usr/bin:/bin",
               "SESSION_KEY_INIT": str(walled / "no-key-init")}
    args = parse_args(["--keyed", "scout", "--resume", "0f0f0f0f-0000-4000-8000-000000000000",
                       "--settings", str(settings_file)])
    launch = plan.resolve(args, environ=environ, work_dir=str(walled / "work"))
    assert launch.resume is not None and launch.keyed
    assert plan.fenced(launch)
    launched = plan.assemble(launch, plan.mint(launch))
    assert launched.resume
    assert signing_values(launched.identity.env) == ("false", "false")
    assert "export GIT_CONFIG_VALUE_2=false" in launched.script
    assert "export GIT_CONFIG_VALUE_3=false" in launched.script
    assert f"export CLAUDE_SESSION_AGENT_SOCK={SOCK}" in launched.script
    child = plan.generator_environ(launch, launched.identity)
    assert signing_values(child) == ("false", "false")
    assert child["CLAUDE_SESSION_AGENT_SOCK"] == SOCK
