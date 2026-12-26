"""The maintainer's agent file, as it ships, and what ships names no home.

The file is read where the package keeps it (`maintainer/files/agent/`);
nothing here reads the live agent folders.
"""

from __future__ import annotations

from pathlib import Path

import sessiontools
from sessiontools import settings
from sessiontools.maintainer import install, wake
from sessiontools.start import agentfile, vendor

FILE = install.FILES / "agent" / "maintainer.md"


def _front() -> tuple[dict, str]:
    return agentfile.parse_agent_markdown(FILE.read_text(encoding="utf-8"))


def test_the_file_parses():
    front, body = _front()
    assert front["name"] == "maintainer" and body.strip()


def test_its_claude_block_names_no_plugin_and_no_setting_sources():
    claude = _front()[0]["claude"]
    assert not any("plugin" in key for key in claude)
    assert claude["setting-sources"] == ""


def test_its_empty_setting_sources_reach_the_launch_line():
    args = vendor.render_vendor_args("claude", _front()[0]["claude"])
    at = args.index("--setting-sources")
    assert args[at + 1] == ""


def test_it_is_dontask_and_never_bypass():
    front = _front()[0]
    assert front["permissionMode"] == "dontAsk"
    assert front["claude"]["permission-mode"] == "dontAsk"

    def values(node):
        if isinstance(node, dict):
            for v in node.values():
                yield from values(v)
        elif isinstance(node, list):
            for v in node:
                yield from values(v)
        else:
            yield node
    # The description is prose and says "never bypass"; every setting is read.
    settings_only = {k: v for k, v in front.items() if k != "description"}
    assert not [v for v in values(settings_only) if "bypass" in str(v)]


def test_its_body_names_the_three_exits_and_how_to_ask_for_power():
    body = _front()[1]
    for exit_ in ("`atom`", "`message list`", "`message mark`", "`session park`"):
        assert exit_ in body, exit_
    assert "Power wanted" in body


def test_its_start_is_keyed_with_the_two_generators_and_nothing_else():
    start = agentfile.parse_start(_front()[0]["start"])
    assert start.keyed is True
    assert start.context.system_prompt == ["launch-info", "session maintainer wake"]
    assert start.context.initial == []


def test_its_start_trusts_and_its_comment_names_the_5_4_s_it_costs():
    assert agentfile.parse_start(_front()[0]["start"]).trust is True
    text = FILE.read_text(encoding="utf-8")
    block = text[text.index("\nstart:"):text.index("\n---", text.index("\nstart:"))]
    assert "5.4 s" in block


def test_its_settings_hold_the_four_times_and_the_model():
    found = settings.agent_settings("maintainer", file=FILE)
    assert found is not None
    path, expanded = found
    assert path == FILE
    session = expanded["session"]
    for block, key in wake.KEYS:
        value = session[block][key]
        assert isinstance(value, int) and not isinstance(value, bool) and value > 0, (block, key)
    assert isinstance(session["maintainer"]["model"], str) and session["maintainer"]["model"]


def test_its_body_closes_an_ask_and_parks():
    body = _front()[1]
    assert "atom new status done --parent" in body
    assert "session park" in body


def test_its_settings_end_the_seat_at_its_park_and_say_the_150k_line():
    session = settings.agent_settings("maintainer", file=FILE)[1]["session"]
    assert session["idle"]["park_close"] is True
    soft = session["settle"]["soft"]
    assert soft["at"] == 150000
    assert "every" not in soft                   # said on each batch from 150K
    assert "{at}" in soft["say"] and "{used}" in soft["say"]
    assert "park" in soft["say"]


def test_its_body_sends_a_review_ask_with_define_a_design_and_a_patch():
    """The chain probe's stall 1: a design
    came with only its Askee, and its reviewer waited for an ask."""
    body = " ".join(_front()[1].split())
    assert "When define, a design or the code is done" in body
    assert "A design too: its own Askee is not a review ask" in body


def test_its_body_has_every_review_ask_state_what_a_fault_is():
    """The chain probe's stall 2: fresh
    readers refined twice on a tiny job until the ask stated the line."""
    body = " ".join(_front()[1].split())
    assert "Every review ask says what a fault is" in body
    assert "breaks the ask or the design, or is unsafe" in body
    assert "The rest is a note" in body


def test_its_body_parks_at_the_end_of_every_stage():
    body = _front()[1]
    assert body.count("## At the end of every stage") == 1
    assert "When no ask is open" not in body
    assert "Never two stages of one ask" in body


def test_its_body_names_scratch_as_the_place_for_a_seats_own_files():
    body = _front()[1]
    assert "`.scratch/`" in body
    assert "never at its root" in body


# ---------- what ships names no home ------------------------------------------

HOMES = ("/Users/", "/home/")


def homes(root: Path) -> list[str]:
    """Each file under ROOT, not Python source or bytecode and not in a
    `__pycache__`, that reads as UTF-8 and names a home folder."""
    out = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix in (".py", ".pyc"):
            continue
        if "__pycache__" in path.relative_to(root).parts:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if any(h in text for h in HOMES):
            out.append(str(path))
    return out


def test_what_ships_names_no_home():
    assert (install.FILES / "agent" / "fence.json").is_file()  # read by the walk below
    assert homes(Path(sessiontools.__file__).parent) == []


def test_homes_finds_a_planted_md_and_not_a_py(tmp_path):
    (tmp_path / "a" / "__pycache__").mkdir(parents=True)
    md = tmp_path / "a" / "agent.md"
    md.write_text("plugin: /Users/alice/plugins/pager\n")
    other = tmp_path / "linux.txt"
    other.write_text("dir: /home/bob/x\n")
    (tmp_path / "a" / "code.py").write_text("P = '/Users/alice/x'\n")
    (tmp_path / "a" / "__pycache__" / "notes.md").write_text("/Users/alice\n")
    (tmp_path / "blob.bin").write_bytes(b"\xff\xfe/Users/alice")
    (tmp_path / "clean.md").write_text("nothing here\n")
    assert homes(tmp_path) == sorted([str(md), str(other)])
