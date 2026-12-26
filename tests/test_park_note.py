"""`session park` tells the store once about an unclean park, or asks untaken (park.py).

Fake seats in a temp tree, as test_park_close.py. The pager and the atom are
seams that record their calls; nothing runs `pager` or `atom`.
"""

from __future__ import annotations

import json

import pytest
from test_park_close import Pager, data, layer
from test_park_verb import PARK_AT, SID, Home

from sessiontools import claude_code, park

LONG = "lean-hire /Users/sam/.session/agent/home/worker/sessiontools-fresh-s3 '<1@x>'"


@pytest.fixture
def home(tmp_path) -> Home:
    return Home(tmp_path)


class Atom:
    """Records each (args, stdin); answers `waiting` and `new` from a table."""

    def __init__(self, asks=(), new=(0, "N-1\n", ""), waiting=None):
        self.calls: list[tuple[list[str], str | None]] = []
        self.asks = list(asks)
        self.new = new
        self.waiting = waiting

    def __call__(self, args, stdin, env):
        self.calls.append((list(args), stdin))
        if args[:3] == ["store", "maintainer", "waiting"]:
            if self.waiting is not None:
                return self.waiting
            return 0, json.dumps([{"store": args[3], "asks": self.asks}]), ""
        return self.new

    @property
    def news(self) -> list[dict]:
        return [json.loads(s) for a, s in self.calls if a[0] == "new"]


def seat(h: Home, key: bool = True, name: str = "foobar+maintainer") -> None:
    doc: dict = {"seat": name}
    if key:
        doc["idle"] = {"park_close": True}
    layer(h, doc)


def go(h: Home, capsys, pager, atom, *argv, now=PARK_AT):
    h.transcript(SID)
    code = park.main(list(argv) or ["--no-promises"], env=h.env, rows=lambda: h.rows,
                     table=lambda: h.table, now=now,
                     listeners=lambda: claude_code.DEFAULT_LISTENERS,
                     own_pid=999_999, pager=pager, atom=atom)
    return code, capsys.readouterr().out


def note(out: str) -> list[str]:
    return [ln for ln in out.splitlines() if ln.startswith("note")]


def untracked(h: Home, *names: str) -> None:
    for n in names:
        (h.task / "worktree" / n).write_text("x")


def test_untracked_file_sends_one_note(home, capsys):
    seat(home)
    untracked(home, "F.txt")
    pager, atom = Pager(), Atom()
    _, out = go(home, capsys, pager, atom)
    new = [a for a, _ in atom.calls if a[0] == "new"]
    assert new == [["new", "--send", "--file", "-", "--to", "foobar"]]
    doc = atom.news[0]
    assert doc["type"] == "note" and doc["title"] == "Parked unclean: tree FAIL"
    assert "F.txt" in doc["body"] and doc["body"].startswith("foobar+maintainer (5e1f0c2a) parked at ")
    assert doc["park"] == SID
    assert pager.calls == []
    assert [a for a, _ in atom.calls if a[:2] == ["store", "maintainer"]] == []   # unclean: asks not read
    assert note(out) == ["note      sent  to foobar: Parked unclean: tree FAIL"]
    assert data(home)["note_digest"]


def test_five_files_all_named(home, capsys):
    seat(home)
    names = [f"F{i}.txt" for i in range(5)]
    untracked(home, *names)
    atom = Atom()
    go(home, capsys, Pager(), atom)
    body = atom.news[0]["body"]
    assert all(n in body for n in names) and "more" not in body


def test_same_park_again_tells_nothing(home, capsys):
    seat(home)
    untracked(home, "F.txt")
    atom = Atom()
    go(home, capsys, Pager(), atom)
    _, out = go(home, capsys, Pager(), atom, now=PARK_AT + 60)
    assert len(atom.news) == 1
    assert note(out) == ["note      told  already"]


def test_tool_shell_command_whole(home, capsys):
    seat(home)
    home.shell(LONG)
    atom = Atom()
    go(home, capsys, Pager(), atom)
    assert atom.news[0]["title"] == "Parked unclean: work FAIL"
    assert LONG in atom.news[0]["body"]


def test_clean_with_asks_sleeps_and_tells(home, capsys):
    seat(home)
    pager, atom = Pager(), Atom(asks=["<a@x>", "b@x"])
    _, out = go(home, capsys, pager, atom)
    assert len(pager.calls) == 1
    assert len(atom.news) == 1
    assert atom.news[0]["title"] == "Parked with 2 asks untaken"
    assert atom.news[0]["park"] == SID
    assert "untaken <a@x>" in atom.news[0]["body"] and "untaken <b@x>" in atom.news[0]["body"]
    assert note(out)[0].startswith("note      sent  to foobar: Parked with 2 asks")
    waiting = [a for a, _ in atom.calls if a[:2] == ["store", "maintainer"]]
    assert waiting == [["store", "maintainer", "waiting", "foobar", "--format", "json", "--dry-run"]]
    go(home, capsys, pager, atom, now=PARK_AT + 60)
    assert len(atom.news) == 1


def test_clean_no_asks_says_nothing(home, capsys):
    seat(home)
    atom = Atom(asks=[])
    _, out = go(home, capsys, Pager(), atom)
    assert atom.news == [] and note(out) == []
    assert data(home)["note_digest"] is None


def test_different_file_tells_again(home, capsys):
    seat(home)
    atom = Atom()
    untracked(home, "F.txt")
    go(home, capsys, Pager(), atom)
    untracked(home, "G.txt")
    go(home, capsys, Pager(), atom, now=PARK_AT + 60)
    assert len(atom.news) == 2


def test_a_clean_park_between_forgets_so_the_same_file_is_told_again(home, capsys):
    seat(home)
    atom = Atom()
    untracked(home, "F.txt")
    go(home, capsys, Pager(), atom)
    (home.task / "worktree" / "F.txt").unlink()
    go(home, capsys, Pager(), atom, now=PARK_AT + 60)
    assert data(home)["note_digest"] is None and len(atom.news) == 1
    untracked(home, "F.txt")
    go(home, capsys, Pager(), atom, now=PARK_AT + 400)
    assert len(atom.news) == 2


def test_new_refused(home, capsys):
    seat(home)
    untracked(home, "F.txt")
    atom = Atom(new=(2, "", "atom: address: none\natom: error: refused: x\n\n"))
    _, out = go(home, capsys, Pager(), atom)
    assert note(out) == ["note      fail  not sent: atom: error: refused: x"]
    assert data(home)["note_digest"] is None
    go(home, capsys, Pager(), atom, now=PARK_AT + 60)
    assert len(atom.news) == 2


def test_new_fails_and_says_nothing(home, capsys):
    seat(home)
    untracked(home, "F.txt")
    _, out = go(home, capsys, Pager(), Atom(new=(3, "", "")))
    assert note(out) == ["note      fail  not sent: exit 3"]


def test_a_second_read_that_raises_never_stops_the_park(home, capsys, monkeypatch):
    seat(home)
    untracked(home, *[f"F{i}.txt" for i in range(5)])
    real = park.check_tree

    def once(cwd, git=None, whole=False):
        if whole:
            raise RuntimeError("no second read")
        return real(cwd, git)
    monkeypatch.setattr(park, "check_tree", once)
    atom = Atom()
    code, out = go(home, capsys, Pager(), atom)
    assert code == park.EXIT_NOT_CLEAN and data(home)["note_digest"]
    body = atom.news[0]["body"]
    assert "tree FAIL: " in body and "+2 more" in body     # the check's own line, cut
    assert note(out) == ["note      sent  to foobar: Parked unclean: tree FAIL"]


def test_waiting_refused(home, capsys):
    seat(home)
    atom = Atom(waiting=(2, "", "boom"))
    _, out = go(home, capsys, Pager(), atom)
    assert note(out)[0].startswith("note      fail  not read:")
    assert atom.news == []


def test_key_off_no_atom(home, capsys):
    seat(home, key=False)
    untracked(home, "F.txt")
    atom = Atom()
    _, out = go(home, capsys, Pager(), atom)
    assert atom.calls == [] and note(out) == []
    assert data(home)["note_digest"] is None


def test_seat_without_store_no_atom(home, capsys):
    seat(home, name="doctor")
    untracked(home, "F.txt")
    atom = Atom()
    _, out = go(home, capsys, Pager(), atom)
    assert atom.calls == [] and note(out) == []
    assert data(home)["note_digest"] is None


def test_parse_note_digest(home, capsys):
    seat(home)
    go(home, capsys, Pager(), Atom())
    doc = data(home)
    del doc["note_digest"]
    rec, why = park.parse(json.dumps(doc), SID)
    assert rec is not None and rec.note_digest is None, why
    doc["note_digest"] = 5
    rec, why = park.parse(json.dumps(doc), SID)
    assert rec is None and why == "note_digest is not text"


def test_json_carries_note(home, capsys):
    seat(home)
    untracked(home, "F.txt")
    _, out = go(home, capsys, Pager(), Atom(), "--no-promises", "--json")
    assert json.loads(out)["note"] == "note      sent  to foobar: Parked unclean: tree FAIL"
    seat(home, key=False)
    _, out = go(home, capsys, Pager(), Atom(), "--no-promises", "--json")
    assert json.loads(out)["note"] is None


def test_text_and_porcelain_whole():
    words = ["lean-hire", "x" * 60]
    assert claude_code._text(words) == " ".join(words)[:claude_code.WHY_WIDTH]
    assert claude_code._text(words, whole=True) == " ".join(words)
    from subprocess import CompletedProcess

    from sessiontools import reap

    def git(args, cwd):
        return CompletedProcess(args, 0, "".join(f"?? f{i}\n" for i in range(5)), "")
    cut = reap._porcelain("store", [], reap.Path("."), git)
    assert "+2 more" in cut.detail and "f3" not in cut.detail
    full = reap._porcelain("store", [], reap.Path("."), git, whole=True)
    assert "f4" in full.detail and "more" not in full.detail


def _answer(code, out, err=""):
    return lambda args, stdin, env: (code, out, err)


def test_untaken_reads_its_own_stores_row_and_says_why_not():
    rows = [{"store": "other", "asks": ["z@x"]}, {"store": "foobar", "asks": ["a@x"]}]
    assert park.untaken("foobar", {}, _answer(0, json.dumps(rows))) == (["a@x"], None)
    assert park.untaken("foobar", {}, _answer(0, "[]")) == ([], None)
    unread = [{"store": "foobar", "asks": [], "not_read": "stale index\nmore"}]
    assert park.untaken("foobar", {}, _answer(3, json.dumps(unread))) == ([], "stale index")
    assert park.untaken("foobar", {}, _answer(0, "NOTHING")) == ([], "not the JSON it promises")
    assert park.untaken("foobar", {}, _answer(0, '{"store": "foobar"}'))[1] is not None

    def boom(args, stdin, env):
        raise OSError("x")
    assert park.untaken("foobar", {}, boom) == ([], "OSError")


def test_note_title_names_each_failing_check_or_counts_the_asks():
    assert park.note_title(["tree FAIL: a", "work UNKNOWN: b"]) == \
        "Parked unclean: tree FAIL; work UNKNOWN"
    assert park.note_title(["untaken <a@x>"]) == "Parked with 1 ask untaken"
    assert park.note_title(["untaken <a@x>", "untaken <b@x>"]) == "Parked with 2 asks untaken"
