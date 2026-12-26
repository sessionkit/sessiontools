"""A vendor with no TUI needs no terminal: `needs_terminal`, `check_terminal`,
`_vendor_of`, and the check's place in `main`."""

from __future__ import annotations

import argparse

import pytest

from sessiontools import start
from sessiontools.start import plan, run
from sessiontools.start.agents import NO_AGENT
from sessiontools.start.args import parse_args
from sessiontools.start.errors import EXIT_USAGE, LaunchError


def agents(tmp_path, monkeypatch, **vendors):
    root = tmp_path / "agents"
    root.mkdir()
    for name, vendor in vendors.items():
        (root / f"{name}.md").write_text(f"---\nstart:\n  vendor: {vendor}\n---\nYou are.\n")
    monkeypatch.setenv("AGENTS_DIR", str(root))


def ns(agent):
    return argparse.Namespace(agent=agent)


@pytest.mark.parametrize("vendor, wanted", [("claude", True), ("pi", True),
                                            ("codex", False), (None, True),
                                            ("nosuch", True)])
def test_needs_terminal(vendor, wanted):
    assert run.needs_terminal(vendor) is wanted


def test_codex_with_no_terminal_passes():
    run.check_terminal([], dry_run=False, interactive=False, vendor="codex")


@pytest.mark.parametrize("vendor", ["claude", "pi", None])
def test_others_with_no_terminal_are_refused(vendor):
    with pytest.raises(LaunchError) as refused:
        run.check_terminal([], dry_run=False, interactive=False, vendor=vendor)
    assert str(refused.value) == run.NO_TERMINAL
    assert refused.value.code == EXIT_USAGE


def test_vendor_of(tmp_path, monkeypatch):
    agents(tmp_path, monkeypatch, cx="codex", cl="claude")
    assert start._vendor_of(ns("cx")) == "codex"
    assert start._vendor_of(ns("cl")) == "claude"
    assert start._vendor_of(ns("missing")) is None
    assert start._vendor_of(ns(None)) is None
    assert start._vendor_of(ns(NO_AGENT)) is None


def test_vendor_of_reads_the_environ_resolve_is_given(tmp_path, monkeypatch):
    """One truth: given the environ `resolve` is given, `_vendor_of` finds
    the agent in that environ's `$AGENTS_DIR`, not in the process's."""
    agents(tmp_path, monkeypatch, cx="codex")           # the process's folder
    other = tmp_path / "other"
    other.mkdir()
    (other / "cx.md").write_text("---\nstart:\n  vendor: claude\n---\nYou are.\n")
    environ = {"AGENTS_DIR": str(other)}
    launch = plan.resolve(parse_args(["--dry-run", "cx"]), environ=environ,
                          work_dir=str(tmp_path))
    assert launch.agent.file == str(other / "cx.md")
    assert start._vendor_of(ns("cx"), environ) == launch.start.vendor == "claude"
    assert start._vendor_of(ns("cx")) == "codex"        # none given: the process's


def test_main_with_no_terminal(tmp_path, monkeypatch, capsys):
    agents(tmp_path, monkeypatch, cx="codex", cl="claude")
    monkeypatch.setattr(run, "_isatty", lambda _stream: False)
    reached = []

    def stop(*_a, **_k):
        reached.append(True)
        raise LaunchError("stub: past the terminal check", code=EXIT_USAGE)

    monkeypatch.setattr(start, "front_door", stop)
    monkeypatch.setattr(start, "resolve", stop)
    monkeypatch.setattr(start, "prepare", stop, raising=False)
    assert start.main(["cl"]) == EXIT_USAGE
    assert not reached
    assert run.NO_TERMINAL in capsys.readouterr().err
    start.main(["cx"])
    assert reached, "codex was refused at the terminal check"
    assert run.NO_TERMINAL not in capsys.readouterr().err
