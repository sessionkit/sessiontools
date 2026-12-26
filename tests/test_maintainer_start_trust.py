"""The starter types `--trust` only for the folder its record should name."""

from __future__ import annotations

import inspect
import json

from test_maintainer_changed import STORE, _trust, env, pager
from test_maintainer_start import _one, seams, world

from sessiontools.maintainer import changed, fence, start

__all__ = ["env", "pager", "seams", "world"]

NOT_YET = "not yet: this start answers Claude's dialog"


def _ask(seams):
    seams.waits = {STORE: ["ask-1"]}


def _edited(world, env, seams, tmp_path, *, trusted):
    other = tmp_path / "elsewhere"
    other.mkdir()
    path = changed.record_path(STORE, env)
    record = json.loads(path.read_text())
    path.write_text(json.dumps({**record, "folder": str(other)}))
    fence.write(STORE, fence.render_checked(fence.load_template("maintainer", env), other), env)
    if trusted:
        _trust(env, other)
    else:
        _trust(env)
    _ask(seams)
    return other


def test_a_trusted_folder_keeps_todays_line(world, env, seams):
    _trust(env, world.folder)
    _ask(seams)
    row = _one(env)
    assert row.verdict == "START" and "--trust" not in row.line and row.trust == "yes"
    assert row.line == start.line(STORE, world.folder, "maintainer", None, [],
                                  fence.path(STORE, env))


def test_an_untrusted_folder_gets_the_flag(world, env, seams):
    _trust(env)
    _ask(seams)
    row = _one(env)
    assert row.verdict == "START" and row.line[:2] == ["start", "--trust"]
    assert row.trust == NOT_YET and seams.trust == [world.folder]


def test_show_holds_the_trust_line_after_start_file(world, env, seams):
    for trusted, want in ((True, "  trust       yes"), (False, f"  trust       {NOT_YET}")):
        _trust(env, *([world.folder] if trusted else []))
        _ask(seams)
        out = start.show(_one(env), env)
        assert out[out.index(next(x for x in out if x.startswith("  start file"))) + 1] == want


def test_an_edited_record_folder_gets_no_flag_and_skips(world, env, seams, tmp_path):
    other = _edited(world, env, seams, tmp_path, trusted=False)
    row = _one(env)
    expected = changed.folder_for(STORE, world.repo, env)
    assert row.verdict == "SKIP" and row.line == [] and row.trust == ""
    assert row.why == (f"{other} is not {expected}, the folder its record should name; "
                       "the starter answers Claude's dialog only there")


def test_an_edited_trusted_folder_keeps_todays_line(world, env, seams, tmp_path):
    _edited(world, env, seams, tmp_path, trusted=True)
    row = _one(env)
    assert row.verdict == "START" and "--trust" not in row.line and row.trust == "yes"


def test_line_with_trust_gains_one_word(env):
    from pathlib import Path
    args = ("foobar", Path("/f"), "maintainer", None, [], Path("/x.json"))
    plain = start.line(*args)
    flagged = start.line(*args, trust=True)
    assert flagged[:2] == ["start", "--trust"] and flagged[0:1] + flagged[2:] == plain
    assert start.line(*args, trust=False) == plain


def test_the_module_never_says_does_not_trust():
    assert "does not trust" not in inspect.getsource(start)
