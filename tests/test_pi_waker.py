import io
import json
import os

from sessiontools.pi import waker
from sessiontools.pi.waker import Mail


def put(box, folder, name, mid, mtime, subject="s", sender="a@x"):
    d = box / folder
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    head = f"From: {sender}\nSubject: {subject}\n"
    if mid:
        head += f"Message-ID: {mid}\n"
    p.write_text(head + "\nbody\n")
    os.utime(p, (mtime, mtime))
    return p


def test_read_new(tmp_path):
    put(tmp_path, "new", "a", "<a>", 300)
    put(tmp_path, "new", "b", "<b>", 100)
    put(tmp_path, "cur", "c", "<c>", 200)
    put(tmp_path, "new", "d", None, 50)
    put(tmp_path, "new", "e", "<e>", 10)
    got = waker.read_new(tmp_path, {"<e>"})
    assert [m.message_id for m in got] == ["<b>", "<c>", "<a>"]
    assert waker.read_new(tmp_path / "none", set()) == []


def mails():
    return [
        Mail("<1@x>", "ann@x", "First subj", "p1"),
        Mail("<2@x>", "bob@x", "Second subj", "p2"),
    ]


def test_render():
    t = waker.render(mails())
    for w in ("<1@x>", "<2@x>", "ann@x", "bob@x", "First subj", "Second subj", "(2)"):
        assert w in t
    assert t.splitlines()[0] == "Mail for you (2):"


def test_page_line():
    line = waker.page_line(mails())
    assert "\n" not in line
    d = json.loads(line)
    assert d["kind"] == "mail" and d["ids"] == ["<1@x>", "<2@x>"]
    assert "First subj" in d["text"]


def test_serve_pages(tmp_path):
    box = tmp_path / "box"
    told = tmp_path / "t" / "told"
    put(box, "new", "a", "<a>", 1)
    codes = iter([0, 0, 5])
    calls = []

    def listen():
        c = next(codes)
        if not calls:
            put(box, "new", "b", "<b>", 2)
        calls.append(c)
        return c

    sleeps = []
    out = io.StringIO()
    assert waker.serve(box, told, listen, out, sleeps.append) == 5
    pages = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [p["ids"] for p in pages] == [["<a>"], ["<b>"]]
    assert sleeps == [1]
    assert sorted(told.read_text().split()) == ["<a>", "<b>"]


def test_serve_busy(tmp_path):
    sleeps = []
    assert waker.serve(tmp_path, tmp_path / "t", lambda: 3, io.StringIO(), sleeps.append, rounds=2) == 0
    assert sleeps == [5, 5]


def test_watch_stdin():
    hit = []
    t = waker.watch_stdin(io.StringIO("x"), lambda: hit.append(1))
    t.join(2)
    assert hit == [1]


def test_main_no_sid(monkeypatch, capsys):
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    monkeypatch.delenv("CLAUDE_SESSION_ID", raising=False)
    assert waker.main([]) == 2


# ---------- the pager's own notes are told, never paged ----------------------

def test_a_proven_note_is_told_and_never_paged(tmp_path):
    box = tmp_path / "box"
    told = tmp_path / "t" / "told"
    note = put(box, "new", "n", "<note>", 1, subject="pager listening")
    put(box, "new", "m", "<mail>", 2, subject="real")
    seen = []

    def is_note(m):
        seen.append(m.message_id)
        return m.path == note

    out = io.StringIO()
    assert waker._tell(box, told, out, is_note) is True
    pages = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [p["ids"] for p in pages] == [["<mail>"]]
    assert "pager listening" not in pages[0]["text"]
    assert sorted(seen) == ["<mail>", "<note>"]
    # told, so the next read pages neither again
    assert sorted(told.read_text().split()) == ["<mail>", "<note>"]
    assert waker._tell(box, told, io.StringIO(), is_note) is False


def test_a_box_of_only_notes_writes_no_page(tmp_path):
    box = tmp_path / "box"
    told = tmp_path / "told"
    put(box, "new", "n", "<note>", 1)
    out = io.StringIO()
    assert waker._tell(box, told, out, lambda m: True) is False
    assert out.getvalue() == ""
    assert told.read_text().split() == ["<note>"]


def test_with_no_checker_every_mail_pages(tmp_path):
    box = tmp_path / "box"
    put(box, "new", "n", "<note>", 1)
    out = io.StringIO()
    assert waker._tell(box, tmp_path / "told", out, None) is True
    assert json.loads(out.getvalue())["ids"] == ["<note>"]


def test_read_new_keeps_when_each_mail_arrived(tmp_path):
    put(tmp_path, "new", "a", "<a>", 300)
    assert [m.arrived for m in waker.read_new(tmp_path, set())] == [300]


def test_note_checker_asks_sessionmail_with_the_bytes_session_and_arrival(
        monkeypatch, tmp_path):
    import sys
    import types
    from datetime import UTC, datetime

    calls = []

    def genuine_note(raw, session, at):
        calls.append((raw, session, at))
        return "listening" if b"Subject: note" in raw else None

    pkg = types.ModuleType("sessionmail")
    mod = types.ModuleType("sessionmail.pager")
    mod.genuine_note = genuine_note
    pkg.pager = mod
    monkeypatch.setitem(sys.modules, "sessionmail", pkg)
    monkeypatch.setitem(sys.modules, "sessionmail.pager", mod)
    p_note = put(tmp_path, "new", "n", "<n>", 1000, subject="note")
    p_mail = put(tmp_path, "new", "m", "<m>", 2000, subject="mail")
    is_note = waker.note_checker("sid-7")
    assert is_note(Mail("<n>", "a", "note", p_note, 1000.0)) is True
    assert is_note(Mail("<m>", "a", "mail", p_mail, 2000.0)) is False
    assert [(c[1], c[2]) for c in calls] == [
        ("sid-7", datetime.fromtimestamp(1000, UTC)),
        ("sid-7", datetime.fromtimestamp(2000, UTC)),
    ]
    assert calls[0][0] == p_note.read_bytes()


def test_note_checker_pages_a_mail_it_cannot_prove(monkeypatch, tmp_path):
    import sys
    import types

    def genuine_note(raw, session, at):
        raise ValueError("unreadable")

    mod = types.ModuleType("sessionmail.pager")
    mod.genuine_note = genuine_note
    monkeypatch.setitem(sys.modules, "sessionmail", types.ModuleType("sessionmail"))
    monkeypatch.setitem(sys.modules, "sessionmail.pager", mod)
    p = put(tmp_path, "new", "n", "<n>", 1)
    assert waker.note_checker("s")(Mail("<n>", "a", "s", p, 1.0)) is False
    assert waker.note_checker("s")(Mail("<x>", "a", "s", tmp_path / "gone", 1.0)) is False


def test_note_checker_is_none_without_sessionmail(monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "sessionmail", None)
    monkeypatch.setitem(sys.modules, "sessionmail.pager", None)
    assert waker.note_checker("s") is None


# ---------- deafness is announced, never silent ------------------------------

def test_serve_says_once_when_it_cannot_look(tmp_path):
    codes = iter([2, 2, 2, 2, 3, 5])
    out = io.StringIO()
    sleeps = []
    assert waker.serve(tmp_path, tmp_path / "t", lambda: next(codes), out, sleeps.append) == 5
    lines = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [x["kind"] for x in lines] == ["deaf"]
    assert "could not look 3 times" in lines[0]["text"] and "exit 2" in lines[0]["text"]
    assert sleeps == [5, 5, 5, 5, 5]


def test_serve_says_it_again_after_it_looked(tmp_path):
    codes = iter([2, 2, 2, 0, 2, 2, 2, 5])
    out = io.StringIO()
    waker.serve(tmp_path, tmp_path / "t", lambda: next(codes), out, lambda s: None)
    assert [json.loads(x)["kind"] for x in out.getvalue().splitlines()] == ["deaf", "deaf"]


def test_listen_with_no_pager_is_could_not_look(monkeypatch, capsys):
    def popen(*a, **k):
        raise FileNotFoundError(2, "No such file or directory", "pager")

    monkeypatch.setattr(waker.subprocess, "Popen", popen)
    assert waker._listen() == 2
    assert "pager listen did not start" in capsys.readouterr().err


# ---------- on_page: a driver runs a turn per page ---------------------------

def test_on_page_gets_the_pages_and_the_batch_is_told_after(tmp_path):
    box = tmp_path / "box"
    told = tmp_path / "t" / "told"
    put(box, "new", "a", "<a>", 1)
    put(box, "new", "b", "<b>", 2)
    seen = []

    def on_page(pages):
        seen.append(([m.message_id for m in pages], waker.load_told(told)))

    out = io.StringIO()
    assert waker._tell(box, told, out, on_page=on_page) is True
    assert seen == [(["<a>", "<b>"], set())]    # not told while the page runs
    assert waker.load_told(told) == {"<a>", "<b>"}
    assert out.getvalue() == ""


def test_on_page_raising_leaves_the_batch_untold(tmp_path):
    box = tmp_path / "box"
    told = tmp_path / "t" / "told"
    put(box, "new", "a", "<a>", 1)

    def on_page(pages):
        raise RuntimeError("turn crashed")

    try:
        waker.serve(box, told, lambda: 5, io.StringIO(), lambda s: None, on_page=on_page)
    except RuntimeError:
        pass
    else:
        raise AssertionError("the exception did not propagate")
    assert waker.load_told(told) == set()


def test_serve_with_on_page_pages_mail_that_came_during_a_turn(tmp_path):
    box = tmp_path / "box"
    told = tmp_path / "t" / "told"
    put(box, "new", "a", "<a>", 1)
    batches = []

    def on_page(pages):
        batches.append([m.message_id for m in pages])
        if len(batches) == 1:
            put(box, "new", "b", "<b>", 2)

    assert waker.serve(box, told, lambda: 5, io.StringIO(), lambda s: None,
                       on_page=on_page) == 5
    assert batches == [["<a>"], ["<b>"]]


def test_on_page_none_writes_the_page_line_as_before(tmp_path):
    box = tmp_path / "box"
    told = tmp_path / "t" / "told"
    put(box, "new", "a", "<a>", 1)
    out = io.StringIO()
    assert waker._tell(box, told, out, on_page=None) is True
    assert json.loads(out.getvalue())["ids"] == ["<a>"]
    assert waker.load_told(told) == {"<a>"}
