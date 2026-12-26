"""`session maintainer folder-trust STORE`: exit and stdout, whole.

Rig of test_maintainer_changed: a store turned on with `changed.main`,
`_trust` for Claude's yes. HOME and the state dir are under tmp_path.
"""

from __future__ import annotations

import test_maintainer_changed as base
from test_maintainer_changed import STORE, _agent, _repo, _trust, env, pager

from sessiontools.maintainer import changed, folder_trust
from sessiontools.maintainer import cli as mcli

__all__ = ["env", "pager"]  # fixtures, imported so pytest finds them here


def _on(tmp_path, env):
    repo = _repo(tmp_path, env)
    _agent(env)
    folder = changed.folder_for(STORE, repo, env)
    _trust(env, repo, folder)
    assert changed.main([STORE, "on", "--repo", str(repo)], env) == 0
    assert (folder / ".git").is_dir()                    # a clone, not a worktree
    return folder


def _edit(env, **kw):
    path = changed.record_path(STORE, env)
    rec = changed.read_record(STORE, env)
    rec.update(kw)
    path.write_text(base.json.dumps(rec))


def _run(env, capsys, argv=None):
    capsys.readouterr()
    code = folder_trust.main(argv or [STORE], env)
    return code, capsys.readouterr().out


def test_trusted_is_yes(tmp_path, env, pager, capsys):
    folder = _on(tmp_path, env)
    _trust(env, folder)
    assert _run(env, capsys) == (0, "yes\n")


def test_untrusted_is_not_yet(tmp_path, env, pager, capsys):
    _on(tmp_path, env)
    _trust(env)
    assert _run(env, capsys) == (1, "not yet: the next start answers the dialog\n")


def test_another_folder_untrusted_is_no(tmp_path, env, pager, capsys):
    folder = _on(tmp_path, env)
    other = tmp_path / "other"
    other.mkdir()
    _edit(env, folder=str(other))
    _trust(env)
    assert _run(env, capsys) == (
        1, f"no: {other} is not {folder}, so no start answers its dialog\n")


def test_another_folder_trusted_is_yes(tmp_path, env, pager, capsys):
    _on(tmp_path, env)
    other = tmp_path / "other"
    other.mkdir()
    _edit(env, folder=str(other))
    _trust(env, other)
    assert _run(env, capsys) == (0, "yes\n")


def test_never_on_is_no_record(tmp_path, env, capsys):
    assert _run(env, capsys) == (2, f"{STORE}: no record here: its maintainer is not on\n")


def test_a_record_not_json_cannot_be_read(tmp_path, env, pager, capsys):
    _on(tmp_path, env)
    changed.record_path(STORE, env).write_text("{nope")
    code, out = _run(env, capsys)
    assert code == 2
    assert out.startswith(f"{STORE}: its record cannot be read (not JSON: ") and out.endswith(")\n")


def test_a_removed_folder_is_not_there(tmp_path, env, pager, capsys):
    folder = _on(tmp_path, env)
    other = tmp_path / "gone"
    _edit(env, folder=str(other))
    assert _run(env, capsys) == (2, f"{STORE}: its folder {other} is not there\n")
    assert folder != other


def test_the_group_reaches_it(tmp_path, env, pager, capsys):
    folder = _on(tmp_path, env)
    _trust(env, folder)
    capsys.readouterr()
    assert mcli.main(["folder-trust", STORE], env) == 0
    assert capsys.readouterr().out == "yes\n"
