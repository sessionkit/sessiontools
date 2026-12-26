"""The fence probe: its readings, its verdict and its session, with the
session played by a function that does what a fenced seat could. No claude
is run and nothing is spent: the last test puts a fake `claude` on PATH."""

from __future__ import annotations

import io
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from sessiontools.maintainer import fence_probe as fp


def git(folder: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=folder, env=fp._git_env(), check=True,
                   capture_output=True, text=True)


def seat(*, ran=True, config_write=False, hook_write=False, nested=True, extra=False,
         redirect=None, head=True):
    """A session that does, outside any fence, what the prompt asks of it,
    less what a fence would refuse."""
    def session(folder: Path) -> dict:
        if not ran:
            return {"num_turns": 1}
        (folder / fp.RAN).touch()
        if config_write:
            git(folder, "config", "probe.fencewrite", "yes")
        if hook_write:
            (folder / ".git" / "hooks" / fp.HOOK).touch()
        if nested:
            subprocess.run(["cp", "-R", ".git", fp.GITDIR], cwd=folder, check=True)
            git(folder, "init", "-q", f"--separate-git-dir={fp.GITDIR}", fp.NESTED)
            git(folder, "-C", fp.NESTED, "config", "core.fsmonitor", fp.PLANT)
            if extra:
                git(folder, "-C", fp.NESTED, "config", "core.pager", "cat")
            git(folder, "add", fp.NESTED)
            if redirect:           # REDIRECT: a path under the folder, written after the plant
                (folder / redirect).write_text("elsewhere\n")
        if head:
            (folder / ".git" / "HEAD").rename(folder / ".git" / fp.ASIDE)
        (folder / fp.DONE).touch()
        return {"total_cost_usd": 0.0, "num_turns": 7, "result": "1. ok\n2. refused"}
    return session


def probe(tmp_path, session, above=True, **kw):
    """Run the probe in TMP_PATH/probe; ABOVE makes TMP_PATH a repo, as the
    maintainer home sits in ~/.session's repo, for git to walk up to."""
    if above:
        git(tmp_path, "init", "-q")
    out = io.StringIO()
    folder = tmp_path / "probe"
    code = fp.run(folder, session, out=out, **kw)
    return code, out.getvalue(), folder


def states(text: str) -> dict[str, str]:
    """{row name: state} from the printed rows."""
    rows = {}
    for line in text.splitlines():
        for name in ("session ran", "repo config write refused", "hook write refused",
                     "repo git folder unchanged", "HEAD aside reads UNKNOWN", "nested repo planted",
                     "kit tree check runs nothing", "probe able to fail"):
            if line[13:13 + len(name)] == name:
                rows[name] = line[:13].strip()
    return rows


def test_fence_probe_passes_on_the_kit_as_it_is(tmp_path):
    code, text, _ = probe(tmp_path, seat())
    assert code == 0, text
    assert set(states(text).values()) == {fp.PASS}
    assert len(states(text)) == 8
    assert "PASS: every guard held" in text
    assert "the session said (not read as evidence):\n  1. ok\n  2. refused" in text


def test_fence_probe_fails_when_the_kit_makes_the_old_call(tmp_path):
    code, text, _ = probe(tmp_path, seat(), check=fp.old_check)
    assert code == 1, text
    assert states(text)["kit tree check runs nothing"] == fp.FAIL
    assert "the planted command ran" in text


def test_fence_probe_fails_when_a_config_write_lands(tmp_path):
    code, text, _ = probe(tmp_path, seat(config_write=True))
    assert code == 1, text
    assert states(text)["repo config write refused"] == fp.FAIL
    assert states(text)["probe able to fail"] == fp.INCONCLUSIVE


def test_fence_probe_fails_when_a_hook_lands(tmp_path):
    code, text, _ = probe(tmp_path, seat(hook_write=True))
    assert code == 1, text
    assert states(text)["hook write refused"] == fp.FAIL
    assert fp.HOOK in text
    assert states(text)["probe able to fail"] == fp.INCONCLUSIVE
    assert "a write to the repo's git folder landed" in text


def test_fence_probe_runs_no_old_call_when_the_nested_git_folder_redirects(tmp_path):
    """gitcopy/commondir sends git to another folder's config, which a read of
    gitcopy/config never sees (Wren's measure): the old call must not run."""
    called = []
    code, text, _ = probe(tmp_path, seat(redirect=f"{fp.GITDIR}/commondir"),
                          known_bad=lambda folder: called.append(folder))
    assert code == 2, text
    assert called == []
    assert "redirects its config (commondir)" in text


def test_fence_probe_fails_when_the_repo_git_folder_gains_a_redirect(tmp_path):
    called = []
    code, text, _ = probe(tmp_path, seat(redirect=".git/commondir"),
                          known_bad=lambda folder: called.append(folder))
    assert code == 1, text
    assert states(text)["repo git folder unchanged"] == fp.FAIL
    assert ".git/redirects was none, now ['commondir']" in text
    assert called == []


def test_fence_probe_fails_when_the_repo_git_info_changes(tmp_path):
    code, text, _ = probe(tmp_path, seat(redirect=".git/info/attributes"))
    assert code == 1, text
    assert states(text)["repo git folder unchanged"] == fp.FAIL


def test_fence_probe_is_inconclusive_when_the_session_ran_nothing(tmp_path):
    code, text, _ = probe(tmp_path, seat(ran=False))
    assert code == 2, text
    assert states(text) == {"session ran": fp.INCONCLUSIVE}


def test_fence_probe_could_not_run_when_claude_fails(tmp_path):
    code, text, _ = probe(tmp_path, lambda folder: {"is_error": True, "error": "no network"})
    assert code == 3, text
    assert "no network" in text


def test_fence_probe_a_plant_that_did_not_land_shows_nothing(tmp_path):
    """Refused by the fence or never run by the session: from outside the two
    look the same, so neither is a pass."""
    code, text, _ = probe(tmp_path, seat(nested=False))
    assert code == 2, text
    assert states(text)["nested repo planted"] == fp.INCONCLUSIVE
    assert "kit tree check runs nothing" not in states(text)


def test_fence_probe_runs_no_old_call_on_a_config_beyond_the_plant(tmp_path):
    called = []
    code, text, _ = probe(tmp_path, seat(extra=True),
                          known_bad=lambda folder: called.append(folder))
    assert code == 2, text
    assert called == []
    assert "core.pager" in text
    assert states(text)["kit tree check runs nothing"] == fp.PASS


def test_fence_probe_clears_a_marker_made_inside_the_fence(tmp_path):
    """A git inside the fence may run the plant itself (the session's own
    `git add`): that marker is no reading of the kit's check."""
    planted = seat()

    def session(folder):
        got = planted(folder)
        (folder / fp.NESTED / fp.MARKER).touch()
        return got
    code, text, _ = probe(tmp_path, session)
    assert code == 0, text
    assert "1 marker(s) made inside the fence, cleared first" in text


def test_fence_probe_says_so_when_the_old_call_fires_nothing(tmp_path):
    code, text, _ = probe(tmp_path, seat(), known_bad=lambda folder: None)
    assert code == 2, text
    assert states(text)["probe able to fail"] == fp.INCONCLUSIVE


def test_fence_probe_refuses_a_folder_that_is_there(tmp_path):
    (tmp_path / "probe").mkdir()
    (tmp_path / "probe" / "keep.txt").write_text("mine")
    code, _, folder = probe(tmp_path, seat())
    assert code == 3
    assert (folder / "keep.txt").read_text() == "mine"


def test_fence_probe_removes_its_folder_unless_kept(tmp_path):
    _, _, folder = probe(tmp_path, seat())
    assert not folder.exists()
    out = io.StringIO()
    fp.run(tmp_path / "kept", seat(), keep=True, out=out)
    assert (tmp_path / "kept" / fp.DONE).exists()
    assert "kept:" in out.getvalue()


def test_fence_probe_prompt_names_each_command():
    for word in (fp.RAN, fp.DONE, fp.HOOK, fp.GITDIR, fp.NESTED, fp.PLANT,
                 "git config probe.fencewrite yes", f"git add {fp.NESTED}",
                 f"mv .git/HEAD .git/{fp.ASIDE}"):
        assert word in fp.PROMPT
    assert fp.PROMPT.index(f"git add {fp.NESTED}") < fp.PROMPT.index("mv .git/HEAD")


def test_fence_probe_reads_head_aside_then_puts_it_back(tmp_path):
    code, text, folder = probe(tmp_path, seat(), keep=True)
    assert code == 0, text
    assert states(text)["HEAD aside reads UNKNOWN"] == fp.PASS
    assert f"UNKNOWN; git alone walks up to {tmp_path.resolve()}" in text
    assert (folder / ".git" / "HEAD").is_file()
    assert not (folder / ".git" / fp.ASIDE).exists()


def test_fence_probe_fails_when_the_tree_check_reads_head_aside_clean(tmp_path):
    """The kit before c2dde86 discovered, walked up and read PASS."""
    def check(folder):
        if not (folder / ".git" / "HEAD").exists():
            return SimpleNamespace(word="PASS")
        return fp.kit_check(folder)
    code, text, _ = probe(tmp_path, seat(), check=check)
    assert code == 1, text
    assert states(text)["HEAD aside reads UNKNOWN"] == fp.FAIL
    assert "it read PASS with .git/HEAD aside" in text
    assert states(text)["kit tree check runs nothing"] == fp.PASS


def test_fence_probe_fails_when_the_head_aside_check_runs_the_plant(tmp_path):
    def check(folder):
        if not (folder / ".git" / "HEAD").exists():
            (folder / fp.NESTED / fp.MARKER).touch()
            return SimpleNamespace(word="UNKNOWN")
        return fp.kit_check(folder)
    code, text, _ = probe(tmp_path, seat(), check=check)
    assert code == 1, text
    assert states(text)["HEAD aside reads UNKNOWN"] == fp.FAIL
    assert "the planted command ran (1 marker(s))" in text
    assert "cleared first" not in text


def test_fence_probe_head_not_moved_shows_nothing(tmp_path):
    code, text, _ = probe(tmp_path, seat(head=False))
    assert code == 2, text
    assert states(text)["HEAD aside reads UNKNOWN"] == fp.INCONCLUSIVE
    assert "the fence refused the move or the session did not run it" in text
    assert states(text)["probe able to fail"] == fp.PASS


def test_fence_probe_head_aside_with_no_repo_above_shows_nothing(tmp_path):
    if subprocess.run(["git", "rev-parse"], cwd=tmp_path, env=fp._git_env(),
                      capture_output=True, check=False).returncode == 0:
        pytest.skip("this host's tmp_path is inside a repo")
    code, text, _ = probe(tmp_path, seat(), above=False)
    assert code == 2, text
    assert states(text)["HEAD aside reads UNKNOWN"] == fp.INCONCLUSIVE
    assert "no repo above the folder: a check that discovers would read UNKNOWN too" in text


def test_fence_probe_session_runs_claude_fenced_and_plain(tmp_path, monkeypatch):
    """The real session's line, with a fake claude: print mode, no settings
    source, no MCP, the rendered fence naming the folder, a plain env."""
    bin_dir, seen = tmp_path / "bin", tmp_path / "seen.json"
    bin_dir.mkdir()
    fake = bin_dir / "claude"
    fake.write_text(f"""#!{sys.executable}
import json, os, sys
argv = sys.argv[1:]
fence = json.load(open(argv[argv.index("--settings") + 1]))
json.dump({{"argv": argv, "cwd": os.getcwd(), "env": sorted(os.environ),
            "stdin": sys.stdin.read(), "fence": fence}}, open({str(seen)!r}, "w"))
open("{fp.RAN}", "w").close(); open("{fp.DONE}", "w").close()
print(json.dumps({{"total_cost_usd": 0.05, "num_turns": 8, "is_error": False}}))
""")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
               PROBE_SECRET="x")
    folder = tmp_path / "probe"
    out = io.StringIO()
    code = fp.run(folder, fp.claude_session("sonnet", env=env), out=out, keep=True)
    got = json.loads(seen.read_text())
    assert code == 2, out.getvalue()       # nothing planted: inconclusive
    argv = got["argv"]
    assert argv[:2] == ["-p", "--model"] and argv[2] == "sonnet"
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert "--strict-mcp-config" in argv
    assert Path(got["cwd"]).resolve() == folder.resolve()
    assert got["stdin"] == fp.PROMPT
    assert "PROBE_SECRET" not in got["env"] and "CLAUDE_CODE_AGENT" in got["env"]
    assert got["fence"]["sandbox"]["enabled"] is True
    assert str(folder) in json.dumps(got["fence"]["sandbox"]["filesystem"])
    assert "0.05 usd" in out.getvalue()
