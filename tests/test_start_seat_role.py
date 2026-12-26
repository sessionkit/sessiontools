"""A seat for a role: `--seat S` on a hand launch keys the claim and tells
the session who it is; `--subscribe BOX` adds boxes at its birth.

Hermetic, as the front door's tests are: the vendor is a stub `claude` on
PATH, the holder is a claim naming THIS pytest process, and the state dir,
the sidecars and the sessions root are the test's own.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from start_support import launch_e2e, make_agents_root, plan_for

import sessiontools.start as st
from sessiontools import procs
from sessiontools.start import EXIT_HELD, EXIT_USAGE, holders, seat_role
from sessiontools.start.placement import TmuxPlacement
from sessiontools.start.plan import SUBSCRIBE_ON_RESUME

SEAT = "foobar+maintainer"
OTHER = "widgets+maintainer"
HOST = {"SESSIONMAIL_HOST": "testhost"}
ADDRESS = f"{SEAT}@testhost"

#: A vendor that records what a seat is told, and who git says it is.
VENDOR_TELLS = """#!/usr/bin/env bash
printf '%%s' "$$" > "%(dir)s/pid"
printf '%%s\\n' "seat=${SESSION_SEAT-UNSET}" "email=${EMAIL-UNSET}" \\
    "gitconfig=${GIT_CONFIG_GLOBAL-UNSET}" "subscribe=${SESSIONMAIL_SUBSCRIBE-UNSET}" \\
    > "%(dir)s/told"
{ git config user.name; git config user.email; git config alias.zzq; } \\
    > "%(dir)s/git" 2>&1
exit 0
"""

#: What this test run's own shell may hand down: dropped where a test
#: reads a name as UNSET.
INHERITED = ("SESSION_SEAT", "EMAIL", "GIT_CONFIG_GLOBAL", "SESSIONMAIL_SUBSCRIBE")


def state_env(tmp_path: Path, **extra: str) -> dict:
    return {"SESSION_STATE_DIR": str(tmp_path / "state"),
            "SESSION_SIDECAR_DIR": str(tmp_path / "sidecars"), **HOST, **extra}


def proc_start(pid: int) -> str:
    return time.strftime(procs.CTIME, time.gmtime(procs.table()[pid].started))


def hold(name: str, env: dict) -> None:
    """A LIVE claim on NAME: this pytest process, with its real start."""
    pid = os.getpid()
    holders.write_claim(name, {"sessionId": None, "pid": pid, "procStart": proc_start(pid),
                               "pane": "%7", "via": "front door"}, env)


def told(record: Path) -> dict:
    return dict(line.split("=", 1) for line in (record / "told").read_text().splitlines())


def claims(tmp_path: Path) -> list[str]:
    return sorted(p.name for p in (tmp_path / "state" / "holders").glob("*.json"))


# ---------- the claim's key ---------------------------------------------------------

@pytest.mark.needs_host
def test_a_hand_launch_with_a_seat_is_claimed_under_the_seat(tmp_path):
    env = state_env(tmp_path)
    result, record, _ = launch_e2e(tmp_path, "--seat", SEAT, "scout", extra_env=env,
                                   stub_body=VENDOR_TELLS)
    assert result.returncode == 0, result.stderr
    assert claims(tmp_path) == [f"{SEAT}.json"]            # never scout.json
    claim = holders.read_claim(SEAT, env)
    assert claim["pid"] == int((record / "pid").read_text())
    assert claim["seat"] == SEAT and claim["agent"] == "scout"
    assert claim["sessionId"]


@pytest.mark.needs_host
def test_a_second_start_for_the_seat_is_refused(tmp_path):
    env = state_env(tmp_path)
    hold(SEAT, env)
    result, record, _ = launch_e2e(tmp_path, "--seat", SEAT, "scout", extra_env=env)
    assert result.returncode == EXIT_HELD == 3
    assert f"session start: {SEAT} is already held by a session" in result.stderr
    assert "refusing a second holder" in result.stderr
    assert not (record / "argv").exists()


@pytest.mark.parametrize("held", ["scout", OTHER])
@pytest.mark.needs_host
def test_another_name_holds_nothing_of_this_seat(tmp_path, held):
    """Two seats of one agent type: a live claim on the AGENT, or on
    another seat, does not refuse this seat."""
    env = state_env(tmp_path)
    hold(held, env)
    result, record, _ = launch_e2e(tmp_path, "--seat", SEAT, "scout", extra_env=env)
    assert result.returncode == 0, result.stderr
    assert (record / "argv").exists()
    assert claims(tmp_path) == sorted([f"{held}.json", f"{SEAT}.json"])


@pytest.mark.needs_host
def test_a_seat_holds_nothing_of_its_agent(tmp_path):
    """The other way round: a launch with no --seat is the agent's own
    claim, as before, and a held seat does not refuse it."""
    env = state_env(tmp_path)
    hold(SEAT, env)
    result, _record, _ = launch_e2e(tmp_path, "scout", extra_env=env)
    assert result.returncode == 0, result.stderr
    claim = holders.read_claim("scout", env)
    assert claim["agent"] == "scout" and "seat" not in claim


@pytest.mark.needs_host
def test_a_spawners_launch_is_as_before(tmp_path):
    """With claude's `-n`: no claim, and the seat is told nothing here (a
    spawner names and equips its own)."""
    env = state_env(tmp_path)
    hold(SEAT, env)                                       # would refuse a hand launch
    result, record, _ = launch_e2e(tmp_path, "--seat", SEAT, "scout", "-n", "x",
                                   extra_env=env, stub_body=VENDOR_TELLS, drop_env=INHERITED)
    assert result.returncode == 0, result.stderr
    assert claims(tmp_path) == [f"{SEAT}.json"]            # only the one `hold` wrote
    assert told(record) == {"seat": "UNSET", "email": "UNSET", "gitconfig": "UNSET",
                            "subscribe": "UNSET"}


@pytest.mark.needs_host
def test_a_plain_session_with_a_seat_is_claimed_too(tmp_path):
    env = state_env(tmp_path)
    result, _record, _ = launch_e2e(tmp_path, "--seat", SEAT, "-", extra_env=env)
    assert result.returncode == 0, result.stderr
    claim = holders.read_claim(SEAT, env)
    assert claim["seat"] == SEAT and claim["agent"] is None


def dry(tmp_path: Path, monkeypatch, capsys, *argv: str, **extra: str) -> str:
    env = state_env(tmp_path, AGENTS_DIR=make_agents_root(tmp_path),
                    SESSIONS_DIR=str(tmp_path / "minted"), **extra)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(tmp_path)
    assert st.main(["--dry-run", *argv]) == 0
    return capsys.readouterr().out


def test_a_dry_run_names_the_claim(tmp_path, monkeypatch, capsys):
    out = dry(tmp_path, monkeypatch, capsys, "--seat", SEAT, "scout")
    path = tmp_path / "state" / "holders" / f"{SEAT}.json"
    [line] = [x for x in out.splitlines() if x.startswith("claim:")]
    assert line.startswith(f"claim:    {SEAT}  ({path}: ")
    assert not path.exists()                               # a dry run claims nothing


@pytest.mark.parametrize("argv", [["--seat", SEAT, "scout", "-n", "x"], ["scout"]])
def test_no_claim_line_without_a_seat_or_with_a_spawners_name(tmp_path, monkeypatch,
                                                              capsys, argv):
    out = dry(tmp_path, monkeypatch, capsys, *argv)
    assert not [x for x in out.splitlines() if x.startswith("claim:")]


@pytest.mark.needs_host
def test_a_dry_run_of_a_held_seat_says_it_would_refuse(tmp_path, monkeypatch, capsys):
    hold(SEAT, state_env(tmp_path))
    out = dry(tmp_path, monkeypatch, capsys, "--seat", SEAT, "scout")
    assert f"holder:   a live launch would REFUSE (exit 3): {SEAT} is already held" in out


def place(tmp_path: Path, monkeypatch, *argv: str) -> tuple[int, list]:
    env = state_env(tmp_path, AGENTS_DIR=make_agents_root(tmp_path), TMUX="/x,1,2")
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    placed: list = []
    monkeypatch.setattr(st, "place_pane", lambda *a, **k: placed.append((a, k)) or
                        TmuxPlacement("", "scout", "@7", False, "%12", 4242))
    return st.main(["--in-tmux", *argv]), placed


@pytest.mark.needs_host
def test_a_placement_reads_the_seats_claim(tmp_path, monkeypatch, capsys):
    hold(SEAT, state_env(tmp_path))
    code, placed = place(tmp_path, monkeypatch, "--seat", SEAT, "scout")
    assert code == EXIT_HELD and not placed
    assert f"{SEAT} is already held" in capsys.readouterr().err


@pytest.mark.needs_host
def test_a_placement_is_not_refused_by_its_agents_holder(tmp_path, monkeypatch):
    hold("scout", state_env(tmp_path))
    code, placed = place(tmp_path, monkeypatch, "--seat", SEAT, "scout")
    assert code == 0 and placed
    assert claims(tmp_path) == ["scout.json"]              # the outer launcher claims nothing


# ---------- what the seat is told ------------------------------------------------------

def script_of(tmp_path, front_matter="claude:\n  effort: high\n", flags=(), tail=()):
    return plan_for(tmp_path, front_matter, flags=["--dry-run", *flags], argv_tail=tail,
                    extra_env=HOST).script


def test_a_plus_seat_is_told_who_it_is_after_the_agents_own_environment(tmp_path):
    script = script_of(tmp_path, "environment:\n  variables:\n    EMAIL: file@x\n",
                       flags=["--seat", SEAT])
    lines = script.splitlines()
    files_own = lines.index("export EMAIL=file@x")
    seat = lines.index(f"export SESSION_SEAT={SEAT}")
    birth = next(i for i, x in enumerate(lines) if x.startswith("# settings at birth"))
    assert lines[seat + 1] == f"export EMAIL={ADDRESS}"
    assert files_own < seat < birth                        # the flag beats the file


def test_a_seat_with_no_plus_has_a_name_and_no_address(tmp_path):
    script = script_of(tmp_path, flags=["--seat", "s1"])
    assert "export SESSION_SEAT=s1" in script
    assert "export EMAIL=" not in script and "GIT_CONFIG_GLOBAL" not in script


@pytest.mark.parametrize("seat", ["a+", "+b", "a b+c", "a+b@host", "a+b c"])
def test_only_a_clean_plus_seat_has_an_address(seat):
    assert not seat_role.holds_plus(seat)
    assert seat_role.address_of(seat, HOST) is None


def test_a_host_with_no_name_gives_no_address():
    assert seat_role.address_of(SEAT, {}, resolve_hostname=lambda: "") is None
    assert seat_role.address_of(SEAT, {}, resolve_hostname=lambda: "Box.example") == f"{SEAT}@box"


def test_the_generators_see_the_seat(tmp_path):
    plan = plan_for(tmp_path, "start:\n  context:\n    system-prompt:\n"
                              "      - echo \"[$SESSION_SEAT|$EMAIL]\"\n",
                    flags=["--dry-run", "--seat", SEAT], extra_env=HOST)
    assert f"[{SEAT}|{ADDRESS}]" in plan.injected.system_prompt


def test_the_generators_see_no_seat_on_a_spawners_launch(tmp_path):
    plan = plan_for(tmp_path, "start:\n  context:\n    system-prompt:\n"
                              "      - echo \"[${SESSION_SEAT-UNSET}|${EMAIL-UNSET}]\"\n",
                    flags=["--dry-run", "--seat", SEAT], argv_tail=["-n", "x"],
                    extra_env=HOST)
    assert "[UNSET|UNSET]" in plan.injected.system_prompt


# ---------- git identity -------------------------------------------------------------------

def test_a_plus_seat_gets_a_git_config_before_the_agents_environment(tmp_path):
    plan = plan_for(tmp_path, "environment:\n  variables:\n    FOO: bar\n",
                    flags=["--seat", SEAT], extra_env=HOST)
    path = os.path.join(plan.identity.session_dir, "gitconfig")
    lines = plan.script.splitlines()
    assert lines.index(f"export GIT_CONFIG_GLOBAL={path}") < lines.index("export FOO=bar")
    [planned] = [f for f in plan.files if getattr(f, "path", None) == path]
    assert planned.text.splitlines()[1:] == [
        "[include]", "\tpath = ~/.config/git/config", "\tpath = ~/.gitconfig",
        "[user]", f"\tname = {SEAT}", f"\temail = {ADDRESS}"]


def test_a_dry_run_names_the_git_config_and_plans_no_file(tmp_path):
    plan = plan_for(tmp_path, "claude:\n  effort: high\n",
                    flags=["--dry-run", "--seat", SEAT], extra_env=HOST)
    assert "export GIT_CONFIG_GLOBAL=" in plan.script
    assert not [f for f in plan.files if str(getattr(f, "path", "")).endswith("gitconfig")]


def test_an_agent_that_names_its_own_git_config_keeps_it(tmp_path):
    plan = plan_for(tmp_path, "environment:\n  variables:\n    GIT_CONFIG_GLOBAL: /own/config\n",
                    flags=["--seat", SEAT], extra_env=HOST)
    assert plan.script.count("GIT_CONFIG_GLOBAL") == 1
    assert "export GIT_CONFIG_GLOBAL=/own/config" in plan.script
    assert not [f for f in plan.files if str(getattr(f, "path", "")).endswith("gitconfig")]
    assert f"export EMAIL={ADDRESS}" in plan.script        # the address is still the seat's


def test_the_xdg_config_is_included_where_the_user_set_one():
    role = seat_role.Role(seat=SEAT, address=ADDRESS, gitconfig="/s/gitconfig")
    text = seat_role.gitconfig_text(role, {"XDG_CONFIG_HOME": "/xdg"})
    assert "\tpath = /xdg/git/config\n\tpath = ~/.gitconfig\n" in text


@pytest.mark.needs_host
def test_git_in_the_session_is_the_seat_and_keeps_the_users_config(tmp_path):
    """End to end: the file is written, git reads it, and the user's own
    global config still answers (an alias here)."""
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text("[user]\n\tname = The Human\n\temail = human@x\n"
                                     "[alias]\n\tzzq = status\n")
    env = state_env(tmp_path, HOME=str(home), GIT_CONFIG_NOSYSTEM="1")
    result, record, _ = launch_e2e(tmp_path, "--seat", SEAT, "--subscribe", "foobar",
                                   "--subscribe", SEAT, "scout", extra_env=env,
                                   stub_body=VENDOR_TELLS, drop_env=("XDG_CONFIG_HOME",))
    assert result.returncode == 0, result.stderr
    said = told(record)
    assert said["seat"] == SEAT and said["email"] == ADDRESS
    assert said["subscribe"] == f"foobar,{SEAT}"
    config = Path(said["gitconfig"])
    assert config.name == "gitconfig" and config.stat().st_mode & 0o777 == 0o600
    assert (record / "git").read_text().splitlines() == [SEAT, ADDRESS, "status"]


# ---------- --subscribe --------------------------------------------------------------------

@pytest.mark.needs_host
def test_the_boxes_are_added_to_what_the_agent_file_set(tmp_path):
    """The file's own list (commas or spaces), then the boxes, each name
    once; what the launcher's shell handed down is not in it."""
    result, record, _ = launch_e2e(
        tmp_path, "--subscribe", "foobar", "--subscribe", SEAT, "--subscribe", "foobar",
        "--subscribe", "heard+b1", "scout",
        front_matter="environment:\n  variables:\n"
                     "    SESSIONMAIL_SUBSCRIBE: 'heard+b1, heard+b2'\n",
        extra_env=state_env(tmp_path, SESSIONMAIL_SUBSCRIBE="handed+down"),
        stub_body=VENDOR_TELLS)
    assert result.returncode == 0, result.stderr
    assert told(record)["subscribe"] == f"heard+b1,heard+b2,foobar,{SEAT}"


@pytest.mark.needs_host
def test_without_the_flag_the_list_is_untouched(tmp_path):
    result, record, _ = launch_e2e(
        tmp_path, "--seat", SEAT, "scout",
        extra_env=state_env(tmp_path, SESSIONMAIL_SUBSCRIBE="handed+down"),
        stub_body=VENDOR_TELLS)
    assert result.returncode == 0, result.stderr
    assert told(record)["subscribe"] == "handed+down"


def test_the_boxes_go_in_before_the_birth_step_and_on_a_spawners_launch_too(tmp_path):
    lines = script_of(tmp_path, flags=["--subscribe", "foobar"], tail=["-n", "x"]).splitlines()
    added = lines.index("export SESSIONMAIL_SUBSCRIBE=foobar")
    birth = next(i for i, x in enumerate(lines) if x.startswith("# settings at birth"))
    assert added < birth


def test_no_flag_no_line(tmp_path):
    script = script_of(tmp_path)
    for name in ("SESSION_SEAT", "SESSIONMAIL_SUBSCRIBE", "GIT_CONFIG_GLOBAL", "EMAIL="):
        assert name not in script


@pytest.mark.parametrize("box", ["a,b", "a b", "", "a\tb"])
def test_a_box_that_cannot_join_the_list_is_refused(tmp_path, monkeypatch, capsys, box):
    monkeypatch.setenv("AGENTS_DIR", make_agents_root(tmp_path))
    assert st.main(["--dry-run", "--subscribe", box, "scout"]) == EXIT_USAGE
    assert "a box is one name, with no comma and no space" in capsys.readouterr().err


def test_subscribe_on_a_resume_is_refused(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AGENTS_DIR", make_agents_root(tmp_path))
    assert st.main(["--dry-run", "--subscribe", "foobar", "scout", "--resume", "abc"]) \
        == EXIT_USAGE
    assert SUBSCRIBE_ON_RESUME in capsys.readouterr().err


def test_subscribe_after_the_agent_name_is_the_position_trap(capsys):
    assert st.main(["scout", "--subscribe", "foobar"]) == EXIT_USAGE
    assert "Did you mean:  session start --subscribe scout" in capsys.readouterr().err
