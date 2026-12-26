"""One short writable folder for tests whose paths hold a unix socket."""

import os
import tempfile

import pytest


def short_tmp(prefix: str, tail: str = "s" * 24) -> str:
    """A fresh folder whose `<d>/<tail>` is at most 100 bytes (sun_path),
    measured as given and where `d`'s links lead, the longer: tmux binds
    the resolved path, a test's own socket the path as given.

    Tries $SESSIONTOOLS_TEST_TMUX_DIR (made if missing), then /tmp, then
    tempfile.gettempdir(); a candidate that raises OSError is passed over."""
    candidates = []
    override = os.environ.get("SESSIONTOOLS_TEST_TMUX_DIR")
    if override:
        candidates.append(override)
    candidates += ["/tmp", tempfile.gettempdir()]
    for base in candidates:
        try:
            os.makedirs(base, exist_ok=True)
            d = tempfile.mkdtemp(prefix=prefix, dir=base)
        except OSError:
            continue
        longest = max(d, os.path.realpath(d), key=lambda p: len(os.fsencode(p)))
        if len(os.fsencode(os.path.join(longest, tail))) <= 100:
            return d
        try:
            os.rmdir(d)
        except OSError:
            pass
    pytest.fail(
        "no tmux socket folder fits the 100-byte limit: set SESSIONTOOLS_TEST_TMUX_DIR to a short writable folder"
    )
