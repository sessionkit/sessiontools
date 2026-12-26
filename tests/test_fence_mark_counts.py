"""The fence-red rows carry their marks: count the marked rows per file.

Each count is the fence reds marked here plus the rows these files already
marked at base (sound_service 65, sound_hook 21, start_holders 12,
start_seat_role 5, start_singleton 4, start_refused 2;
the base marks the census never saw as red), so the fence-red counts are
78, 45, 21, 8, 2, 1, 1, 30, 17, 12 and 7, then busy_sound 2,
completion_script 2, session_info 1 and start_refused 1. The sound rows of
the 17 Dec census: sound_hook 1, sound_engine 16 and sound_service 1 bind
UDP on 127.0.0.1 (needs_localhost); sound_engine 27 need the audio
system's components (needs_host).
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

EXPECTED = {
    ("needs_localhost", "test_sound_hook.py"): 78 + 1 + 21,
    ("needs_localhost", "test_sound_engine.py"): 16,
    ("needs_localhost", "test_sound_service.py"): 1 + 65,
    ("needs_host", "test_sound_engine.py"): 27,
    ("needs_host", "test_start_holders.py"): 45 + 12,
    ("needs_host", "test_busy_sound.py"): 21 + 2,
    ("needs_host", "test_start_seat_role.py"): 8 + 5,
    ("needs_host", "test_procs.py"): 2,
    ("needs_host", "test_start_parent.py"): 1,
    ("needs_host", "test_start_singleton.py"): 1 + 4 + 17,
    ("needs_host", "test_start_seat_roads.py"): 30,
    ("needs_host", "test_start_seat_home_offer.py"): 12,
    ("needs_host", "test_start_title.py"): 7,
    ("needs_host", "test_completion_script.py"): 2,
    ("needs_host", "test_session_info.py"): 1,
    ("needs_host", "test_start_refused.py"): 1 + 2,
}


def _marked(mark, tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "HERMETIC"}
    env["HOME"] = str(tmp_path)
    env["TMPDIR"] = str(tmp_path)
    files = sorted({f for (m, f) in EXPECTED if m == mark})
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-m", mark,
         "-p", "no:cacheprovider", *[str(ROOT / "tests" / f) for f in files]],
        capture_output=True, text=True, env=env, cwd=ROOT, check=False).stdout
    counts = {}
    for line in out.splitlines():
        if "::" in line:
            name = line.split("::", 1)[0].rsplit("/", 1)[-1]
            counts[name] = counts.get(name, 0) + 1
    return counts


def test_each_file_marks_its_fence_reds(tmp_path):
    got = {}
    for mark in ("needs_host", "needs_localhost"):
        for f, n in _marked(mark, tmp_path).items():
            got[(mark, f)] = n
    assert got == EXPECTED
