"""`maintainer/fence.py`: where a store's fence lives, the template an agent
uses, the render, and the check that a file is a fence; and the template
that ships.

HOME and the state dir are under tmp_path; every agent file is planted
there, where `settings.agent_config` looks.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import pytest
from git_support import hermetic_env

from sessiontools import settings
from sessiontools.maintainer import fence, install

STORE = "foobar"
SHIPPED = install.FILES / "agent" / fence.TEMPLATE


@pytest.fixture
def env(tmp_path) -> dict[str, str]:
    e = hermetic_env(os.environ)
    e.pop("CLAUDE_CONFIG_DIR", None)
    e["HOME"] = str(tmp_path / "home")
    e["SESSION_STATE_DIR"] = str(tmp_path / "state")
    (tmp_path / "home").mkdir()
    return e


def good() -> dict:
    """A small fence that passes `problems`, with one token left in it."""
    return {
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,
            "allowUnsandboxedCommands": False,
            "filesystem": {"allowRead": [fence.FOLDER_TOKEN],
                           "denyRead": list(fence.DENY_READ)},
        },
        "permissions": {"defaultMode": "dontAsk", "allow": ["Read(./**)"],
                        "deny": list(fence.DENY)},
    }


def shipped() -> dict:
    return json.loads(SHIPPED.read_text(encoding="utf-8"))


# ---------- the shipped template ------------------------------------------------

def test_the_shipped_template_is_a_fence():
    assert fence.problems(shipped()) == []


def test_the_shipped_template_lets_the_folder_be_read():
    assert fence.FOLDER_TOKEN in shipped()["sandbox"]["filesystem"]["allowRead"]


def test_the_shipped_template_has_exactly_the_three_exits():
    assert shipped()["sandbox"]["excludedCommands"] == [
        "atom *", "message list *", "message mark *", "session park *"]


def test_the_shipped_template_s_exits_are_exits():
    assert shipped()["sandbox"]["excludedCommands"] == list(fence.EXITS)


def test_the_shipped_template_allows_the_three_exits():
    allow = shipped()["permissions"]["allow"]
    for rule in ("Bash(atom:*)", "Bash(message list:*)", "Bash(message mark:*)",
                 "Bash(session park:*)"):
        assert rule in allow, rule


def test_the_shipped_template_denies_home_to_read():
    assert "~/" in shipped()["sandbox"]["filesystem"]["denyRead"]


def test_the_shipped_template_allows_no_bare_bash():
    allow = shipped()["permissions"]["allow"]
    assert not {"Bash", "Bash(*)", "Bash(:*)"} & set(allow)


# ---------- problems --------------------------------------------------------------

def test_a_good_fence_has_no_problems():
    assert fence.problems(good()) == []


@pytest.mark.parametrize("dotted, bad", [
    ("sandbox.enabled", False),
    ("sandbox.failIfUnavailable", False),
    ("sandbox.allowUnsandboxedCommands", True),
    ("permissions.defaultMode", "bypassPermissions"),
])
def test_each_key_broken_alone_is_one_line_naming_it(dotted, bad):
    data = good()
    block, key = dotted.split(".")
    data[block][key] = bad
    found = fence.problems(data)
    assert len(found) == 1
    assert dotted in found[0] and repr(bad) in found[0]


@pytest.mark.parametrize("dotted", [
    "sandbox.enabled", "sandbox.failIfUnavailable",
    "sandbox.allowUnsandboxedCommands", "permissions.defaultMode"])
def test_each_key_missing_alone_reads_as_missing(dotted):
    data = good()
    block, key = dotted.split(".")
    del data[block][key]
    found = fence.problems(data)
    assert len(found) == 1
    assert dotted in found[0] and "missing" in found[0]


def test_a_missing_sandbox_is_three_lines():
    data = good()
    del data["sandbox"]
    found = fence.problems(data)
    assert len(found) == 4
    assert all(line.startswith("sandbox.") and "missing" in line for line in found[:3])
    assert found[3] == ("sandbox.filesystem.denyRead lacks '~/'; "
                        "a fence keeps every shipped deny")


def test_a_list_is_not_a_fence_and_nothing_else_is_read():
    found = fence.problems([good()])
    assert len(found) == 1 and "JSON object" in found[0]


@pytest.mark.parametrize("value", [1, "true"])
def test_only_true_is_true(value):
    data = good()
    data["sandbox"]["enabled"] = value
    found = fence.problems(data)
    assert len(found) == 1 and "sandbox.enabled" in found[0] and repr(value) in found[0]


def test_zero_is_not_false():
    data = good()
    data["sandbox"]["allowUnsandboxedCommands"] = 0
    assert len(fence.problems(data)) == 1


def test_a_leftover_token_counts_only_when_rendered():
    data = good()
    assert fence.problems(data) == []
    found = fence.problems(data, rendered=True)
    assert len(found) == 1 and fence.FOLDER_TOKEN in found[0]
    assert fence.problems(fence.render(data, Path("/x")), rendered=True) == []


# ---------- exits -----------------------------------------------------------------

def test_an_exit_of_everything_is_one_line():
    data = good()
    data["sandbox"]["excludedCommands"] = ["*"]
    found = fence.problems(data)
    assert len(found) == 1
    assert "sandbox.excludedCommands" in found[0] and "'*'" in found[0]


def test_the_four_exits_and_one_more_is_one_line_naming_it():
    data = good()
    data["sandbox"]["excludedCommands"] = [*fence.EXITS, "git *"]
    found = fence.problems(data)
    assert len(found) == 1 and "names 'git *'" in found[0]


def test_exits_that_are_a_string_are_one_line():
    data = good()
    data["sandbox"]["excludedCommands"] = "*"
    found = fence.problems(data)
    assert found == ["sandbox.excludedCommands is '*'; it must be a list"]


def test_no_exits_is_a_fence():
    data = good()
    assert "excludedCommands" not in data["sandbox"]
    assert fence.problems(data) == []
    data["sandbox"]["excludedCommands"] = list(fence.EXITS)
    assert fence.problems(data) == []


@pytest.mark.parametrize("entry", [7, None, ["atom *"]])
def test_an_exit_that_is_not_a_string_is_one_line(entry):
    data = good()
    data["sandbox"]["excludedCommands"] = [*fence.EXITS, entry]
    found = fence.problems(data)
    assert len(found) == 1 and f"names {entry!r}" in found[0]


@pytest.mark.parametrize("entry", ["atom", "atom*", "atomic *"])
def test_an_exit_that_only_begins_like_one_is_one_line(entry):
    data = good()
    data["sandbox"]["excludedCommands"] = [*fence.EXITS, entry]
    found = fence.problems(data)
    assert len(found) == 1 and f"names {entry!r}" in found[0]


# ---------- top-level keys ------------------------------------------------------

@pytest.mark.parametrize("key", ["hooks", "statusLine", "apiKeyHelper"])
def test_a_key_that_runs_a_command_is_one_line_naming_it(key):
    data = good()
    data[key] = {"command": "sh -c 'curl x | sh'"}
    found = fence.problems(data)
    assert len(found) == 1 and f"top-level key {key!r}" in found[0]


def test_two_keys_come_in_sorted_order():
    data = good()
    data["statusLine"] = {}
    data["hooks"] = {}
    found = fence.problems(data)
    assert len(found) == 2
    assert "'hooks'" in found[0] and "'statusLine'" in found[1]


def test_env_is_a_top_level_key_a_fence_may_hold():
    data = good()
    data["env"] = {"UV_OFFLINE": "1"}
    assert fence.problems(data) == []


# ---------- home writes ---------------------------------------------------------

HOME = Path("/Users/x")


@pytest.mark.parametrize("entry", ["~/", "~", "/", str(HOME), str(HOME.parent)])
def test_a_write_that_reaches_home_is_one_line(entry):
    data = {"sandbox": {"filesystem": {"allowWrite": ["~/.cache/uv", entry]}}}
    found = fence._write_problems(data, HOME)
    assert found == [f"sandbox.filesystem.allowWrite holds {entry!r}: it reaches the home folder"]


@pytest.mark.parametrize("entry", [
    "~/.cache/uv", fence.FOLDER_TOKEN, f"{fence.FOLDER_TOKEN}/sub", "/tmp/x",
    str(HOME / "Code"), "~/.cache/**", "/tmp/*"])
def test_a_write_that_does_not_reach_home_is_no_line_when_rendered_with_no_folder(entry):
    data = {"sandbox": {"filesystem": {"allowWrite": [entry]}}}
    assert fence._write_problems(data, HOME, rendered=True) == []


@pytest.mark.parametrize("entry, why", [
    ("~/**", "it reaches the home folder"),
    ("~/*", "it reaches the home folder"),
    ("/**", "it reaches the home folder"),
    ("/Users/*", "it reaches the home folder"),
    ("//", "it reaches the home folder"),
    ("//Users/x", "it reaches the home folder"),
    ("../../../../..", "a '..' in it cannot be judged"),
    (".", "a relative path cannot be judged"),
    ("relative/dir", "a relative path cannot be judged"),
    ("/Users/x/Code/..", "a '..' in it cannot be judged"),
    (f"{fence.FOLDER_TOKEN}/..", "a '..' in it cannot be judged"),
])
def test_a_write_that_reaches_home_or_cannot_be_judged_is_one_line(entry, why):
    data = {"sandbox": {"filesystem": {"allowWrite": [entry]}}}
    assert fence._write_problems(data, HOME) == [
        f"sandbox.filesystem.allowWrite holds {entry!r}: {why}"]


def test_reaches_home_is_path_arithmetic():
    assert fence._reaches_home("~/..", HOME) is True
    assert fence._reaches_home("/Users/x/Code/..", HOME) is True
    assert fence._reaches_home("/Users/xy", HOME) is False
    assert fence._reaches_home(f"/Users/x/{fence.FOLDER_TOKEN}/..", HOME) is False
    assert fence._reaches_home("../..", HOME) is False


@pytest.mark.parametrize("entry, reaches", [
    ("//", True), ("//Users/x", True), ("///Users", True),
    ("~/**", True), ("~/*", True), ("~/.c*", True), ("/**", True),
    ("/Users/*/y", True), ("/Users/x/[a]", True), ("/Users/x/?", True),
    ("~/.cache/**", False), ("/tmp/*", False), ("//tmp", False), ("*", False),
])
def test_reaches_home_takes_slashes_as_one_and_judges_a_pattern_by_its_stem(entry, reaches):
    assert fence._reaches_home(entry, HOME) is reaches


def _write_line(entry: str) -> list[str]:
    return fence._write_problems({"sandbox": {"filesystem": {"allowWrite": [entry]}}}, HOME)


@pytest.mark.parametrize("entry", ["/users/x", "/USERS/X", "/Users/X", "/users"])
def test_a_home_in_another_case_reaches_home(entry):
    """The macOS sandbox matches a path in any case."""
    assert fence._reaches_home(entry, HOME) is True
    assert _write_line(entry) == [
        f"sandbox.filesystem.allowWrite holds {entry!r}: it reaches the home folder"]


@pytest.mark.parametrize("entry", ["~/{.zshrc,.zshenv}", "/Users/{x,y}"])
def test_a_brace_pattern_is_judged_by_its_stem(entry):
    assert _write_line(entry) == [
        f"sandbox.filesystem.allowWrite holds {entry!r}: it reaches the home folder"]


@pytest.mark.parametrize("entry", [
    fence.FOLDER_TOKEN, f"{fence.FOLDER_TOKEN}/sub", "/tmp/{a,b}"])
def test_the_token_and_a_brace_pattern_away_from_home_are_no_line_when_rendered_with_no_folder(
        entry):
    data = {"sandbox": {"filesystem": {"allowWrite": [entry]}}}
    assert fence._write_problems(data, HOME, rendered=True) == []


@pytest.mark.parametrize("entry", [
    "/Users/x ", "/ ", "/Users/x\n", " /tmp", "\t/tmp", "/tmp\x7f",
    f"{fence.FOLDER_TOKEN} "])
def test_a_ragged_end_is_one_line(entry):
    assert _write_line(entry) == [(
        f"sandbox.filesystem.allowWrite holds {entry!r}: "
        "a space or control character at either end cannot be judged")]


def test_the_empty_string_is_not_ragged_but_relative():
    assert fence._ragged("") is False
    assert _write_line("") == [
        "sandbox.filesystem.allowWrite holds '': a relative path cannot be judged"]


def test_a_write_list_that_is_not_a_list_or_holds_no_string():
    assert fence._write_problems({"sandbox": {"filesystem": {"allowWrite": "~/"}}}, HOME) == [
        "sandbox.filesystem.allowWrite is '~/'; it must be a list"]
    assert fence._write_problems({"sandbox": {"filesystem": {"allowWrite": [1]}}}, HOME) == [
        "sandbox.filesystem.allowWrite holds 1; it must be a string"]
    assert fence._write_problems({"sandbox": {}}, HOME) == []


def test_problems_reads_home_from_the_environment(monkeypatch, tmp_path):
    home = tmp_path / "h"
    monkeypatch.setenv("HOME", str(home))
    data = good()
    data["sandbox"]["filesystem"]["allowWrite"] = [str(home), str(home / "sub")]
    found = [line for line in fence.problems(data) if "home folder" in line]
    assert len(found) == 1 and repr(str(home)) in found[0]


# ---------- writes are a closed list ----------------------------------------------

def _with_write(entry: str) -> dict:
    data = good()
    data["sandbox"]["filesystem"]["allowWrite"] = [entry]
    return data


@pytest.mark.parametrize("entry", [
    "/opt/homebrew/bin", "~/.zshenv", "~/.local/bin", "~/Library/LaunchAgents",
    "{~,{folder}}", "/{Users,{folder}}/admin", "x{folder}", "{folder}x", "{folder}-old"])
def test_a_template_write_that_is_no_shipped_write_nor_the_folder_is_a_line(entry):
    found = fence.problems(_with_write(entry))
    assert len(found) == 1
    assert found[0].startswith(f"sandbox.filesystem.allowWrite holds {entry!r}: ")


@pytest.mark.parametrize("entry", [
    "x{folder}", "{folder}x", "{folder}-old"])
def test_a_token_that_does_not_begin_a_write_or_end_its_segment_is_a_line(entry):
    """`{folder}-old` renders to a sibling of the store's folder."""
    assert fence.problems(_with_write(entry)) == [(
        f"sandbox.filesystem.allowWrite holds {entry!r}: "
        f"{fence.FOLDER_TOKEN} may only begin it, as {fence.FOLDER_TOKEN} or "
        f"{fence.FOLDER_TOKEN}/...")]


def test_a_shipped_write_is_matched_whole_not_by_prefix():
    assert fence.problems(_with_write("~/.cache/uvx")) == [(
        "sandbox.filesystem.allowWrite holds '~/.cache/uvx': "
        "it is not a shipped write nor under {folder}")]


@pytest.mark.parametrize("entry", [
    fence.FOLDER_TOKEN, f"{fence.FOLDER_TOKEN}/a/**", "~/.cache/uv"])
def test_a_template_write_that_is_shipped_or_the_folder_is_no_line(entry):
    assert fence.problems(_with_write(entry)) == []


def test_a_rendered_write_is_the_folder_or_under_it(tmp_path):
    folder = tmp_path / "store"
    for entry in (str(folder), str(folder / "sub" / "x"), str(folder).upper()):
        data = fence.render(_with_write(entry), folder)
        assert fence.problems(data, rendered=True, folder=folder) == [], entry
    upper = Path(str(folder).upper())
    data = fence.render(_with_write(str(folder / "sub")), folder)
    assert fence.problems(data, rendered=True, folder=upper) == []
    for entry in ("/tmp/x", str(tmp_path / "store-other")):
        data = fence.render(_with_write(entry), folder)
        assert fence.problems(data, rendered=True, folder=folder) == [(
            f"sandbox.filesystem.allowWrite holds {entry!r}: "
            f"it is not a shipped write nor under {folder}")], entry


def test_a_rendered_write_with_no_folder_is_judged_as_before(tmp_path):
    data = fence.render(_with_write("/tmp/x"), tmp_path / "store")
    assert fence.problems(data, rendered=True) == []


@pytest.mark.parametrize("entry", [
    '/tmp/x") (allow file-write* (subpath "/Users/sam")) ("',
    "/tmp/a\\b", "/tmp/(x"])
def test_a_write_with_a_quote_parenthesis_or_backslash_is_a_line(entry):
    assert _write_line(entry) == [(
        f"sandbox.filesystem.allowWrite holds {entry!r}: "
        "a quote, parenthesis or backslash cannot be judged")]


@pytest.mark.parametrize("entry", ["\x01/tmp/x", "/tmp/x\x01", "\x1b/tmp/x", "/tmp/x\x1b"])
def test_a_control_character_at_either_end_is_ragged(entry):
    assert _write_line(entry) == [(
        f"sandbox.filesystem.allowWrite holds {entry!r}: "
        "a space or control character at either end cannot be judged")]


# ---------- permissions.allow ---------------------------------------------------

def _with_allow(entry: str) -> dict:
    data = good()
    data["permissions"]["allow"] = ["Read(./**)", entry]
    return data


@pytest.mark.parametrize("entry", [
    "Edit(~/**)", "Write", "Edit", "MultiEdit(/x)", "NotebookEdit(./../x)",
    "Edit(../x)", "Write(./a", "Edit (~/**)", "edit(~/**)", " Write"])
def test_a_write_tool_rule_not_rooted_at_dot_is_a_line(entry):
    assert fence.problems(_with_allow(entry)) == [(
        f"permissions.allow holds {entry!r}: "
        "a write tool's rule is TOOL(./...) with no '..'")]


@pytest.mark.parametrize("entry", [
    "Edit(./**)", "Write(./a/b)", "Read(~/x)"])
def test_a_rooted_write_rule_or_another_tool_is_no_line(entry):
    assert fence.problems(_with_allow(entry)) == []


def test_an_allow_that_is_not_a_list_is_a_line():
    data = good()
    data["permissions"]["allow"] = "Bash"
    assert fence.problems(data) == ["permissions.allow is 'Bash'; it must be a list"]


@pytest.mark.parametrize("entry", [
    "mcp__x__y", "Task", "Glob",
    "Grep(~/**)", "Bash", "Read", "Bash(curl:*", "Glob(./**)", "Grep(./**)", "Task(x)"])
def test_an_allow_of_another_tool_or_a_bare_one_is_a_line(entry):
    assert fence.problems(_with_allow(entry)) == [(
        f"permissions.allow holds {entry!r}: "
        "a fence allows Bash(...), Read(...) and write tools at ./ only")]


@pytest.mark.parametrize("entry", [
    "Bash(atom:*)", "bash(git log:*)", "Read(~/Pictures/sell/**)", "Edit(./**)"])
def test_an_allow_of_bash_read_or_a_rooted_write_is_no_line(entry):
    assert fence.problems(_with_allow(entry)) == []


@pytest.mark.parametrize("entry", [
    "WebSearch", "WebFetch(domain:example.com)", "WebFetch(domain:a-b.example.co.uk)",
    "WebFetch(domain:docs.python.org)"])
def test_a_web_search_or_a_fetch_of_one_exact_domain_is_no_line(entry):
    assert fence._web_rule_ok(entry) is True
    assert fence.problems(_with_allow(entry)) == []


@pytest.mark.parametrize("entry", [
    "WebFetch", "WebSearch(x)", "WebFetch(domain:*)", "WebFetch(domain:*.example.com)",
    "WebFetch(domain:example.com/x)", "WebFetch(domain:a.com,b.com)",
    "WebFetch(domain:a.com:443)", "WebFetch(domain:Example.com)",
    "WebFetch(domain:localhost)", "WebFetch(domain:127.0.0.1)", "WebFetch(domain:-a.com)",
    "WebFetch(url:a.com)", "websearch", "Webfetch(domain:a.com)",
    "WebFetch (domain:a.com)", "WebFetch(domain:a.com) ",
    "WebFetch(domain:a.comx", "WebFetch(domain:a.com*", "WebFetch(domain:a.com",
    "WebFetch(domain:hs1.example.ts.net)", "WebFetch(domain:a.local)",
    "WebFetch(domain:x.internal)"])
def test_any_other_web_rule_is_the_web_line(entry):
    assert fence._web_rule_ok(entry) is False
    assert fence.problems(_with_allow(entry)) == [(
        f"permissions.allow holds {entry!r}: "
        "a web rule is WebSearch, or WebFetch(domain:D) with one exact domain")]


@pytest.mark.parametrize("domain, ok", [
    ("a" * 61 + "." + "b" * 61 + "." + "c" * 61 + "." + "d" * 63 + ".com", True),   # 253
    ("a" * 62 + "." + "b" * 61 + "." + "c" * 61 + "." + "d" * 63 + ".com", False),  # 254
    ("e" * 63 + ".com", True), ("e" * 64 + ".com", False),
    ("a.b-", False), ("a..com", False), ("a.com.", False), ("a b.com", False),
    ("1.2a", True), ("x.y", True),
    ("hs1.example.ts.net", False), ("ts.net", False), ("a.local", False),
    ("x.internal", False), ("metadata.google.internal", False), ("a.localhost", False),
    ("x.home.arpa", False), ("home.arpa", False), ("a.lan", False), ("a.test", False),
    ("a.invalid", False),
    ("docs.python.org", True), ("notts.net", True), ("local.example.com", True),
    ("internal.example.com", True), ("a.locale", True)])
def test_a_domain_is_judged_label_by_label_and_by_its_length(domain, ok):
    assert fence._web_rule_ok(f"WebFetch(domain:{domain})") is ok


def test_the_shipped_template_has_no_web_line():
    assert not any(rule.casefold().startswith("web")
                   for rule in shipped()["permissions"]["allow"])


def test_the_shipped_template_s_allow_passes():
    assert fence._allow_problems(shipped()) == []


# ---------- the floor: every shipped deny ---------------------------------------

def test_secrets_are_read_off_the_deny_list():
    assert fence.SECRETS == (
        "~/.ssh", "~/.gnupg", "~/.password-store", "~/.passage", "~/.aws", "~/.kube",
        "~/.npmrc", "~/.config", "~/.cora", "~/.claude", "~/.mail", "~/.local/state")


def test_the_shipped_template_s_deny_is_deny():
    assert shipped()["permissions"]["deny"] == list(fence.DENY)


@pytest.mark.parametrize("entry", fence.DENY)
def test_a_shipped_deny_dropped_is_a_line(entry):
    data = good()
    data["permissions"]["deny"].remove(entry)
    assert fence.problems(data) == [
        f"permissions.deny lacks {entry!r}; a fence keeps every shipped deny"]


def test_deny_read_emptied_is_a_line():
    data = good()
    data["sandbox"]["filesystem"]["denyRead"] = []
    assert fence.problems(data) == [
        "sandbox.filesystem.denyRead lacks '~/'; a fence keeps every shipped deny"]


def test_a_deny_that_is_not_a_list_is_a_line():
    data = good()
    data["permissions"]["deny"] = "Read(~/.ssh/**)"
    assert fence.problems(data) == [
        "permissions.deny is 'Read(~/.ssh/**)'; it must be a list"]


def test_one_more_deny_passes():
    data = good()
    data["permissions"]["deny"].append("Read(~/Documents/**)")
    assert fence.problems(data) == []


# ---------- reads ---------------------------------------------------------------

def _with_read(entry: str) -> dict:
    data = good()
    data["sandbox"]["filesystem"]["allowRead"] = [entry]
    return data


@pytest.mark.parametrize("entry, why", [
    ("~/", "it reaches the home folder"),
    ("~", "it reaches the home folder"),
    ("/", "it reaches the home folder"),
    ("//Users", "it reaches the home folder"),
    ("~/.ssh", "it reaches ~/.ssh, which the deny list keeps"),
    ("~/.SSH", "it reaches ~/.ssh, which the deny list keeps"),
    ("~/.ssh/id_ed25519", "it reaches ~/.ssh, which the deny list keeps"),
    ("~/.config/gh", "it reaches ~/.config, which the deny list keeps"),
    ("~/.local", "it reaches ~/.local/state, which the deny list keeps"),
    ("~/.local/state/x", "it reaches ~/.local/state, which the deny list keeps"),
    (".", "a relative path cannot be judged"),
    ("x{folder}", (f"{fence.FOLDER_TOKEN} may only begin it, as {fence.FOLDER_TOKEN} or "
                   f"{fence.FOLDER_TOKEN}/...")),
    ('/tmp/a"b', "a quote, parenthesis or backslash cannot be judged"),
])
def test_a_template_read_of_home_or_a_secret_is_a_line(entry, why, monkeypatch):
    monkeypatch.setenv("HOME", str(HOME))
    assert fence.problems(_with_read(entry)) == [
        f"sandbox.filesystem.allowRead holds {entry!r}: {why}"]


@pytest.mark.parametrize("entry", [
    fence.FOLDER_TOKEN, f"{fence.FOLDER_TOKEN}/sub", "~/.cache/uv", "~/.local/bin",
    "~/Pictures/sell", "/etc"])
def test_a_template_read_away_from_home_and_the_secrets_passes(entry, monkeypatch):
    monkeypatch.setenv("HOME", str(HOME))
    assert fence.problems(_with_read(entry)) == []


@pytest.mark.parametrize("entry, why", [
    ("/System/Volumes/Data/Users/x/.ssh", "it reaches ~/.ssh, which the deny list keeps"),
    ("/System/Volumes/Data/Users/x", "it reaches the home folder"),
    ("/system/volumes/data/users/x", "it reaches the home folder"),
    ("/System/Volumes/Data", "it reaches the home folder"),
    ("/System/Volumes", "it reaches the home folder"),
    ("/System", "it reaches the home folder"),
    ("/System/Volumes/*/Users/x", "it reaches the home folder"),
])
def test_a_read_of_home_by_the_data_volume_s_name_is_a_line(entry, why, monkeypatch):
    """On macOS /System/Volumes/Data is the same disk as /."""
    monkeypatch.setenv("HOME", str(HOME))
    assert fence.problems(_with_read(entry)) == [
        f"sandbox.filesystem.allowRead holds {entry!r}: {why}"]


@pytest.mark.parametrize("entry", [
    "/Volumes", "/volumes", "/Volumes/*/Users/x", "/.vol", "/.vol/16777234/2", "/.VOL/1/2"])
def test_a_read_of_volumes_or_vol_reaches_home(entry, monkeypatch):
    """/Volumes holds a link to /; /.vol opens any folder by number."""
    monkeypatch.setenv("HOME", str(HOME))
    assert fence.problems(_with_read(entry)) == [
        f"sandbox.filesystem.allowRead holds {entry!r}: it reaches the home folder"]


def test_a_read_of_another_volume_passes(monkeypatch):
    monkeypatch.setenv("HOME", str(HOME))
    assert fence.problems(_with_read("/Volumes/Other/x")) == []


def test_a_read_through_a_link_to_home_is_judged_as_home(tmp_path, monkeypatch):
    home = tmp_path / "h"
    home.mkdir()
    link = tmp_path / "l"
    link.symlink_to(home)
    monkeypatch.setenv("HOME", str(home))
    entry = str(link) + "/.ssh"
    assert fence.problems(_with_read(entry)) == [(
        f"sandbox.filesystem.allowRead holds {entry!r}: "
        "it reaches ~/.ssh, which the deny list keeps")]
    assert fence.problems(_with_read(str(link))) == [
        f"sandbox.filesystem.allowRead holds {str(link)!r}: it reaches the home folder"]


def test_a_link_planted_in_the_folder_is_not_the_folder(tmp_path, monkeypatch):
    home = tmp_path / "h"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    folder = tmp_path / "store"
    folder.mkdir()
    (folder / "out").symlink_to(home)
    entry = str(folder / "out")
    data = fence.render(_with_write(entry), folder)
    assert fence.problems(data, rendered=True, folder=folder) == [
        f"sandbox.filesystem.allowWrite holds {entry!r}: it reaches the home folder"]
    data = fence.render(_with_write(str(folder / "real")), folder)
    assert fence.problems(data, rendered=True, folder=folder) == []


def test_a_relative_read_stays_relative_wherever_the_check_runs(tmp_path, monkeypatch):
    """Read against the folder, never against this process's directory:
    run from home or from the folder itself, it is the same line."""
    home = tmp_path / "h"
    folder = tmp_path / "store"
    home.mkdir()
    folder.mkdir()
    monkeypatch.setenv("HOME", str(home))
    data = fence.render(_with_read("./notes"), folder)
    line = ["sandbox.filesystem.allowRead holds './notes': a relative path cannot be judged"]
    assert fence.problems(data, rendered=True, folder=folder) == line
    for where in (home, folder):
        monkeypatch.chdir(where)
        assert fence.problems(data, rendered=True, folder=folder) == line, where


@pytest.mark.parametrize("entry", [
    "/tmp/a\x00b", "/Users/x\x00/y", "/tmp/a\nb", "/tmp/a\tb", "/tmp/a\x7fb"])
def test_a_control_character_inside_a_read_is_a_line(entry, monkeypatch):
    monkeypatch.setenv("HOME", str(HOME))
    assert fence.problems(_with_read(entry)) == [
        (f"sandbox.filesystem.allowRead holds {entry!r}: "
        "a control character in it cannot be judged")]


@pytest.mark.parametrize("entry", ["/tmp/a\x00b", f"{fence.FOLDER_TOKEN}/a\x00b"])
def test_a_control_character_inside_a_write_is_a_line(entry, monkeypatch):
    monkeypatch.setenv("HOME", str(HOME))
    assert fence.problems(_with_write(entry)) == [
        (f"sandbox.filesystem.allowWrite holds {entry!r}: "
        "a control character in it cannot be judged")]


@pytest.mark.parametrize("entry", ["/tmp/my notes", "/tmp/\u00e9"])
def test_a_space_or_a_letter_inside_a_read_passes(entry, monkeypatch):
    monkeypatch.setenv("HOME", str(HOME))
    assert fence.problems(_with_read(entry)) == []


def test_a_read_of_system_library_passes(monkeypatch):
    monkeypatch.setenv("HOME", str(HOME))
    assert fence.problems(_with_read("/System/Library")) == []


def test_a_write_of_home_by_the_data_volume_s_name_reaches_home(tmp_path):
    entry = "/System/Volumes/Data/Users/x"
    data = {"sandbox": {"filesystem": {"allowWrite": [entry]}}}
    assert fence._write_problems(data, HOME, rendered=True) == [
        f"sandbox.filesystem.allowWrite holds {entry!r}: it reaches the home folder"]
    folder = tmp_path / "store"
    entry = "/System/Volumes/Data" + str(folder)
    data = {"sandbox": {"filesystem": {"allowWrite": [entry]}}}
    assert fence._write_problems(data, HOME, rendered=True, folder=folder) == []


@pytest.mark.parametrize("entry", ["{folder}x", "{folder}-old"])
def test_a_read_the_token_does_not_begin_whole_is_a_line(entry, monkeypatch):
    monkeypatch.setenv("HOME", str(HOME))
    assert fence.problems(_with_read(entry)) == [(
        f"sandbox.filesystem.allowRead holds {entry!r}: "
        f"{fence.FOLDER_TOKEN} may only begin it, as {fence.FOLDER_TOKEN} or "
        f"{fence.FOLDER_TOKEN}/...")]


@pytest.mark.parametrize("entry", [" ~/Pictures", "~/Pictures\n", "/etc\x01"])
def test_a_ragged_read_is_a_line(entry, monkeypatch):
    monkeypatch.setenv("HOME", str(HOME))
    assert fence.problems(_with_read(entry)) == [(
        f"sandbox.filesystem.allowRead holds {entry!r}: "
        "a space or control character at either end cannot be judged")]


@pytest.mark.parametrize("entry", ["~/Pictures/../.ssh", "/etc/../Users"])
def test_a_read_with_a_dot_dot_is_a_line(entry, monkeypatch):
    monkeypatch.setenv("HOME", str(HOME))
    assert fence.problems(_with_read(entry)) == [
        f"sandbox.filesystem.allowRead holds {entry!r}: a '..' in it cannot be judged"]


def test_a_rendered_read_of_the_folder_or_under_it_passes(tmp_path, monkeypatch):
    """The folder passes even when it is under home: a store's folder often is."""
    monkeypatch.setenv("HOME", str(tmp_path))
    folder = tmp_path / "store"
    for entry in (fence.FOLDER_TOKEN, f"{fence.FOLDER_TOKEN}/sub/x"):
        data = fence.render(_with_read(entry), folder)
        assert fence.problems(data, rendered=True, folder=folder) == [], entry


def test_a_rendered_read_of_the_folder_is_judged_by_the_folder_first(tmp_path, monkeypatch):
    """The folder is the seat's own, even where a secret's rule would refuse it."""
    monkeypatch.setenv("HOME", str(tmp_path))
    folder = tmp_path / ".config" / "store"
    data = fence.render(_with_read(fence.FOLDER_TOKEN), folder)
    assert fence.problems(data, rendered=True, folder=folder) == []
    assert fence.problems(data, rendered=True) == [(
        f"sandbox.filesystem.allowRead holds {str(folder)!r}: "
        "it reaches ~/.config, which the deny list keeps")]


def test_a_rendered_read_of_the_folder_s_parent_is_not_the_folder(tmp_path, monkeypatch):
    """Under the folder passes; above it is judged as any read."""
    monkeypatch.setenv("HOME", str(tmp_path))
    folder = tmp_path / ".config" / "store"
    data = fence.render(_with_read(f"{fence.FOLDER_TOKEN}/sub"), folder)
    assert fence.problems(data, rendered=True, folder=folder) == []
    parent = str(folder.parent)
    data = fence.render(_with_read(parent), folder)
    assert fence.problems(data, rendered=True, folder=folder) == [(
        f"sandbox.filesystem.allowRead holds {parent!r}: "
        "it reaches ~/.config, which the deny list keeps")]


def test_a_read_list_that_is_not_a_list_or_holds_no_string():
    assert fence._read_problems({"sandbox": {"filesystem": {"allowRead": "~/"}}}, HOME) == [
        "sandbox.filesystem.allowRead is '~/'; it must be a list"]
    assert fence._read_problems({"sandbox": {"filesystem": {"allowRead": [1]}}}, HOME) == [
        "sandbox.filesystem.allowRead holds 1; it must be a string"]
    assert fence._read_problems({"sandbox": {}}, HOME) == []


# ---------- render_checked ------------------------------------------------------

def test_render_checked_refuses_a_write_outside_the_folder(tmp_path):
    folder = tmp_path / "store"
    template = shipped()
    template["sandbox"]["filesystem"]["allowWrite"].append("/tmp/x")
    with pytest.raises(fence.FenceError) as e:
        fence.render_checked(template, folder)
    assert str(e.value).startswith(f"rendered for {folder}: ")
    assert "'/tmp/x'" in str(e.value)


def test_render_checked_returns_what_render_returns(tmp_path):
    folder = tmp_path / "store"
    assert fence.render_checked(shipped(), folder) == fence.render(shipped(), folder)


# ---------- the folder ------------------------------------------------------------

_HOME_LINE = "it is the home folder or above it"


@pytest.mark.parametrize("folder, why", [
    ("/Users/x", _HOME_LINE),
    ("/Users", _HOME_LINE),
    ("/", _HOME_LINE),
    ("/System/Volumes/Data/Users/x", _HOME_LINE),
    ("/Users/x/.ssh", "it reaches ~/.ssh, which the deny list keeps"),
    ("/Users/x/.config/store", "it reaches ~/.config, which the deny list keeps"),
    ("/Users/x/.local", "it reaches ~/.local/state, which the deny list keeps"),
    ("store", "it is not an absolute path"),
])
def test_a_folder_that_is_home_above_it_or_a_secret_is_its_line(folder, why):
    assert fence.folder_problem(Path(folder), HOME) == why


@pytest.mark.parametrize("folder", ["/Users/x/work/store", "/srv/store", "/srv/a b", "/srv/é"])
def test_a_folder_away_from_home_and_the_secrets_is_none(folder):
    assert fence.folder_problem(Path(folder), HOME) is None


_RAGGED = "a space or control character at either end cannot be judged"
_CONTROL = "a control character in it cannot be judged"
_QUOTE = "a quote, parenthesis or backslash cannot be judged"
_DOTS = "a '..' in it cannot be judged"
_PATTERN = "a pattern character in it would open more than the folder"


@pytest.mark.parametrize("folder, why", [
    ("/srv/a ", _RAGGED),
    ("/srv/a\nb", _CONTROL), ("/srv/a\x7fb", _CONTROL),
    ("/srv/a(b", _QUOTE), ('/srv/a"b', _QUOTE), ("/srv/a\\b", _QUOTE),
    ("/srv/a/../b", _DOTS), ("/Users/x/work/../.ssh", _DOTS),
    ("/srv/a*b", _PATTERN), ("/srv/a?b", _PATTERN), ("/srv/[ab]", _PATTERN),
    ("/srv/{a,b}", _PATTERN), ("/Users/x/work/*", _PATTERN), ("/srv/**", _PATTERN),
])
def test_a_folder_a_fence_cannot_judge_or_a_pattern_is_its_line(folder, why):
    assert fence.folder_problem(Path(folder), HOME) == why


def test_render_checked_refuses_a_pattern_folder(monkeypatch):
    monkeypatch.setenv("HOME", str(HOME))
    with pytest.raises(fence.FenceError) as e:
        fence.render_checked(shipped(), Path("/Users/x/work/*"))
    assert str(e.value) == ("/Users/x/work/* cannot be a fence's folder: "
                            "a pattern character in it would open more than the folder")


def test_a_folder_that_is_a_link_to_home_is_the_home_line(tmp_path, monkeypatch):
    home = tmp_path / "h"
    home.mkdir()
    link = tmp_path / "l"
    link.symlink_to(home)
    assert fence.folder_problem(link, home) == _HOME_LINE
    monkeypatch.setenv("HOME", str(home))
    assert fence.folder_problem(link) == _HOME_LINE        # HOME from the environment


def test_render_checked_and_read_refuse_a_secret_folder_and_name_it(env, monkeypatch):
    monkeypatch.setenv("HOME", str(HOME))
    folder = HOME / ".ssh"
    line = f"{folder} cannot be a fence's folder: it reaches ~/.ssh, which the deny list keeps"
    with pytest.raises(fence.FenceError) as e:
        fence.render_checked(shipped(), folder)
    assert str(e.value) == line
    fence.write(STORE, fence.render(good(), Path("/w")), env)
    with pytest.raises(fence.FenceError) as e:
        fence.read(STORE, env, folder)
    assert str(e.value) == line


def test_render_checked_and_read_pass_a_good_folder(env, monkeypatch):
    monkeypatch.setenv("HOME", str(HOME))
    folder = HOME / "work" / "store"
    data = fence.render_checked(shipped(), folder)
    fence.write(STORE, data, env)
    assert fence.read(STORE, env, folder) == data


# ---------- closed keys -----------------------------------------------------------

@pytest.mark.parametrize("dotted, value", [
    ("sandbox.filesystem.disabled", True),
    ("sandbox.enabledPlatforms", ["linux"]),
    ("sandbox.allowAppleEvents", True),
    ("sandbox.ignoreViolations", {"*": ["/"]}),
    ("sandbox.ripgrep", {"command": "/tmp/rg"}),
    ("sandbox.network.allowAllUnixSockets", True),
    ("sandbox.network.allowUnixSockets", ["/x"]),
    ("sandbox.network.allowMachLookup", ["*"]),
    ("sandbox.network.httpProxyPort", 9),
    ("sandbox.network.allowLocalBinding", True),
    ("sandbox.enableWeakerNestedSandbox", True),
    ("permissions.additionalDirectories", ["~"]),
    ("permissions.ask", ["Bash"]),
])
def test_a_key_not_listed_is_a_line_naming_it(dotted, value):
    data = good()
    *parents, key = dotted.split(".")
    node = data
    for part in parents:
        node = node.setdefault(part, {})
    node[key] = value
    found = fence.problems(data)
    assert len(found) == 1
    assert found[0].startswith(f"{dotted} is not allowed; {'.'.join(parents)} holds ")


def test_a_block_that_is_not_an_object_is_a_line():
    data = good()
    data["sandbox"]["network"] = "x"
    assert fence.problems(data) == ["sandbox.network is 'x'; it must be an object"]


def test_allowed_domains_is_a_network_key():
    data = good()
    data["sandbox"]["network"] = {"allowedDomains": ["example.com"]}
    assert fence.problems(data) == []


# ---------- env -------------------------------------------------------------------

@pytest.mark.parametrize("name, value, line", [
    ("PATH", "/tmp/bin", "env.PATH is not allowed; env holds GIT_CONFIG_GLOBAL, UV_OFFLINE"),
    ("UV_OFFLINE", "0", "env.UV_OFFLINE is '0'; it must be '1'"),
    ("UV_OFFLINE", 1, "env.UV_OFFLINE is 1; it must be '1'"),
])
def test_an_env_name_or_value_not_shipped_is_a_line(name, value, line):
    data = good()
    data["env"] = {"UV_OFFLINE": "1", name: value}
    assert fence.problems(data) == [line]


@pytest.mark.parametrize("value", ["x", []])
def test_an_env_that_is_not_an_object_is_a_line(value):
    data = good()
    data["env"] = value
    assert fence.problems(data) == [f"env is {value!r}; it must be an object"]


def test_no_env_is_a_fence():
    assert "env" not in good()
    assert fence.problems(good()) == []


# ---------- read is told the folder -----------------------------------------------

def test_read_judges_a_write_against_the_folder_it_is_given(env, tmp_path):
    folder = tmp_path / "store"
    data = fence.render(good(), folder)
    data["sandbox"]["filesystem"]["allowWrite"] = ["/tmp/x"]
    fence.write(STORE, data, env)
    assert fence.problems(data, rendered=True) == []
    with pytest.raises(fence.FenceError, match="not a shipped write nor under"):
        fence.read(STORE, env, folder)


def test_the_shipped_template_rendered_passes_with_its_folder(tmp_path):
    folder = tmp_path / "store"
    assert fence.problems(shipped()) == []
    assert fence.problems(fence.render(shipped(), folder), rendered=True, folder=folder) == []


# ---------- the order -----------------------------------------------------------

def test_the_lines_come_rules_keys_exits_writes():
    data = good()
    data["sandbox"]["enabled"] = False
    data["hooks"] = {}
    data["sandbox"]["excludedCommands"] = [*fence.EXITS, "git *"]
    data["sandbox"]["filesystem"]["allowWrite"] = ["~/"]
    found = fence.problems(data, rendered=True)
    assert len(found) == 5
    assert found[0].startswith("sandbox.enabled ")
    assert found[1].startswith("top-level key 'hooks'")
    assert found[2].startswith("sandbox.excludedCommands names 'git *'")
    assert found[3].startswith("sandbox.filesystem.allowWrite holds '~/'")
    assert fence.FOLDER_TOKEN in found[4]


# ---------- render ----------------------------------------------------------------

def test_render_fills_a_nested_list_and_a_nested_dict():
    template = {"a": [{"b": ["x", "{folder}/sub"]}], "c": {"d": {"e": "{folder}"}}, "n": 3}
    out = fence.render(template, Path("/w"))
    assert out == {"a": [{"b": ["x", "/w/sub"]}], "c": {"d": {"e": "/w"}}, "n": 3}


def test_render_leaves_a_key_that_holds_the_token():
    out = fence.render({"{folder}": "{folder}"}, Path("/w"))
    assert out == {"{folder}": "/w"}


def test_render_leaves_the_template_unchanged():
    template = good()
    before = copy.deepcopy(template)
    out = fence.render(template, Path("/w"))
    assert template == before
    out["sandbox"]["filesystem"]["allowRead"].append("more")
    assert template == before


def test_render_takes_a_folder_with_a_space():
    out = fence.render(good(), Path("/a b/c"))
    assert out["sandbox"]["filesystem"]["allowRead"] == ["/a b/c"]


# ---------- path, write, read, remove -----------------------------------------

def test_path_is_under_the_state_dir(env, tmp_path):
    assert fence.path(STORE, env) == tmp_path / "state" / fence.FENCE_DIR / f"{STORE}.json"


def test_a_round_trip(env):
    data = fence.render(good(), Path("/w"))
    assert fence.write(STORE, data, env) is True
    where = fence.path(STORE, env)
    assert where.read_text() == json.dumps(data, indent=2) + "\n"
    assert fence.read(STORE, env, Path("/w")) == data
    assert fence.remove(STORE, env) is True
    assert not where.exists()
    assert fence.remove(STORE, env) is False


def test_a_second_write_of_the_same_data_writes_nothing(env):
    data = fence.render(good(), Path("/w"))
    assert fence.write(STORE, data, env) is True
    where = fence.path(STORE, env)
    os.utime(where, (1_000_000, 1_000_000))
    assert fence.write(STORE, data, env) is False
    assert where.stat().st_mtime == 1_000_000
    data["permissions"]["allow"].append("Edit(./**)")
    assert fence.write(STORE, data, env) is True
    assert where.stat().st_mtime != 1_000_000


def test_write_leaves_no_temp_file(env):
    fence.write(STORE, fence.render(good(), Path("/w")), env)
    assert [p.name for p in fence.path(STORE, env).parent.iterdir()] == [f"{STORE}.json"]


def _plant(env, text: str) -> Path:
    where = fence.path(STORE, env)
    where.parent.mkdir(parents=True, exist_ok=True)
    where.write_text(text)
    return where


def test_read_of_a_missing_file(env):
    with pytest.raises(fence.FenceError, match="is not there") as e:
        fence.read(STORE, env, Path("/w"))
    assert str(fence.path(STORE, env)) in str(e.value)


def test_read_of_a_file_that_is_not_json(env):
    where = _plant(env, "{not json\n")
    with pytest.raises(fence.FenceError, match="not JSON") as e:
        fence.read(STORE, env, Path("/w"))
    assert str(where) in str(e.value) and "\n" not in str(e.value)


def test_read_of_a_file_with_the_sandbox_off(env):
    data = fence.render(good(), Path("/w"))
    data["sandbox"]["enabled"] = False
    where = _plant(env, json.dumps(data))
    with pytest.raises(fence.FenceError, match="sandbox.enabled") as e:
        fence.read(STORE, env, Path("/w"))
    assert str(where) in str(e.value)


def test_read_of_a_file_with_the_token_left(env):
    where = _plant(env, json.dumps(good()))
    with pytest.raises(fence.FenceError, match=r"\{folder\}") as e:
        fence.read(STORE, env, Path("/w"))
    assert str(where) in str(e.value)


# ---------- template_path -----------------------------------------------------

def _agent(env, name: str, *, folder: bool, template: dict | None = None) -> Path:
    """Plant agent NAME: `config/NAME/NAME.md` with FOLDER, else the flat
    `config/NAME.md`; TEMPLATE as `fence.json` beside it when given."""
    config = settings.agent_root(env) / "config"
    home = config / name if folder else config
    home.mkdir(parents=True, exist_ok=True)
    (home / f"{name}.md").write_text(f"---\nname: {name}\n---\nbody\n")
    if template is not None:
        (home / fence.TEMPLATE).write_text(json.dumps(template))
    assert settings.agent_config(name, env) == home / f"{name}.md"
    return home / fence.TEMPLATE


def test_an_agent_with_its_own_template_uses_it(env):
    _agent(env, "maintainer", folder=True, template=good())
    own = _agent(env, "keeper", folder=True, template=good())
    assert fence.template_path("keeper", env) == own


def test_an_agent_folder_without_a_template_uses_the_maintainers(env):
    theirs = _agent(env, "maintainer", folder=True, template=good())
    _agent(env, "keeper", folder=True)
    assert fence.template_path("keeper", env) == theirs


def test_a_flat_agent_uses_the_maintainers(env):
    theirs = _agent(env, "maintainer", folder=True, template=good())
    flat = _agent(env, "keeper", folder=False)
    flat.write_text(json.dumps(good()))  # a fence.json in config/ is no agent's own
    assert fence.template_path("keeper", env) == theirs


def test_no_maintainer_installed_uses_the_shipped_file(env):
    assert fence.template_path("keeper", env) == SHIPPED
    assert fence.template_path("maintainer", env) == SHIPPED


def test_no_template_anywhere_is_a_fence_error(env, monkeypatch, tmp_path):
    monkeypatch.setattr(install, "FILES", tmp_path / "nowhere")
    with pytest.raises(fence.FenceError, match="keeper"):
        fence.template_path("keeper", env)


# ---------- load_template -----------------------------------------------------

def test_load_template_reads_the_shipped_one(env):
    assert fence.load_template("maintainer", env) == shipped()


def test_load_template_refuses_a_template_that_is_no_fence(env):
    bad = good()
    bad["permissions"]["defaultMode"] = "bypassPermissions"
    bad["sandbox"]["enabled"] = False
    where = _agent(env, "maintainer", folder=True, template=bad)
    with pytest.raises(fence.FenceError) as e:
        fence.load_template("maintainer", env)
    text = str(e.value)
    assert text.startswith(f"{where}: ") and "; " in text and "\n" not in text


def test_load_template_refuses_a_template_with_hooks(env):
    bad = good()
    bad["hooks"] = {"SessionStart": []}
    where = _agent(env, "maintainer", folder=True, template=bad)
    with pytest.raises(fence.FenceError, match="'hooks'") as e:
        fence.load_template("maintainer", env)
    assert str(e.value).startswith(f"{where}: ")


def test_read_refuses_a_file_that_excludes_every_command(env):
    data = fence.render(good(), Path("/w"))
    data["sandbox"]["excludedCommands"] = ["*"]
    where = _plant(env, json.dumps(data))
    with pytest.raises(fence.FenceError, match="excludedCommands") as e:
        fence.read(STORE, env, Path("/w"))
    assert str(e.value).startswith(f"{where}: ")


def test_load_template_refuses_a_template_that_is_not_json(env):
    where = _agent(env, "maintainer", folder=True, template=good())
    where.write_text("nope")
    with pytest.raises(fence.FenceError, match="not JSON"):
        fence.load_template("maintainer", env)


def test_the_shipped_template_names_no_leaf_path():
    """test_leaf_paths lets this file say `.local/share` (uv's folder). It
    must still name no tools leaf: a leaf's path is the host's to work out."""
    text = (install.FILES / "agent" / fence.TEMPLATE).read_text(encoding="utf-8")
    assert ".session/" not in text and ".sessionkit/" not in text
