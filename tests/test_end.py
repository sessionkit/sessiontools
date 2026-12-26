"""The end atom: at exit (the SessionEnd hook) and by a sweep. No test runs
`message`, `postconf` or a real fork: `run` is a fake that records its argv,
and `fork=None` runs inline. Every session dir is under tmp_path."""

from __future__ import annotations

import io
import json
import os
import shlex
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from start_support import plan_for, write_key_init_stub

from sessiontools import end, reap
from sessiontools.start import boot_birth as bb

ROOT = Path(__file__).resolve().parents[1]
SHIM = ROOT / "hooks" / "session-info"
SID = "1a2b3c4d-1111-2222-3333-444455556666"
SID2 = "2b3c4d5e-1111-2222-3333-444455556666"
PUB = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIEDojJqdoaEISVa7KASqrfYjQ7Vgt1+tCJ7rUQa+LpHw"
BIRTH = "<birth-1@h.example>"
NOW = 1_800_000_000.0
DIED = "2026-12-17T03:29:22+1100"
ORDER = ["Type", "Atom-Type", "Parent", "Session-Id", "Ended", "How", "Found-By",
         "Last-Write", "Model", "Project", "Store"]


def cert(sid: str = SID) -> str:
    return (f"session-birth-v1\nsession-id: {sid}\npubkey: {PUB}\n"
            "born: 2026-12-17T03:29:11+1100\nagent: alpha\nmachine: h1\n")


def death(sid: str = SID) -> str:
    return (f"session-death-v1\nsession-id: {sid}\npubkey: {PUB}\n"
            f"died: {DIED}\nagent: alpha\nmachine: h1\n")


def session(root: Path, sid: str = SID, *, birth: bool = True, age: float = 400.0) -> Path:
    path = root / sid
    path.mkdir(parents=True)
    (path / "birth-cert.txt").write_text(cert(sid))
    if birth:
        atom = path / "birth-atom"
        atom.write_text(BIRTH + "\n")
        os.utime(atom, (NOW - age, NOW - age))
    return path


class Fake:
    def __init__(self, postconf="h.example\n", code=0, out="<end-1@h.example>\n"):
        self.calls: list[list[str]] = []
        self.envs: list[dict | None] = []
        self.postconf, self.code, self.out = postconf, code, out

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        self.envs.append(kw.get("env"))
        if argv[0] == "postconf":
            return subprocess.CompletedProcess(argv, 0, self.postconf, "")
        return subprocess.CompletedProcess(argv, self.code, self.out, "oops\n")

    def sends(self):
        return [c for c in self.calls if c[0] == "message"]


def headers(argv: list[str]) -> dict[str, str]:
    out = {}
    for i, token in enumerate(argv):
        if token == "--header":
            name, _, value = argv[i + 1].partition(": ")
            out[name] = value
    return out


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("TMPDIR", str(tmp_path))


# --- the small readers -----------------------------------------------------------------

def test_birth_atom(tmp_path):
    assert end.birth_atom(tmp_path) is None
    (tmp_path / "birth-atom").write_text(BIRTH + "\nmore\n")
    assert end.birth_atom(tmp_path) == BIRTH
    (tmp_path / "birth-atom").write_text("not-an-id\n")
    assert end.birth_atom(tmp_path) is None
    (tmp_path / "birth-atom").write_text("")
    assert end.birth_atom(tmp_path) is None


def test_has_end(tmp_path):
    assert end.has_end(tmp_path) is False
    (tmp_path / "end-atom").write_text("")
    assert end.has_end(tmp_path) is False
    (tmp_path / "end-atom").write_text("<e@h.example>\n")
    assert end.has_end(tmp_path) is True


def test_read_death(tmp_path):
    path = tmp_path / "death-cert.txt"
    assert end.read_death(path) == {}
    path.write_text(death())
    assert end.read_death(path)["died"] == DIED
    assert end.read_death(path)["agent"] == "alpha"
    path.write_text(cert())
    assert end.read_death(path) == {}


@pytest.mark.parametrize("name,want", [("settled", True), ("park.json", True),
                                       ("other", False), (None, False)])
def test_settled(tmp_path, name, want):
    if name:
        (tmp_path / name).write_text("{}")
    assert end.settled(tmp_path) is want


def test_iso_has_an_offset():
    text = end.iso(NOW)
    assert text[-6] in "+-" and text[-3] == ":" and "." not in text


# --- the transcript -------------------------------------------------------------------

def row(kind: str, model: str | None) -> str:
    return json.dumps({"type": kind, "message": {"model": model} if model else {}})


def test_model_last_assistant_row_wins(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join([row("assistant", "m-old"), row("user", None),
                               row("assistant", "m-new"), row("user", None)]) + "\n")
    assert end.model_from_transcript(path) == "m-new"


def test_model_skips_synthetic_and_bad_json(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join([row("assistant", "m-real"), row("assistant", "<synthetic>"),
                               "{not json", row("user", "m-user")]) + "\n")
    assert end.model_from_transcript(path) == "m-real"


def test_model_missing_file_is_none(tmp_path):
    assert end.model_from_transcript(tmp_path / "none.jsonl") is None
    (tmp_path / "e.jsonl").write_text(row("user", None) + "\n")
    assert end.model_from_transcript(tmp_path / "e.jsonl") is None


def test_find_transcript(tmp_path):
    assert end.find_transcript(SID, tmp_path) is None
    (tmp_path / "b").mkdir()
    (tmp_path / "a").mkdir()
    (tmp_path / "b" / f"{SID}.jsonl").write_text("")
    (tmp_path / "a" / f"{SID}.jsonl").write_text("")
    assert end.find_transcript(SID, tmp_path) == tmp_path / "a" / f"{SID}.jsonl"


# --- the headers and subject ------------------------------------------------------------

def test_end_fields_order_with_everything():
    fields = end.end_fields(session_id=SID, birth=BIRTH, ended=DIED, how="found-dead",
                            found_by="alpha", last_write=DIED, model="m")
    assert list(fields) == ORDER
    assert fields["Parent"] == BIRTH and fields["Store"] == "sessionkit-store"


def test_end_fields_leave_out_what_is_not_given():
    fields = end.end_fields(session_id=SID, birth=BIRTH, ended=DIED, how="exited")
    assert list(fields) == [n for n in ORDER if n not in ("Found-By", "Last-Write", "Model")]
    fields = end.end_fields(session_id=SID, birth=BIRTH, ended=DIED, how="exited", model="m")
    assert "Model" in fields and "Found-By" not in fields and "Last-Write" not in fields


def test_end_subject_is_cut():
    assert end.end_subject("alpha", SID, "exited", "h1") == "End: alpha 1a2b3c4d exited on h1"
    long = end.end_subject("a" * 80, SID, "found-dead", "h1")
    assert len(long) == 69


# --- the claim ---------------------------------------------------------------------------

def test_a_second_claim_is_refused(tmp_path):
    assert end.claim(tmp_path, NOW) is True
    os.utime(tmp_path / "end-claim", (NOW, NOW))
    assert end.claim(tmp_path, NOW) is False


def test_a_stale_claim_is_taken(tmp_path):
    assert end.claim(tmp_path, NOW) is True
    old = NOW - 601
    os.utime(tmp_path / "end-claim", (old, old))
    assert end.claim(tmp_path, NOW) is True
    os.utime(tmp_path / "end-claim", (NOW, NOW))
    assert end.claim(tmp_path, NOW + 1) is False


def test_claim_in_no_dir_is_false(tmp_path):
    assert end.claim(tmp_path / "none", NOW) is False


# --- send_end ---------------------------------------------------------------------------

def send(path, fake, **kw):
    args = {"how": "exited", "ended": DIED, "sender_seat": "alpha", "environ": {},
            "run": fake, "now": NOW, **kw}
    return end.send_end(path, **args)


def test_send_end_argv_and_files(tmp_path):
    path = session(tmp_path)
    fake = Fake()
    assert send(path, fake, model="m") == ("<end-1@h.example>", "")
    (argv,) = fake.sends()
    assert argv[:8] == ["message", "send", "sessionkit@h.example", "-s",
                        "End: alpha 1a2b3c4d exited on h1", "--no-body", "-r", BIRTH]
    assert list(headers(argv)) == [n for n in ORDER if n not in ("Found-By", "Last-Write")]
    assert headers(argv)["Parent"] == BIRTH and headers(argv)["How"] == "exited"
    assert (path / "end-atom").read_text() == "<end-1@h.example>\n"
    assert not (path / "end-claim").exists()
    assert fake.envs[-1]["CLAUDE_CODE_AGENT"] == "alpha"


def test_a_second_end_sends_nothing(tmp_path):
    path = session(tmp_path)
    send(path, Fake())
    fake = Fake()
    assert send(path, fake) == (None, "")
    assert fake.calls == []


def test_a_failed_send_writes_no_end_and_frees_the_claim(tmp_path):
    path = session(tmp_path)
    sent, why = send(path, Fake(code=3))
    assert sent is None and why == "message send exit 3: oops"
    assert not (path / "end-atom").exists()
    assert not (path / "end-claim").exists()


def test_no_birth_atom_sends_nothing(tmp_path):
    path = session(tmp_path, birth=False)
    fake = Fake()
    assert send(path, fake) == (None, "no birth-atom")
    assert fake.calls == []


def test_no_cert_sends_nothing(tmp_path):
    path = session(tmp_path)
    (path / "birth-cert.txt").unlink()
    fake = Fake()
    assert send(path, fake) == (None, "no birth-cert.txt")
    assert fake.calls == []


def test_a_held_claim_sends_nothing(tmp_path):
    path = session(tmp_path)
    (path / "end-claim").write_text("")
    os.utime(path / "end-claim", (NOW, NOW))
    fake = Fake()
    assert send(path, fake) == (None, "")
    assert fake.calls == []


def test_no_host_frees_the_claim(tmp_path):
    path = session(tmp_path)
    fake = Fake(postconf="")
    assert send(path, fake) == (None, "postconf named no host for the store's address")
    assert fake.sends() == [] and not (path / "end-claim").exists()


# --- hook_end ----------------------------------------------------------------------------

@pytest.mark.parametrize("marker,how", [("settled", "settled"), ("park.json", "settled"),
                                        (None, "exited")])
def test_hook_end_how(tmp_path, marker, how):
    path = session(tmp_path)
    if marker:
        (path / marker).write_text("{}")
    transcript = tmp_path / "t.jsonl"
    transcript.write_text(row("assistant", "m-x") + "\n")
    fake = Fake()
    payload = {"reason": "prompt_input_exit", "transcript_path": str(transcript)}
    assert end.hook_end(path, payload, environ={}, run=fake, now=NOW) == ("<end-1@h.example>", "")
    sent = headers(fake.sends()[0])
    assert sent["How"] == how and sent["Model"] == "m-x"
    assert sent["Ended"] == end.iso(NOW) and "Found-By" not in sent


@pytest.mark.parametrize("payload", [{"reason": "clear"}, {"reason": "other", "agent_id": "x"}])
def test_hook_end_clear_and_subagent_send_nothing(tmp_path, payload):
    path = session(tmp_path)
    fake = Fake()
    assert end.hook_end(path, payload, environ={}, run=fake, now=NOW) == (None, "")
    assert fake.calls == [] and not (path / "end-atom").exists()


def test_main_hook_inline(tmp_path):
    path = session(tmp_path)
    fake = Fake()
    stdin = io.StringIO(json.dumps({"reason": "logout"}))
    assert end.main(["hook", "--dir", str(path)], stdin=stdin, environ={},
                    fork=None, run=fake) == 0
    assert (path / "end-atom").exists()


def test_main_hook_parent_returns_at_once(tmp_path):
    path = session(tmp_path)
    fake = Fake()
    stdin = io.StringIO(json.dumps({"reason": "logout"}))
    assert end.main(["hook", "--dir", str(path)], stdin=stdin, environ={},
                    fork=lambda: True, run=fake) == 0
    assert fake.calls == []


def test_main_hook_bad_stdin_is_quiet(tmp_path, capsys):
    fake = Fake()
    assert end.main(["hook", "--dir", str(tmp_path)], stdin=io.StringIO("[1]"),
                    environ={}, fork=None, run=fake) == 0
    assert fake.calls == [] and capsys.readouterr().err == ""


def test_main_bad_arguments_return_0(capsys):
    assert end.main(["nope"], environ={}, fork=None) == 0
    assert end.PROG in capsys.readouterr().err


# --- the sweep ---------------------------------------------------------------------------

def test_sweep_how(tmp_path):
    (tmp_path / "s").mkdir()
    (tmp_path / "s" / "settled").write_text("")
    (tmp_path / "s" / "death-cert.txt").write_text(death())
    assert end.sweep_how(tmp_path / "s", NOW) == ("settled", DIED)
    (tmp_path / "k").mkdir()
    (tmp_path / "k" / "death-cert.txt").write_text(death())
    assert end.sweep_how(tmp_path / "k", NOW) == ("killed", DIED)
    (tmp_path / "f").mkdir()
    assert end.sweep_how(tmp_path / "f", NOW) == ("found-dead", end.iso(NOW))


def proc(command):
    return SimpleNamespace(command=command)


def test_live_ids():
    table = {1: proc(f"claude --resume {SID} -n x"), 2: proc(None), 3: proc("zsh"),
             4: proc(f"node /x/{SID2.upper()}")}
    assert end.live_ids(table) == {SID}


def test_candidates(tmp_path):
    root = tmp_path / "sessions"
    old = session(root, SID, age=400)
    live = session(root, SID2, age=400)
    ended = session(root, "3c4d5e6f-1111-2222-3333-444455556666", age=400)
    (ended / "end-atom").write_text("<e@h.example>\n")
    young = session(root, "4d5e6f70-1111-2222-3333-444455556666", age=10)
    session(root, "5e6f7081-1111-2222-3333-444455556666", birth=False)
    got = end.candidates(root, end.live_ids({9: proc(f"claude {SID2}")}), NOW)
    assert got == [old]
    assert live not in got and young not in got


SELF = 4242


def sweep(root, tmp_path, fake, table=None):
    table = {SELF: proc("python sweep"), **(table or {})}
    return end.sweep(root, found_by="alpha", environ={}, projects=tmp_path / "projects",
                     table=table, run=fake, now=NOW, self_pid=SELF)


def test_table_read():
    assert end.table_read({SELF: proc("python sweep")}, SELF)
    assert not end.table_read({}, SELF)
    assert not end.table_read({SELF: proc(None)}, SELF)
    assert not end.table_read({1: proc("zsh")}, SELF)


@pytest.mark.parametrize("table", [{}, {SELF: proc(None)}, {1: proc("zsh")}],
                         ids=["empty", "no-commands", "no-own-row"])
def test_sweep_fails_closed_without_its_own_row(tmp_path, capsys, table):
    root = tmp_path / "sessions"
    path = session(root, SID)
    fake = Fake()
    got = end.sweep(root, found_by="alpha", environ={}, projects=tmp_path / "projects",
                    table=table, run=fake, now=NOW, self_pid=SELF)
    assert got == [] and fake.calls == []
    assert not (path / "end-atom").exists()
    assert "no row for this process" in capsys.readouterr().err


def test_sweep_found_dead_carries_found_by_and_last_write(tmp_path):
    root = tmp_path / "sessions"
    session(root, SID)
    folder = tmp_path / "projects" / "p"
    folder.mkdir(parents=True)
    transcript = folder / f"{SID}.jsonl"
    transcript.write_text(row("assistant", "m-y") + "\n")
    written = NOW - 1000
    os.utime(transcript, (written, written))
    fake = Fake()
    assert sweep(root, tmp_path, fake) == [(SID[:8], "found-dead", "<end-1@h.example>")]
    sent = headers(fake.sends()[0])
    assert sent["How"] == "found-dead" and sent["Found-By"] == "alpha"
    assert sent["Last-Write"] == end.iso(written) and sent["Ended"] == end.iso(NOW)
    assert sent["Model"] == "m-y"
    assert sweep(root, tmp_path, Fake()) == []


def test_sweep_killed_carries_died_and_no_found_by(tmp_path):
    root = tmp_path / "sessions"
    path = session(root, SID)
    (path / "death-cert.txt").write_text(death())
    fake = Fake()
    assert sweep(root, tmp_path, fake) == [(SID[:8], "killed", "<end-1@h.example>")]
    sent = headers(fake.sends()[0])
    assert sent["How"] == "killed" and sent["Ended"] == DIED
    assert "Found-By" not in sent and "Last-Write" not in sent


def test_sweep_skips_a_live_session(tmp_path):
    root = tmp_path / "sessions"
    session(root, SID)
    fake = Fake()
    assert sweep(root, tmp_path, fake, table={1: proc(f"claude {SID}")}) == []
    assert fake.calls == []


def test_main_sweep_inline(tmp_path, capsys):
    root = tmp_path / "sessions"
    session(root, SID, age=NOW)  # born at the epoch: long past the grace
    environ = {"SESSIONS_DIR": str(root), "HOME": str(tmp_path / "home")}
    fake = Fake()
    assert end.main(["sweep", "--seat", "alpha"], environ=environ, fork=None,
                    table={}, run=fake) == 0
    out = capsys.readouterr()
    assert out.out == "" and "no row for this process" in out.err and fake.calls == []
    table = {os.getpid(): proc("python sweep")}
    assert end.main(["sweep", "--seat", "alpha"], environ=environ, fork=None,
                    table=table, run=Fake()) == 0
    assert capsys.readouterr().out == f"end sent: {SID[:8]} found-dead <end-1@h.example>\n"
    assert end.main(["sweep"], environ=environ, fork=None, table=table, run=Fake()) == 0
    assert capsys.readouterr().out == "no session found dead\n"


# --- the launch script ---------------------------------------------------------------------

def test_render_sweep_call():
    text = end.render_sweep_call(seat="alpha", keyed=True, python="/py")
    assert text.splitlines()[0].startswith("# end atoms:")
    assert text.endswith(" || :") and "sweep --detach --seat alpha" in text
    assert shlex.split(text.splitlines()[1])[:3] == ["/py", "-I", "-c"]
    assert end.render_sweep_call(seat="alpha", keyed=False) == ""


def test_the_script_sweeps_after_the_birth_before_exec(tmp_path):
    stub, _ = write_key_init_stub(tmp_path)
    plan = plan_for(tmp_path, "", argv_tail=["-n", "scout+{shortsid}"],
                    flags=("--in-tmux", "--keyed"), extra_env={"SESSION_KEY_INIT": stub})
    lines = plan.script.splitlines()
    birth = next(i for i, ln in enumerate(lines) if bb.MODULE in ln)
    swept = next(i for i, ln in enumerate(lines) if end.MODULE in ln)
    vendor = next(i for i, ln in enumerate(lines)
                  if ln.startswith(("exec ", shlex.quote(plan.argv[0]))))
    assert birth < swept < vendor
    assert "sweep --detach" in lines[swept]


# --- the shim ------------------------------------------------------------------------------

def run_shim(tmp_path: Path, body: dict, *, birth: bool) -> Path:
    """`sh hooks/session-info end` with a recording python; the record path."""
    root = tmp_path / "sessions"
    path = session(root, SID, birth=birth)
    record = tmp_path / "py-called"
    stub = tmp_path / "bin" / "py"
    stub.parent.mkdir()
    stub.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{record}"\ncat >> "{record}"\n')
    stub.chmod(0o755)
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp_path / "home"),
           "TMPDIR": str(tmp_path), "SESSIONS_DIR": str(root),
           "CLAUDE_CODE_SESSION_ID": SID, "SESSIONTOOLS_PYTHON": str(stub)}
    before = sorted(p.name for p in path.iterdir())
    done = subprocess.run(["sh", str(SHIM), "end"], check=False, input=json.dumps(body), env=env,
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0 and done.stdout == "" and done.stderr == ""
    if not record.exists():
        assert sorted(p.name for p in path.iterdir()) == before
    return record


def test_the_shim_with_no_birth_atom_does_nothing(tmp_path):
    assert not run_shim(tmp_path, {"reason": "logout"}, birth=False).exists()


def test_the_shim_on_clear_does_nothing(tmp_path):
    assert not run_shim(tmp_path, {"reason": "clear"}, birth=True).exists()


def test_the_shim_on_a_subagent_does_nothing(tmp_path):
    assert not run_shim(tmp_path, {"reason": "logout", "agent_id": "x"}, birth=True).exists()


def test_the_shim_hands_the_payload_to_the_hook_verb(tmp_path):
    text = run_shim(tmp_path, {"reason": "logout"}, birth=True).read_text()
    assert "\nhook\n--dir\n" in text and f"{SID}\n" in text and '"logout"' in text


# --- reap --ends -------------------------------------------------------------------------

def test_reap_ends_with_yes_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as e:
        reap.main(["--ends", "--yes"])
    assert e.value.code == 2 and "--ends" in capsys.readouterr().err


def test_reap_ends_runs_the_sweep(monkeypatch):
    seen = []
    monkeypatch.setattr(end, "main", lambda argv: seen.append(argv) or 0)
    assert reap.main(["--ends"]) == 0
    assert seen == [["sweep"]]

