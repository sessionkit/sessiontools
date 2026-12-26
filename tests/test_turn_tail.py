"""park.turn_after_tail reads a transcript from its tail and answers as a
whole read (transcript_facts) would; park.turn_start is the one rule."""
from __future__ import annotations

import io
import json

import pytest

from sessiontools import park, window
from sessiontools.park import TurnStart, transcript_facts, turn_after_tail


def ts(second: int) -> str:
    return f"2026-12-17T00:00:{second:02d}Z"


def at(second: int) -> float:
    return park._when(ts(second))


def rec(**fields) -> str:
    return json.dumps(fields, ensure_ascii=False)


def user(second, text="go", **extra) -> str:
    return rec(type="user", timestamp=ts(second), message={"role": "user", "content": text},
               **extra)


def result(second, call="toolu_1") -> str:
    return rec(type="user", timestamp=ts(second), message={"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": call, "content": "ok"}]})


def assistant(second, text="done") -> str:
    return rec(type="assistant", timestamp=ts(second), message={"role": "assistant", "content": [
        {"type": "text", "text": text}]})


def queued(second, kind="human") -> str:
    return rec(type="attachment", timestamp=ts(second), attachment={
        "type": "queued_command", "prompt": "next", "origin": {"kind": kind}})


TRANSCRIPTS: dict[str, bytes] = {
    "empty": b"",
    "plain": "\n".join([
        user(1, origin={"kind": "human"}), assistant(2), user(3), assistant(4)]).encode() + b"\n",
    "sidechain last": "\n".join([
        user(1, origin={"kind": "human"}), assistant(2),
        user(9, isSidechain=True)]).encode() + b"\n",
    "meta last": "\n".join([
        user(1), assistant(2), user(9, isMeta=True)]).encode() + b"\n",
    "results only last": "\n".join([
        user(1), assistant(2), result(9)]).encode() + b"\n",
    "queued": "\n".join([
        user(1), assistant(2), queued(5, "task-notification"), assistant(6)]).encode() + b"\n",
    "other attachment": "\n".join([
        user(1), assistant(2),
        rec(type="attachment", timestamp=ts(9), attachment={"type": "todo_reminder"})
    ]).encode() + b"\n",
    "no timestamp": "\n".join([
        user(1), assistant(2),
        rec(type="user", message={"role": "user", "content": "late"})]).encode() + b"\n",
    "not json": "\n".join([
        user(1), assistant(2), user(5), "{not json at all", "[1, 2]"]).encode() + b"\n",
    "no final newline": "\n".join([user(1), assistant(2), user(7)]).encode(),
    "non-ascii": "\n".join([
        user(1, "café 日本語 é" * 3), assistant(2, "日本" * 5),
        user(6, "é日本é" * 7, origin={"kind": "human"}), assistant(8, "ééé")]).encode() + b"\n",
}

# transcript_facts' TurnStart list for each transcript, as it was before
# turn_start was pulled out of it.
TURNS: dict[str, list[tuple[int, str]]] = {
    'empty': [],
    'meta last': [(1, 'no origin')],
    'no final newline': [(1, 'no origin'), (7, 'no origin')],
    'no timestamp': [(1, 'no origin')],
    'non-ascii': [(1, 'no origin'), (6, 'human')],
    'not json': [(1, 'no origin'), (5, 'no origin')],
    'other attachment': [(1, 'no origin')],
    'plain': [(1, 'human'), (3, 'no origin')],
    'queued': [(1, 'no origin'), (5, 'queued task-notification')],
    'results only last': [(1, 'no origin')],
    'sidechain last': [(1, 'human')],
}

ATS = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 2.5]


def whole(data: bytes) -> park.Facts:
    return transcript_facts(data.decode("utf-8", errors="replace").splitlines(keepends=True))


@pytest.mark.parametrize("name", sorted(TRANSCRIPTS))
def test_transcript_facts_turns_unchanged(name):
    got = [(t.at, t.origin) for t in whole(TRANSCRIPTS[name]).turns]
    assert got == [(at(s), origin) for s, origin in TURNS[name]]


@pytest.mark.parametrize("chunk", [7, 64, 65536])
@pytest.mark.parametrize("name", sorted(TRANSCRIPTS))
def test_tail_answers_as_a_whole_read(name, chunk):
    data = TRANSCRIPTS[name]
    turns = whole(data).turns
    for second in ATS:
        when = at(0) + second
        want = any(t.at > when for t in turns)
        assert turn_after_tail(io.BytesIO(data), when, chunk) is want, (second, chunk)


def test_non_ascii_straddles_a_seven_byte_block():
    """Blocks are cut from the end: some character in the fixture has a
    block boundary inside it, so the equivalence test covers a split."""
    data = TRANSCRIPTS["non-ascii"]
    text = data.decode()
    pos, split = 0, False
    for char in text:
        width = len(char.encode())
        split |= any((len(data) - p) % 7 == 0 for p in range(pos + 1, pos + width))
        pos += width
    assert split
    assert turn_after_tail(io.BytesIO(data), at(5), 7) is True


@pytest.mark.parametrize("chunk", [1, 7, 64, 65536])
@pytest.mark.parametrize("name", sorted(TRANSCRIPTS))
def test_tail_lines_are_whole_lines_last_first(name, chunk):
    data = TRANSCRIPTS[name]
    got = list(park._tail_lines(io.BytesIO(data), chunk))
    assert got == [line for line in reversed(data.split(b"\n")) if line]


def test_turn_start_rule():
    assert park.turn_start(json.loads(user(3))) == TurnStart(at(3), "no origin")
    assert park.turn_start(json.loads(queued(3, "human"))) == TurnStart(at(3), "queued human")
    assert park.turn_start(json.loads(result(3))) is None
    assert park.turn_start(json.loads(user(3, isMeta=True))) is None
    assert park.turn_start(json.loads(assistant(3))) is None


class Counting(io.BytesIO):
    """A BytesIO that counts the bytes `read` returns."""

    def __init__(self, data: bytes):
        super().__init__(data)
        self.bytes_read = 0

    def read(self, size=-1):
        out = super().read(size)
        self.bytes_read += len(out)
        return out


def old_history(size: int = 4_000_000) -> list[str]:
    lines, total, i = [], 0, 0
    while total < size:
        line = user(1, f"old ask {i} " + "x" * 400) if i % 2 == 0 else assistant(2, "y" * 400)
        lines.append(line)
        total += len(line) + 1
        i += 1
    return lines


def test_long_transcript_turn_after_is_not_read_whole():
    data = ("\n".join(old_history() + [user(30), assistant(31)]) + "\n").encode()
    assert len(data) > 4_000_000
    fh = Counting(data)
    assert turn_after_tail(fh, at(20)) is True
    assert fh.bytes_read < 200_000


def test_long_transcript_turn_before_is_not_read_whole():
    tail = [user(10), assistant(11)] + [result(12, f"toolu_{i}") for i in range(100)]
    data = ("\n".join(old_history() + tail) + "\n").encode()
    assert len(data) > 4_000_000
    fh = Counting(data)
    assert turn_after_tail(fh, at(20)) is False
    assert fh.bytes_read < 200_000


def test_read_turn_after_missing_transcript(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(window, "transcript_path",
                        lambda cwd, sid, env=None: tmp_path / "missing.jsonl")
    assert park.read_turn_after("sid", "/nowhere", 0.0) is None


def test_read_turn_after_reads_the_file(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    path = tmp_path / "t.jsonl"
    path.write_bytes(TRANSCRIPTS["plain"])
    monkeypatch.setattr(window, "transcript_path", lambda cwd, sid, env=None: path)
    assert park.read_turn_after("sid", "/nowhere", at(2)) is True
    assert park.read_turn_after("sid", "/nowhere", at(3)) is False


def test_a_long_line_is_joined_once_not_block_by_block():
    """One 4 MB line read back in 1 KB blocks: a reader that copies the
    pending line at every block moves about 8 GB and takes seconds; one
    that keeps the pieces and joins once takes milliseconds."""
    import time
    long = b'{"type": "user", "x": "' + b"y" * 4_000_000 + b'"}'
    data = user(1).encode() + b"\n" + long + b"\n" + user(3).encode() + b"\n"
    started = time.perf_counter()
    got = list(park._tail_lines(io.BytesIO(data), 1024))
    took = time.perf_counter() - started
    assert got == [user(3).encode(), long, user(1).encode()]
    assert took < 0.5, took
