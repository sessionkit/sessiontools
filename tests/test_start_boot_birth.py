"""The birth atom at launch: cert in, `message send` argv out. No test runs
`message` or `postconf`: `run` is a fake that records its argv."""

from __future__ import annotations

import shlex
import subprocess
from pathlib import Path

import pytest
from start_support import plan_for, write_key_init_stub

from sessiontools.start import boot_birth as bb
from sessiontools.start import boot_identity as bi

SID = "1a2b3c4d-1111-2222-3333-444455556666"
OLD = "9a8b7c6d-1111-2222-3333-444455556666"
PUB = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIEDojJqdoaEISVa7KASqrfYjQ7Vgt1+tCJ7rUQa+LpHw"
CERT = (f"session-birth-v1\nsession-id: {SID}\npubkey: {PUB}\n"
        "born: 2026-12-17T03:29:11+1100\nagent: alpha\nmachine: h1\n")
ORDER = ["Type", "Atom-Type", "Name", "Session-Id", "Seat", "Host", "User", "Born",
         "Pubkey", "Succeeds", "Model", "Project", "Store"]


def cert_dict() -> dict[str, str]:
    return {"session-id": SID, "pubkey": PUB, "born": "2026-12-17T03:29:11+1100",
            "agent": "alpha", "machine": "h1"}


def fields(**kw):
    args = {"seat": "alpha", "user": "u", "model": None, "succeeds": None, **kw}
    return bb.birth_fields(cert_dict(), **args)


class Fake:
    def __init__(self, postconf="h.example\n", code=0, out="<id@h.example>\n", store=0):
        self.calls: list[list[str]] = []
        self.envs: list[dict | None] = []
        self.postconf, self.code, self.out, self.store = postconf, code, out, store

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        self.envs.append(kw.get("env"))
        if argv[0] == "postconf":
            return subprocess.CompletedProcess(argv, 0, self.postconf, "")
        if argv[:2] == ["message", "path"]:
            if isinstance(self.store, Exception):
                raise self.store
            return subprocess.CompletedProcess(argv, self.store, "", "")
        return subprocess.CompletedProcess(argv, self.code, self.out, "")

    def sends(self):
        return [c for c in self.calls if c[:2] == ["message", "send"]]


def test_read_cert(tmp_path):
    path = tmp_path / "c"
    path.write_text(CERT)
    assert bb.read_cert(path) == cert_dict()
    assert bb.read_cert(tmp_path / "none") == {}
    path.write_text("other\n" + CERT.split("\n", 1)[1])
    assert bb.read_cert(path) == {}


@pytest.mark.parametrize("argv,want", [
    (["claude", "--model", "opus"], "opus"),
    (["claude", "--model=sonnet"], "sonnet"),
    (["claude"], None),
    (["claude", "--", "--model", "opus"], None),
    (["claude", "--model", "opus", "--model", "sonnet"], "sonnet"),
    (["claude", "--model=opus", "--model", "sonnet", "--", "--model", "x"], "sonnet"),
])
def test_model_of(argv, want):
    assert bb.model_of(argv) == want


@pytest.mark.parametrize("env,want", [
    ({"SESSION_SUCCEEDS": OLD}, OLD),
    ({"SESSION_SUCCEEDS": SID}, None),
    ({"SESSION_SUCCEEDS": "garbage"}, None),
    ({"SESSION_SUCCEEDS": OLD.upper()}, None),
    ({}, None),
])
def test_succeeds_of(env, want):
    assert bb.succeeds_of(env, SID) == want


def test_birth_fields_order_and_options():
    got = fields(succeeds=OLD, model="opus")
    assert list(got) == ORDER
    assert got["Name"] == "1a2b3c4d" and got["Store"] == "sessionkit-store"
    assert got["Succeeds"] == OLD and got["Model"] == "opus"
    bare = fields()
    assert list(bare) == [k for k in ORDER if k not in ("Succeeds", "Model")]
    assert fields(seat=None)["Seat"] == "alpha"
    no_pub = {k: v for k, v in cert_dict().items() if k != "pubkey"}
    assert bb.birth_fields(no_pub, seat="alpha", user="u", model=None, succeeds=None) is None


def test_birth_subject_is_cut():
    assert len(bb.birth_subject(fields(seat="a" * 70))) == 69
    assert bb.birth_subject(fields()) == "Birth: alpha 1a2b3c4d on h1"


@pytest.mark.parametrize("out,code,want", [
    ("h.example\n", 0, "sessionkit@h.example"),
    ("h.example\n", 1, None),
    ("", 0, None),
    ("h example\n", 0, None),
])
def test_store_address(out, code, want):
    def run(argv, **kw):
        return subprocess.CompletedProcess(argv, code, out, "")
    assert bb.store_address(run) == want


def _dir(tmp_path, cert=True) -> Path:
    d = tmp_path / "sess"
    d.mkdir()
    if cert:
        (d / bb.CERT_FILE).write_text(CERT)
    return d


def test_send_birth(tmp_path):
    d = _dir(tmp_path)
    fake = Fake()
    got = bb.send_birth(str(d), seat=None, model="opus", environ={}, run=fake)
    assert got == ("<id@h.example>", "")
    (argv,) = fake.sends()
    assert argv[:6] == ["message", "send", "sessionkit@h.example", "-s",
                        "Birth: alpha 1a2b3c4d on h1", "--no-body"]
    heads = [argv[i + 1].split(":")[0] for i, a in enumerate(argv) if a == "--header"]
    assert heads == [k for k in ORDER if k != "Succeeds"]
    assert "Model: opus" in argv
    assert (d / bb.BIRTH_ATOM_FILE).read_text() == "<id@h.example>\n"
    assert fake.envs[-1]["CLAUDE_CODE_AGENT"] == "alpha"


@pytest.mark.parametrize("environ,want", [
    ({"EMAIL": "beta+x@h.example"}, "alpha"),
    ({"TM_AGENT_ADDRESS": "beta@h.example"}, "alpha"),
    ({"CLAUDE_CODE_AGENT": "beta"}, "beta"),
])
def test_a_named_sender_is_kept(tmp_path, environ, want):
    fake = Fake()
    bb.send_birth(str(_dir(tmp_path)), seat=None, model=None, environ=environ, run=fake)
    env = fake.envs[-1]
    assert env.get("CLAUDE_CODE_AGENT") == want
    for name, value in environ.items():     # a declared address is never touched
        assert env[name] == value


def test_a_plus_seat_birth_is_named_by_its_seat_not_its_session():
    """A plus seat's launch declares EMAIL; the birth went From
    `2572703E-3967-... <github+maintainer@...>`. sessionmail names the From by the seat
    var it reads, and falls to the session id when none is set."""
    env = bb.sender_environ({"EMAIL": "github+maintainer@h.example",
                             "CLAUDE_SESSION_ID": SID}, "github+maintainer")
    assert env["CLAUDE_CODE_AGENT"] == "github+maintainer"
    assert env["EMAIL"] == "github+maintainer@h.example"


def test_a_second_birth_sends_nothing(tmp_path):
    d = _dir(tmp_path)
    fake = Fake()
    bb.send_birth(str(d), seat=None, model=None, environ={}, run=fake)
    assert bb.send_birth(str(d), seat=None, model=None, environ={}, run=fake) == (None, "")
    assert len(fake.sends()) == 1


@pytest.mark.parametrize("store", [2, FileNotFoundError("message")], ids=["no box", "no mail"])
def test_a_machine_with_no_box_for_the_store_is_left_in_peace(tmp_path, capsys, monkeypatch, store):
    d, fake = _dir(tmp_path), Fake(store=store)
    monkeypatch.setattr(bb.send_birth, "__kwdefaults__", {**bb.send_birth.__kwdefaults__, "run": fake})
    assert bb.main(["--dir", str(d)], environ={}) == 0
    said = capsys.readouterr()
    assert fake.sends() == [] and said.out + said.err == ""
    assert not (d / bb.BIRTH_ATOM_FILE).exists()


@pytest.mark.parametrize("store", [1, subprocess.TimeoutExpired("message", 10)], ids=["it broke", "it hung"])
def test_a_box_that_could_not_be_looked_for_is_tried(tmp_path, store):
    fake = Fake(store=store)
    bb.send_birth(str(_dir(tmp_path)), seat=None, model=None, environ={}, run=fake)
    assert len(fake.sends()) == 1


def test_a_failed_send_writes_no_file(tmp_path):
    d = _dir(tmp_path)
    sent, why = bb.send_birth(str(d), seat=None, model=None, environ={}, run=Fake(code=3))
    assert sent is None and why.startswith("message send exit 3")
    assert not (d / bb.BIRTH_ATOM_FILE).exists()


def test_no_cert_sends_nothing(tmp_path):
    d = _dir(tmp_path, cert=False)
    fake = Fake()
    sent, why = bb.send_birth(str(d), seat=None, model=None, environ={}, run=fake)
    assert sent is None and bb.CERT_FILE in why
    assert fake.calls == []


def test_render_call_keyed():
    text = bb.render_birth_atom_call("/s/d", ["claude", "--model", "opus"],
                                     seat="alpha", keyed=True, python="/py")
    lines = text.splitlines()
    assert lines[0].startswith("#")
    assert lines[1].startswith("/py -I -c ")
    assert "--dir /s/d" in lines[1] and "--seat alpha" in lines[1]
    assert "--model opus" in lines[1]
    assert lines[1].endswith(" || :") and lines[2] == "unset SESSION_SUCCEEDS"


def test_render_passes_the_record_dir_as_it_is():
    """The record's session_dir is already shell-quoted: quoted again, a dir
    with a space reached main wrapped in literal quotes."""
    quoted = shlex.quote("/s/a b")
    line = bb.render_birth_atom_call(quoted, [], seat="alpha", keyed=True,
                                     python="/py").splitlines()[1]
    words = shlex.split(line)
    assert words[words.index("--dir") + 1] == "/s/a b"


def test_render_call_not_keyed():
    assert bb.render_birth_atom_call("/s/d", [], seat=None, keyed=False) == \
        "unset SESSION_SUCCEEDS"


def test_main_says_why_nothing_went(tmp_path, capsys):
    d = _dir(tmp_path, cert=False)
    assert bb.main(["--dir", str(d)], environ={}) == 0
    assert f"{bb.PROG}: not sent (no {bb.CERT_FILE}" in capsys.readouterr().err


def test_main_is_quiet_on_a_replay(tmp_path, capsys):
    d = _dir(tmp_path)
    (d / bb.BIRTH_ATOM_FILE).write_text("<id@h.example>\n")
    assert bb.main(["--dir", str(d)], environ={}) == 0
    assert capsys.readouterr().err == ""


def test_main_with_bad_arguments_returns_0(capsys):
    assert bb.main([], environ={}) == 0
    assert bb.PROG in capsys.readouterr().err


def test_the_script_sends_the_birth_after_identity_before_exec(tmp_path):
    stub, _ = write_key_init_stub(tmp_path)
    plan = plan_for(tmp_path, "", argv_tail=["-n", "scout+{shortsid}"],
                    flags=("--in-tmux", "--keyed"), extra_env={"SESSION_KEY_INIT": stub})
    lines = plan.script.splitlines()
    ident = next(i for i, ln in enumerate(lines) if bi.MODULE in ln)
    birth = next(i for i, ln in enumerate(lines) if bb.MODULE in ln)
    vendor = next(i for i, ln in enumerate(lines)
                  if ln.startswith(("exec ", shlex.quote(plan.argv[0]))))
    assert ident < birth < vendor
    assert lines[birth + 1] == "unset SESSION_SUCCEEDS"
