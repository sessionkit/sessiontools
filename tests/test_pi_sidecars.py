"""Pi seats' sidecars: `sessions`, `find` and `live` read both folders."""

from __future__ import annotations

import json

import pytest

from sessiontools import claude_code as cc
from sessiontools import procs
from sessiontools.procs import Proc

START = "Sun Jun  9 17:00:00 2030"
T0 = procs.parse_ctime(START)
PI_SID = "pi-sess-1"
CL_SID = "cl-sess-1"


def _write(folder, pid, sid, status, updated_ms):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{pid}.json").write_text(json.dumps({
        "sessionId": sid, "pid": pid, "procStart": START, "cwd": "/x",
        "name": "n", "status": status, "updatedAt": updated_ms,
        "startedAt": updated_ms}))


@pytest.fixture
def dirs(tmp_path):
    claude, pi = tmp_path / "claude", tmp_path / "pi"
    env = {cc.SIDECAR_DIR_ENV: str(claude), cc.PI_SIDECAR_DIR_ENV: str(pi),
           "HOME": str(tmp_path / "home")}
    return claude, pi, env


def test_a_pi_sidecar_alone(dirs):
    _claude, pi, env = dirs
    _write(pi, 7, PI_SID, "busy", 1_000_000)
    got = cc.sessions(env)
    assert len(got) == 1
    assert got[0].harness == "pi" and got[0].id == PI_SID and got[0].busy is True


def test_both_folders_newest_first(dirs):
    claude, pi, env = dirs
    _write(claude, 5, CL_SID, "idle", 1_000_000)
    _write(pi, 7, PI_SID, "idle", 2_000_000)
    got = cc.sessions(env)
    assert [(s.id, s.harness) for s in got] == [(PI_SID, "pi"), (CL_SID, "claude-code")]
    _write(claude, 5, CL_SID, "idle", 3_000_000)
    assert [s.id for s in cc.sessions(env)] == [CL_SID, PI_SID]


def test_no_pi_folder_is_the_claude_folder_alone(dirs):
    claude, pi, env = dirs
    _write(claude, 5, CL_SID, "busy", 1_000_000)
    assert not pi.exists()
    got = cc.sessions(env)
    assert [(s.id, s.harness, s.busy) for s in got] == [(CL_SID, "claude-code", True)]


def test_find_and_live(dirs):
    _claude, pi, env = dirs
    _write(pi, 7, PI_SID, "idle", 1_000_000)
    s = cc.find(PI_SID, env)
    assert s is not None and s.harness == "pi"
    table = {7: Proc(7, 1, T0), 1: Proc(1, 0, T0)}
    assert [x.id for x in cc.live(env, procs=table)] == [PI_SID]
    other = {7: Proc(7, 1, T0 + 3600), 1: Proc(1, 0, T0)}
    assert cc.live(env, procs=other) == []
    assert cc.live(env, procs={}) == []


def test_with_no_override_the_folder_is_in_the_state_leaf(tmp_path):
    from sessiontools import settings
    env = {"HOME": str(tmp_path)}
    assert cc.pi_sidecar_dir(env) == settings.state_root(env) / "pi-sidecars"
