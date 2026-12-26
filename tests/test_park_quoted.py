"""A quoted promise is not work chained after the park (park.py).

A separator or a hidden form counts only outside quotes. Each test fails if
the scan goes back to a regex over the raw command: the quoted `;`, `|`,
newline or `>` would split it or read as a redirection.
"""

from __future__ import annotations

import pytest
from test_park_record import PARKED, T0, bash, facts, record, settle

from sessiontools import park


@pytest.mark.parametrize("command, count", [
    ("a; b", 2),
    ("echo 'a; b'", 1),
    ('echo "a | b"', 1),
    ("echo a\\; b", 1),
    ('echo "a\nb"', 1),
    ("echo 'a\nb'", 1),
    ("echo 'a; b", 1),
    ('echo "a; b', 1),
    ("a && b || c | d & e\nf", 6),
    ("a 2>&1 | b", 2),
])
def test_shell_segments_counts_only_unquoted_separators(command, count):
    assert len(park.shell_segments(command)) == count


def test_shell_segments_keeps_the_quoted_text_whole():
    assert park.shell_segments("echo 'a; b' ; ls") == ["echo 'a; b' ", " ls"]


PROMISES = [
    "session park --promise 'review; then merge | maybe'",
    'session park --promise "first line\nit\'s second; a > b"',
    "session park --promise 'a > b and $(x) and `y`'",
]


@pytest.mark.parametrize("command", PROMISES)
def test_a_quoted_promise_is_no_work_after_the_park(command):
    assert park.is_not_work(command)
    assert park.park_tail(command) == command
    assert park.is_not_work(park.park_tail(command))


def test_double_quoted_substitution_still_runs():
    assert not park.is_not_work('session park --promise "$(rm x)"')
    assert not park.is_not_work('session park --promise "`rm x`"')


def test_a_real_chain_after_the_park_is_still_work():
    command = "session park --promise 'x' && git push"
    assert park.park_tail(command) == command
    assert not park.is_not_work(park.park_tail(command))
    assert not park.is_not_work("session park --promise 'x'; git push")


@pytest.mark.parametrize("command", PROMISES)
def test_unparked_is_none_when_the_last_call_is_a_quoted_park(command):
    f = facts(*settle(T0)[:-2], *bash(T0 + 19, "p1", command, took=2))
    assert f.calls["p1"].parks and not f.calls["p1"].work_after_park
    assert park.unparked(record(PARKED, T0 + 8), f) is None


def test_unparked_names_the_real_chain():
    f = facts(*settle(T0)[:-2], *bash(T0 + 19, "p1", "session park --promise 'x' && git push", took=2))
    got = park.unparked(record(PARKED, T0 + 8), f)
    assert got is not None and got.kind == "work"


ID = "1797105362.4491.91746@hub"
PARK = "session park --no-promises"
#: (command, is_no_work). The unquoted `--letter=<ID>` IS a redirection to the
#: shell (it reads a file named by the ID), so it reads as work.
LETTERS = [
    (f"{PARK} --letter '<{ID}>'", True),
    (f'{PARK} --letter "<{ID}>"', True),
    (f"{PARK} --letter=<{ID}>", False),
    (f"session park --promise 'reply to <{ID}> first' --letter '<{ID}>'", True),
    (f"{PARK} --letter {ID}", True),
]


@pytest.mark.parametrize("command, no_work", LETTERS)
def test_a_quoted_letter_id_is_no_work(command, no_work):
    assert park.is_not_work(command) is no_work
    assert park.park_tail(command) == command
    assert park.is_not_work(park.park_tail(command)) is no_work
    f = facts(*settle(T0)[:-2], *bash(T0 + 19, "p1", command, took=2))
    assert f.calls["p1"].parks
    assert (not f.calls["p1"].work_after_park) is no_work
    got = park.unparked(record(PARKED, T0 + 8), f)
    if no_work:
        assert got is None
    else:
        assert got is not None and got.kind == "work"


@pytest.mark.parametrize("command", [
    "session park --no-promises  # that's it\ngit push",
    "session park --no-promises  # that's it\necho hi > f",
    "session park --promise 'x' # don't\ngit push",
])
def test_a_comments_apostrophe_hides_no_work(command):
    """Three rows: bash ends a comment at its newline and runs the next
    line. Fails if the comment's apostrophe opens a quote over the rest."""
    tail = park.park_tail(command)
    assert tail is not None and not park.is_not_work(tail), tail


def test_a_lone_park_with_a_comment_is_no_work():
    """Fails if `#` is not read as a comment: its apostrophe would leave a
    quote open, and an open quote is work."""
    assert park.is_not_work("session park --no-promises  # that's it")


@pytest.mark.parametrize("command", [
    "session park --promise 'x",
    "session park --no-promises\necho 'oops",
])
def test_an_unbalanced_quote_is_work(command):
    """Fails if a quote that never closes reads as no work."""
    assert not park.is_not_work(command)


def test_a_hash_inside_a_word_is_no_comment():
    """Fails if any `#` starts a comment: `a#b; git push` runs git push."""
    assert len(park.shell_segments("echo a#b; git push")) == 2
