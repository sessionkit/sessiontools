"""`session settings --json` carries the session's name.

mouth reads `session settings --json SID mouth` once per line already; the
name rides in that one run, so a spoken line is labelled with the session
that spoke it without a second `session get` run.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sessiontools import cli

SID = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("SESSIONS_DIR", str(tmp_path / "sessions"))
    monkeypatch.setenv("SESSION_SIDECAR_DIR", str(tmp_path / "sidecars"))
    (tmp_path / "sessions" / SID).mkdir(parents=True)
    (tmp_path / "sidecars").mkdir()
    return tmp_path


def _sidecar(root: Path, **fields) -> None:
    data = {"sessionId": SID, "status": "idle", "updatedAt": 1797000000000, "pid": 4242}
    data.update(fields)
    (root / "sidecars" / "4242.json").write_text(json.dumps(data))


def _name(capsys) -> object:
    assert cli.main(["settings", SID, "session", "--json"]) == 0
    return json.loads(capsys.readouterr().out)["name"]


def test_the_name_is_the_sessions_rename(home, capsys):
    _sidecar(home, name="SessionKit-MAC", agent="claude")
    assert _name(capsys) == "SessionKit-MAC"


def test_an_unrenamed_session_is_named_after_its_agent(home, capsys):
    _sidecar(home, agent="theodore")
    assert _name(capsys) == "theodore"


def test_a_session_with_neither_has_no_name(home, capsys):
    _sidecar(home)
    assert _name(capsys) is None


def test_a_session_no_sidecar_names_has_no_name(home, capsys):
    assert _name(capsys) is None
