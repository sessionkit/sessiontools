"""conftest's `_tmux_sockets_dir`: which folder holds the private tmux sockets."""

import os
import shutil
import tempfile

import pytest
from conftest import _tmux_sockets_dir

_real_mkdtemp = tempfile.mkdtemp


def _fits(d):
    return len(os.path.join(d, "tmux-%d" % os.getuid(), "default").encode()) <= 100


@pytest.fixture
def short(tmp_path):
    """A short writable folder: pytest's tmp_path is too deep for a socket path."""
    d = _real_mkdtemp(prefix="stt-", dir=tempfile.gettempdir())
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _fake_mkdtemp(short, seen, refuse=()):
    """mkdtemp stand-in: records `dir`, refuses some, and hands back a SHORT
    folder (the real one under a deep test path would be over the limit)."""

    def fake(prefix, dir):
        seen.append(dir)
        if dir in refuse:
            raise PermissionError(dir)
        return _real_mkdtemp(prefix="m", dir=short)

    return fake


def test_env_var_wins(monkeypatch, short, tmp_path):
    base = str(tmp_path / "s" / "missing")
    seen = []
    monkeypatch.setenv("SESSIONTOOLS_TEST_TMUX_DIR", base)
    monkeypatch.setattr(tempfile, "mkdtemp", _fake_mkdtemp(short, seen))
    d = _tmux_sockets_dir()
    assert seen == [base]  # asked first, nothing else tried
    assert os.path.isdir(base)  # made when missing
    assert os.path.dirname(d) == short


def test_refused_tmp_falls_to_next(monkeypatch, short):
    monkeypatch.delenv("SESSIONTOOLS_TEST_TMUX_DIR", raising=False)
    seen = []
    monkeypatch.setattr(tempfile, "mkdtemp", _fake_mkdtemp(short, seen, refuse=("/tmp",)))
    monkeypatch.setattr(tempfile, "gettempdir", lambda: "/gettemp-stand-in")
    monkeypatch.setattr(os, "makedirs", lambda *a, **k: None)
    d = _tmux_sockets_dir()
    assert seen == ["/tmp", "/gettemp-stand-in"]
    assert os.path.dirname(d) == short


def test_too_long_candidate_is_passed_over(monkeypatch, tmp_path):
    long = tmp_path / ("x" * 90)
    monkeypatch.setenv("SESSIONTOOLS_TEST_TMUX_DIR", str(long))
    d = _tmux_sockets_dir()
    try:
        assert not d.startswith(str(long))
        assert _fits(d)
    finally:
        shutil.rmtree(d, ignore_errors=True)  # the real folder it made
    assert os.listdir(long) == []  # the folder made there was removed


def test_none_fits_fails_naming_the_variable(monkeypatch, tmp_path):
    long = tmp_path / ("x" * 90)
    monkeypatch.setenv("SESSIONTOOLS_TEST_TMUX_DIR", str(long))

    def refuse(prefix, dir):
        if dir == str(long):
            return _real_mkdtemp(prefix=prefix, dir=dir)
        raise PermissionError(dir)

    monkeypatch.setattr(tempfile, "mkdtemp", refuse)
    with pytest.raises(pytest.fail.Exception) as e:
        _tmux_sockets_dir()
    assert "SESSIONTOOLS_TEST_TMUX_DIR" in str(e.value)
    assert "100" in str(e.value)
