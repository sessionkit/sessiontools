"""`session respawn` carries the record's `inherit_file` to the new pane.

The record holds the inherit file's PATH (the entered line never holds the
hidden `--inherit-file`); respawn checks the file and passes it again. The
seats and tmux are test_respawn's fakes; every value is made up here.
"""

from __future__ import annotations

import json
import shlex

import pytest
from test_respawn import SID, Host, plan_rows, refused

from sessiontools import respawn, settings, tmux
from sessiontools.start import record

VALUE = "sk-ant-" + "oat01-FAKE-respawn-inherit"  # built at run time: the leak scan reads source
NAME = "CLAUDE_CODE_OAUTH_TOKEN"
ARGV = ["claude", "--model", "opus"]


@pytest.fixture(autouse=True)
def walled(tmp_path, monkeypatch):
    for name in ("HOME", "TMPDIR"):
        monkeypatch.setenv(name, str(tmp_path))


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.setattr(tmux, "pane_option", lambda socket, key: {})
    return Host(tmp_path)


# ---------- the record ----------------------------------------------------------

def test_render_command_writes_the_key_and_reads_back_a_path_with_a_space():
    plain = record.render_command(ARGV, "s", "/w", "session start scout", "/d")
    assert plain == ("vendor: claude --model opus\nstart: s\ncwd: /w\n"
                     "launch_command: session start scout\nlaunch_dir: /d\n")
    assert record.render_command(ARGV, "s", "/w", "session start scout", "/d",
                                 inherit_file="") == plain
    text = record.render_command(ARGV, "s", "/w", "session start scout", "/d",
                                 inherit_file="/a b/inherit.json")
    assert text == plain + "inherit_file: '/a b/inherit.json'\n"
    assert shlex.split(record.parse_command(text)["inherit_file"]) == ["/a b/inherit.json"]


def test_render_command_with_no_launch_command_writes_no_inherit_key():
    assert "inherit_file" not in record.render_command(ARGV, "s", "/w", inherit_file="/i")


def planned(inherit_file: str, launch_command: str = "session start scout"):
    return record.LaunchRecord(session_dir="/s", shown_dir="/s", start_command="s",
                               work_dir="/w", files=(), secret_names=(),
                               launch_command=launch_command, launch_dir="/d",
                               inherit_file=inherit_file)


def test_launch_environ_holds_the_name_only_when_set():
    assert record.launch_environ(planned("/i"))[record.INHERIT_FILE_ENV] == "/i"
    assert record.INHERIT_FILE_ENV not in record.launch_environ(planned(""))
    assert record.launch_environ(planned("/i", launch_command="")) == {}


def test_the_script_unsets_the_name_after_the_call_when_it_is_handed_down():
    last = record.render_record_call(planned("/i"), "claude").splitlines()[-1]
    assert last.startswith("unset ") and record.INHERIT_FILE_ENV in last.split()
    assert record.INHERIT_FILE_ENV not in record.render_record_call(planned(""), "claude")


def test_main_writes_the_key_and_the_env_file_never_lists_the_name(tmp_path):
    session = tmp_path / "s"
    session.mkdir()
    environ = {**record.launch_environ(planned("/a b/inherit.json")), "HOME": str(tmp_path),
               "PATH": "/usr/bin:/bin", "GIT_CEILING_DIRECTORIES": str(tmp_path.parent)}
    assert record.main(["--dir", str(session), record.LAUNCH_FROM_ENV_FLAG, "--", "claude"],
                       environ=environ) == 0
    fields = record.parse_command((session / "launch" / "command").read_text())
    assert shlex.split(fields["inherit_file"]) == ["/a b/inherit.json"]
    env_file = (session / "launch" / "env").read_text()
    assert "HOME=" in env_file and record.INHERIT_FILE_ENV not in env_file


# ---------- the plan ------------------------------------------------------------

def seat(host, inherit_file: str) -> None:
    """The own-pane seat, its record naming INHERIT_FILE."""
    host.seat(SID, own=True, line="session start --in-tmux reviewer")
    command = settings.session_dir(SID, host.env) / "launch" / "command"
    command.write_text(command.read_text() + f"inherit_file: {shlex.quote(inherit_file)}\n")


def inherit_json(path, text: str | None = None, mode: int = 0o600):
    path.write_text(json.dumps({NAME: VALUE, "B_NAME": VALUE}) if text is None else text)
    path.chmod(mode)
    return path


def test_the_plan_passes_the_file_and_shows_names_and_no_value(host, capsys, tmp_path):
    path = inherit_json(tmp_path / "in herit.json")
    seat(host, str(path))
    assert host.run() == 0
    out = capsys.readouterr().out
    rows = plan_rows(out)
    assert shlex.split(rows["pane line"]) == [
        "session", "start", "--inherit-file", str(path), "reviewer"]
    assert rows["inherit"] == f"{path} (checked: ours, 0600; names: B_NAME, {NAME})"
    keys = list(rows)
    assert keys[keys.index("message") + 1] == "inherit"
    assert VALUE not in out
    assert respawn.plan(host.world(), None).tmux_argv[-1] == rows["pane line"]


def test_an_empty_object_names_none(host, capsys, tmp_path):
    seat(host, str(inherit_json(tmp_path / "i.json", "{}")))
    assert host.run() == 0
    assert plan_rows(capsys.readouterr().out)["inherit"].endswith("names: none)")


def test_without_the_key_the_pane_line_is_unchanged(host, capsys):
    host.seat(SID, own=True, line="session start --in-tmux reviewer")
    assert host.run() == 0
    rows = plan_rows(capsys.readouterr().out)
    assert rows["pane line"] == "session start reviewer"
    assert "inherit" not in rows
    assert respawn.plan(host.world(), None).inherit == "none"


@pytest.mark.parametrize("value", ["a b", "'open", "''"])
def test_a_value_that_is_not_one_word_is_refused(host, value):
    row = host.seat(SID, own=True)
    command = settings.session_dir(SID, host.env) / "launch" / "command"
    command.write_text(command.read_text() + f"inherit_file: {value}\n")
    with pytest.raises(respawn.Refused, match="not one path"):
        respawn.read_inherit_file_key(row, host.env)


def test_a_record_with_no_inherit_file_key_gives_none(host):
    row = host.seat(SID, own=True)
    assert respawn.read_inherit_file_key(row, host.env) is None


def missing(tmp_path):
    return tmp_path / "gone.json"


def loose(tmp_path):
    return inherit_json(tmp_path / "i.json", mode=0o644)


def symlink(tmp_path):
    link = tmp_path / "link.json"
    link.symlink_to(inherit_json(tmp_path / "real.json"))
    return link


def not_an_object(tmp_path):
    return inherit_json(tmp_path / "i.json", json.dumps([VALUE]))


@pytest.mark.parametrize("make, why", [
    (missing, "no such file"), (loose, "it must be 0600"),
    (symlink, "not a regular file"), (not_an_object, "not a JSON object")])
def test_a_bad_inherit_file_refuses_before_anything(host, capsys, tmp_path, monkeypatch,
                                                    make, why):
    path = make(tmp_path)
    seat(host, str(path))
    asked = []
    monkeypatch.setattr(tmux, "pane_option", lambda socket, key: asked.append(key) or {})
    err = refused(host, capsys, "--go")
    assert f"the recorded inherit file's --inherit-file {path}: " in err and why in err
    assert VALUE not in err
    assert asked == [] and host.runs == [] and host.execs == []
    assert not respawn.log_path(host.env).exists()
