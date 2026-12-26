"""The worker fence's two marks (hermetic suites design v2, Lever B2).

`needs_localhost` and `needs_host` are registered in tests/conftest.py and
skipped, each naming its mark, when HERMETIC=1; without it every marked test
runs. The three samples below are run in a subprocess, once each way."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.needs_localhost
def test_sample_localhost():
    pass


@pytest.mark.needs_host
def test_sample_host():
    pass


def test_sample_plain():
    pass


def _run_samples(env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider", "-p", "no:xdist",
         "--strict-markers", "-k", "sample", __file__],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120, check=False)


def _env() -> dict:
    """This process's environ, already walled off by conftest (HOME and the
    rest), less HERMETIC and anything that would steer the inner pytest."""
    return {key: value for key, value in os.environ.items()
            if key not in ("HERMETIC", "PYTEST_ADDOPTS", "PYTEST_CURRENT_TEST")}


def test_hermetic_skips_each_marked_test_naming_its_mark():
    env = _env()
    env["HERMETIC"] = "1"
    done = _run_samples(env)
    out = done.stdout + done.stderr
    assert done.returncode == 0, out
    assert "1 passed, 2 skipped" in out
    assert "needs_localhost: HERMETIC=1" in out
    assert "needs_host: HERMETIC=1" in out


def test_without_hermetic_every_marked_test_runs():
    done = _run_samples(_env())
    out = done.stdout + done.stderr
    assert done.returncode == 0, out
    assert "3 passed" in out


# The fixture-mark table, held to its job: tests/conftest.py FIXTURE_MARKS.
KNOWN = {
    "term": ("needs_host", ("tests/test_account_new.py",)),
    "servers": ("needs_host", ("tests/test_atomnote_worktag_hook.py",)),
    "server": ("needs_host", ("tests/test_pane_state_tmux.py", "tests/test_reap_tmux.py",
                              "tests/test_upwatch.py")),
}


def _is_fixture(node: ast.AST) -> bool:
    target = node.func if isinstance(node, ast.Call) else node
    if isinstance(target, ast.Attribute):
        return target.attr == "fixture" and isinstance(target.value, ast.Name) \
            and target.value.id == "pytest"
    return isinstance(target, ast.Name) and target.id == "fixture"


def _defining_files(name: str) -> set[str]:
    found = set()
    for path in sorted((ROOT / "tests").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name \
                    and any(_is_fixture(d) for d in node.decorator_list):
                found.add(path.relative_to(ROOT).as_posix())
    return found


def test_fixture_marks_is_the_known_table(request):
    tables = [plugin.FIXTURE_MARKS for plugin in request.config.pluginmanager.get_plugins()
              if hasattr(plugin, "FIXTURE_MARKS")]
    assert len(tables) == 1
    assert tables[0] == {name: mark for name, (mark, _) in KNOWN.items()}


@pytest.mark.parametrize("name", sorted(KNOWN))
def test_each_marked_fixture_is_defined_where_known(name):
    assert _defining_files(name) == set(KNOWN[name][1])


def _cases():
    return [(name, file) for name, (_, files) in sorted(KNOWN.items()) for file in files]


@pytest.mark.parametrize("name,file", _cases())
def test_each_marked_fixture_marks_a_known_user(name, file):
    mark = KNOWN[name][0]
    env = _env()
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-m", mark,
         "-p", "no:cacheprovider", "-p", "no:xdist", file],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120, check=False)
    out = done.stdout + done.stderr
    assert any(line.startswith(file + "::") for line in out.splitlines()), out
