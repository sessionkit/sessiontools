"""`short_tmp`: the one short folder for paths that hold a socket."""

import os
import shutil
import tempfile

import pytest
from _shorttmp import short_tmp

_real_mkdtemp = tempfile.mkdtemp


@pytest.fixture
def short():
    d = _real_mkdtemp(prefix="stt-", dir=tempfile.gettempdir())
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _fake(short, seen, refuse=()):
    def fake(prefix, dir):
        seen.append(dir)
        if dir in refuse:
            raise PermissionError(dir)
        return _real_mkdtemp(prefix="m", dir=short)

    return fake


def test_refused_tmp_falls_to_gettempdir(monkeypatch, short):
    monkeypatch.delenv("SESSIONTOOLS_TEST_TMUX_DIR", raising=False)
    seen = []
    monkeypatch.setattr(tempfile, "mkdtemp", _fake(short, seen, refuse=("/tmp",)))
    monkeypatch.setattr(tempfile, "gettempdir", lambda: "/gettemp-stand-in")
    monkeypatch.setattr(os, "makedirs", lambda *a, **k: None)
    d = short_tmp("st-x-", tail="s")
    assert seen == ["/tmp", "/gettemp-stand-in"]
    assert os.path.dirname(d) == short


def test_override_is_tried_first_and_made(monkeypatch, short, tmp_path):
    base = str(tmp_path / "missing")
    seen = []
    monkeypatch.setenv("SESSIONTOOLS_TEST_TMUX_DIR", base)
    monkeypatch.setattr(tempfile, "mkdtemp", _fake(short, seen))
    short_tmp("st-x-", tail="s")
    assert seen == [base]
    assert os.path.isdir(base)


def test_too_long_candidate_skipped_and_removed(monkeypatch, tmp_path):
    long = tmp_path / ("x" * 90)
    monkeypatch.setenv("SESSIONTOOLS_TEST_TMUX_DIR", str(long))
    d = short_tmp("st-x-")
    try:
        assert not d.startswith(str(long))
        assert len(os.fsencode(os.path.join(d, "s" * 24))) <= 100
    finally:
        shutil.rmtree(d, ignore_errors=True)
    assert os.listdir(long) == []


def test_tail_counts_toward_the_limit(monkeypatch, short):
    monkeypatch.delenv("SESSIONTOOLS_TEST_TMUX_DIR", raising=False)
    monkeypatch.setattr(tempfile, "mkdtemp", _fake(short, []))
    with pytest.raises(pytest.fail.Exception):
        short_tmp("st-x-", tail="t" * 200)


def test_none_fits_fails(monkeypatch, tmp_path):
    long = tmp_path / ("x" * 90)
    monkeypatch.setenv("SESSIONTOOLS_TEST_TMUX_DIR", str(long))

    def only_long(prefix, dir):
        if dir == str(long):
            return _real_mkdtemp(prefix=prefix, dir=dir)
        raise PermissionError(dir)

    monkeypatch.setattr(tempfile, "mkdtemp", only_long)
    with pytest.raises(pytest.fail.Exception) as e:
        short_tmp("st-x-")
    assert "SESSIONTOOLS_TEST_TMUX_DIR" in str(e.value)
    assert os.listdir(long) == []


def test_a_link_is_measured_where_it_leads(monkeypatch, short):
    """tmux binds the resolved path (macOS's /tmp is /private/tmp): a
    candidate that fits only before its links resolve is passed over."""
    root = os.path.realpath(short)
    far = os.path.join(root, "x" * 40)
    os.mkdir(far)
    link = os.path.join(root, "l")
    os.symlink(far, link)
    near = os.path.join(root, "s")
    os.mkdir(near)
    tail = "t" * (99 - len(os.fsencode(os.path.join(link, "st-x-abcdefgh"))))  # 100 unresolved
    assert tail, root
    monkeypatch.setenv("SESSIONTOOLS_TEST_TMUX_DIR", link)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: near)

    def no_tmp(prefix, dir):
        if dir == "/tmp":
            raise PermissionError(dir)
        return _real_mkdtemp(prefix=prefix, dir=dir)

    monkeypatch.setattr(tempfile, "mkdtemp", no_tmp)
    d = short_tmp("st-x-", tail=tail)
    assert os.path.dirname(d) == near
    assert os.listdir(far) == []
