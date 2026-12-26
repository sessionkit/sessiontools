"""`session maintainer changed STORE on|off [--repo PATH] [--agent NAME]`:
atom's `maintainer-changed` hook.

atom runs the hook file after its own write, on every `atom store maintainer on
STORE` and `off STORE`, a rerun included, with what followed `--` on its
line after STORE and the action. So every part here skips what is done,
and a rerun finishes what a failed run left.

`on` sets the seat up, part by part, one line each on stdout (`DONE PART`
when it was done already, `did PART` when this run did it): the agent's
four times, the six pager rules, the seat's folder, its fence, the
record, the start file, and last Claude Code's trust.

The fence is the Claude Code settings file the seat runs inside: the
agent's template (`fence.py`) with the folder in it, written under the
state dir, never inside the folder. It comes before the record: a store
with no fence has no record, so the starter never sees it.

The record is the memory. atom hands on only what followed `--`, so a
plain `atom store maintainer on STORE` comes here with no `--repo`: a store that
has a record keeps its record's folder, repository and agent, and a
`--repo` or `--agent` that differs from the record is refused, since off
then on is how a seat moves. Every line that says to run it again says
atom's whole line, the words after `--` too.

`off` removes the six rules, closes a live seat through the idle close,
and removes the record, the fence and the start file. The folder, a clone
of the repository when there is one, stays.

Exit 0: done. Exit 1: a part failed; every line of it is on stderr, the
summary last, naming what to mend and that a rerun finishes. Exit 2: a
usage error.
"""

from __future__ import annotations

import argparse
import contextlib
import fnmatch
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

from sessiontools import role_settings, settings, snapshot
from sessiontools.maintainer import fence, seat_status, trust

#: The pager rules of a maintainer seat, in order: the first match wins.
RULES: tuple[str, ...] = (
    "ride atom-type:ask from:{store}+maintainer@*",
    "wake atom-type:ask askee:{store}",
    "wake atom-type:ask askee:{store}+maintainer",
    "ride atom-type:ask askee:*",
    "wake atom-type:ask to:{store}@*",
    "wake atom-type:ask to:{store}+ask@*",
)

#: The four times the agent file must name, as (block, key).
TIMES: tuple[tuple[str, str], ...] = (
    (role_settings.MAINTAINER, role_settings.START_MIN),
    (role_settings.MAINTAINER, role_settings.ANSWER_MIN),
    (role_settings.IDLE, role_settings.NUDGE_MIN),
    (role_settings.IDLE, role_settings.CLOSE_MIN),
)

#: The seat's agent when neither `--agent` nor a record names one.
AGENT = "maintainer"

#: Pager's "nothing to remove" exit for `rule remove`.
PAGER_NOTHING = 3

EPILOG = """\
on: the agent's four times, the six pager rules, the seat's folder (under
the agent's home; a clone of --repo when one is given), its fence (under the
state dir), the record, the start file, then Claude Code's trust of the
folder. A store with a record keeps its folder, repository and agent: a
--repo or --agent that differs is exit 1 with how to move the seat (off,
then on). A folder that is the home folder or above it, or reaches a
secret folder, is exit 1 before any part.
off: the six rules go, a live seat is closed, the record, the fence and
the start file go.
Exit 0: done. Exit 1: a part failed (stderr says what to mend; a rerun
finishes). Exit 2: a usage error."""


class Failed(Exception):
    """A part failed; its lines go to stderr, the last one the summary."""

    def __init__(self, *lines: str) -> None:
        super().__init__(lines[-1] if lines else "")
        self.lines = [line for line in lines if line]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="session maintainer changed", epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Set up (on) or take down (off) STORE's maintainer seat.")
    p.add_argument("store", metavar="STORE", help="the store, e.g. atomkit")
    p.add_argument("action", metavar="ACTION", choices=("on", "off"), help="on or off")
    p.add_argument("--repo", metavar="PATH", default=None,
                   help="the store's repository: the seat works in a clone of it "
                        "(default: the record's)")
    p.add_argument("--agent", metavar="NAME", default=None,
                   help=f"the seat's agent (default: the record's, else {AGENT})")
    return p


def rules(store: str) -> list[str]:
    """The six rule lines for STORE, in order."""
    return [rule.format(store=store) for rule in RULES]


def run_pager(args: list[str], env: Mapping[str, str] | None = None) -> tuple[int, str]:
    """`pager ARGS...` from PATH: its exit, and its stdout and stderr joined.
    The one place pager is run."""
    env = os.environ if env is None else env
    try:
        done = subprocess.run(["pager", *args], check=False, capture_output=True,
                              text=True, env=dict(env), stdin=subprocess.DEVNULL)
    except OSError as e:
        return 127, f"pager: {e}\n"
    return done.returncode, done.stdout + done.stderr


def reap_now(short: str, env: Mapping[str, str] | None = None) -> tuple[int, str]:
    """The idle close of the seat SHORT, now: its exit and what it printed.
    The one place reap is run."""
    from sessiontools import reap
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            code = reap.main(["--class", "idle", "--now", "--yes", short])
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
    return code, out.getvalue()


def record_path(store: str, env: Mapping[str, str] | None = None) -> Path:
    return snapshot.state_dir(env) / "maintainer" / f"{store}.json"


class RecordError(Exception):
    """The record is there and is not the JSON object `on` wrote."""


def load_record(store: str, env: Mapping[str, str] | None = None) -> dict | None:
    """STORE's record; None when there is no file. RecordError when the
    file is there and cannot be read as a JSON object, or its folder, repo
    or agent is neither text nor null: `on` never takes a broken record for
    none, or it would set the seat up somewhere else."""
    path = record_path(store, env)
    if not os.path.lexists(path):
        return None
    try:
        data = json.loads(path.read_text())
    except (OSError, UnicodeDecodeError) as e:
        raise RecordError(getattr(e, "strerror", None) or str(e)) from None
    except ValueError as e:
        raise RecordError(f"not JSON: {e}") from None
    if not isinstance(data, dict):
        raise RecordError("not a JSON object")
    for key in ("folder", "repo", "agent"):
        if data.get(key) is not None and not isinstance(data[key], str):
            raise RecordError(f"its {key} is not text")
    return data


def read_record(store: str, env: Mapping[str, str] | None = None) -> dict | None:
    """STORE's record, or None when there is none or it is not an object."""
    try:
        return load_record(store, env)
    except RecordError:
        return None


def folder_for(store: str, repo: Path | None, env: Mapping[str, str] | None = None) -> Path:
    """The seat's folder: under the agent home, whatever the repo. REPO is
    kept in the signature and unused: a clone of it lives there."""
    del repo
    return settings.agent_home("maintainer", env) / store


#: The config keys a clean clone may hold: fnmatch patterns, compared
#: lowercased. `remote.origin.url` is here only because the starter's fetch
#: names the repository by its path and never reads it.
CLEAN_KEYS: tuple[str, ...] = (
    "core.repositoryformatversion", "core.filemode", "core.bare",
    "core.logallrefupdates", "core.ignorecase", "core.precomposeunicode",
    "core.symlinks", "remote.origin.url", "remote.origin.fetch",
    "branch.*.remote", "branch.*.merge", "user.name", "user.email",
    "commit.gpgsign",
)

#: What `_origin` sets as the fetch of a clone that has none.
ORIGIN_FETCH = "+refs/heads/*:refs/remotes/origin/*"


def _config(folder: Path, repo: Path) -> list[str]:
    """`git -C REPO config --file FOLDER/.git/config --no-includes`: git
    never runs with FOLDER as its repository."""
    return ["-C", str(repo), "config", "--file", str(folder / ".git" / "config"),
            "--no-includes"]


def unclean(folder: Path, repo: Path, env: Mapping[str, str]) -> list[str]:
    """Why FOLDER's git folder is not clean, one short text each; [] when
    it is. The config is read through REPO's git, the rest as files."""
    dot = folder / ".git"
    if os.path.islink(dot) or not dot.is_dir():
        return [f"{dot} is not a directory"]
    why: list[str] = []
    # A git folder holds HEAD, objects and refs; without them git takes
    # FOLDER itself for a bare repository and reads FOLDER/config.
    why += [f".git/{name} is missing" for name in ("HEAD", "objects", "refs")
            if not os.path.lexists(dot / name)]
    if all(os.path.lexists(folder / name) for name in ("HEAD", "objects", "refs")):
        why.append(f"{folder} holds HEAD, objects and refs: it reads as a bare repository")
    done = _git([*_config(folder, repo), "--list"], env)
    if done.returncode != 0:
        last = (done.stderr.strip().splitlines() or [""])[-1]
        why.append("its config cannot be read" + (f" ({last})" if last else ""))
    else:
        for text in done.stdout.splitlines():
            key = text.split("=", 1)[0].lower()
            if not any(fnmatch.fnmatchcase(key, pat) for pat in CLEAN_KEYS):
                why.append(f"config key {key}")
    hooks = dot / "hooks"
    try:
        names = sorted(os.listdir(hooks)) if hooks.is_dir() else []
    except OSError as e:
        why.append(f".git/hooks cannot be read ({e.strerror or e})")
        names = []
    why += [f"hook {name}" for name in names if not name.endswith(".sample")]
    for name in ("commondir", "config.worktree"):
        if os.path.lexists(dot / name):
            why.append(f".git/{name} exists")
    return why


def _origin(folder: Path, repo: Path, env: Mapping[str, str]) -> bool:
    """Point a clean clone's origin at REPO; True when it wrote anything. A
    write git refuses is Failed, with git's own words."""
    base = _config(folder, repo)
    wrote = False

    def put(key: str, value: str) -> None:
        done = _git([*base, key, value], env)
        if done.returncode != 0:
            raise Failed((done.stdout + done.stderr).rstrip("\n"),
                         f"git could not set {key} in {folder / '.git' / 'config'}")

    url = _git([*base, "--get", "remote.origin.url"], env)
    if url.returncode != 0 or url.stdout.strip() != str(repo):
        put("remote.origin.url", str(repo))
        wrote = True
    fetch = _git([*base, "--get-all", "remote.origin.fetch"], env)
    if fetch.returncode != 0 or not fetch.stdout.strip():
        put("remote.origin.fetch", ORIGIN_FETCH)
        wrote = True
    return wrote


def _uv_sync(folder: Path, env: Mapping[str, str]) -> str | None:
    """`uv sync -q` in FOLDER: None when it passed, else why not."""
    try:
        done = subprocess.run(["uv", "sync", "-q"], cwd=folder, check=False,
                              capture_output=True, text=True, env=dict(env),
                              stdin=subprocess.DEVNULL)
    except OSError as e:
        return f"uv sync failed (exit 127): {e}"
    if done.returncode == 0:
        return None
    last = ((done.stderr + done.stdout).strip().splitlines() or [""])[-1]
    return f"uv sync failed (exit {done.returncode}): {last}"


# ---------- helpers ------------------------------------------------------------

def _git(args: list[str], env: Mapping[str, str],
         timeout: float | None = None) -> subprocess.CompletedProcess:
    """`git ARGS...`. The one place git is run. A TIMEOUT that runs out is
    exit 124."""
    try:
        return subprocess.run(["git", *args], check=False, capture_output=True, text=True,
                              env=dict(env), stdin=subprocess.DEVNULL, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(["git", *args], 124, "",
                                           f"timed out after {timeout} s")


def _write_atomic(path: Path, text: str) -> None:
    """TEXT into PATH through a temp file beside it, then a rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def command(store: str, action: str, repo: Path | None = None, agent: str = AGENT) -> str:
    """atom's line for STORE and ACTION, whole, as a shell takes it: the
    words after `--` are this hook's, and atom hands on none it was not
    given."""
    words = ["atom", "store", "maintainer", action, store]
    extra = [] if repo is None else ["--repo", str(repo)]
    if agent != AGENT:
        extra += ["--agent", agent]
    return shlex.join(words + (["--", *extra] if extra else []))


def _again(store: str, action: str, repo: Path | None = None, agent: str = AGENT) -> str:
    return f"then run {command(store, action, repo, agent)} again"


def _same(a: Path, b: Path) -> bool:
    try:
        return os.path.realpath(a) == os.path.realpath(b)
    except OSError:
        return False


# ---------- on, part by part ---------------------------------------------------

def _times(store: str, agent: str, env: Mapping[str, str], again: str) -> str:
    try:
        found = settings.agent_settings(agent, env)
    except settings.SettingsError as e:
        raise Failed(f"{store}: {e}",
                     f"{store}: agent {agent}'s settings cannot be read; mend its file, "
                     f"{again}") from None
    where = settings.agent_config(agent, env)
    if found is None:
        raise Failed(f"{store}: agent {agent} has no settings: block at {where}; add the "
                     f"four times to it, {again}")
    where, tree = found
    tool = tree.get(role_settings.TOOL)
    missing = []
    for block, key in TIMES:
        node = tool.get(block) if isinstance(tool, dict) else None
        if not isinstance(node, dict) or key not in node:
            missing.append(f"{role_settings.TOOL}.{block}.{key}")
    if missing:
        raise Failed(f"{store}: {where} does not set {', '.join(missing)}; add "
                     f"{'it' if len(missing) == 1 else 'them'} to its settings: block, "
                     f"{again}")
    return "DONE times"


def _rules_on(store: str, env: Mapping[str, str], again: str) -> str:
    seat = seat_status.seat_of(store)
    for rule in rules(store):
        code, text = run_pager(["rule", "add", rule, "--seat", "--for", seat], env)
        if code != 0:
            raise Failed(text.rstrip("\n"),
                         f"{store}: pager refused rule {rule!r} for {seat} (exit {code}); "
                         f"mend that, {again}")
    return "did rules"


def _folder(store: str, folder: Path, repo: Path | None, env: Mapping[str, str],
            again: str) -> str:
    if repo is None:
        if folder.is_dir():
            return "DONE folder"
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise Failed(f"{store}: cannot make {folder}: {e}; mend that, "
                         f"{again}") from None
        return "did folder"
    probe = _git(["-C", str(repo), "rev-parse", "--git-dir"], env)
    if probe.returncode != 0:
        raise Failed(probe.stderr.rstrip("\n"),
                     f"{store}: {repo} is not a git repository; mend --repo, "
                     f"{again}")
    empty = folder.is_dir() and not folder.is_symlink() and not any(folder.iterdir())
    if not os.path.lexists(folder) or empty:
        folder.parent.mkdir(parents=True, exist_ok=True)
        done = _git(["clone", "-q", "--no-recurse-submodules", str(repo), str(folder)], env)
        if done.returncode != 0:
            raise Failed((done.stdout + done.stderr).rstrip("\n"),
                         f"{store}: git clone {repo} {folder} failed; mend that, {again}")
        exclude = folder / ".git" / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        old = exclude.read_text() if exclude.is_file() else ""
        with open(exclude, "a") as f:
            f.write(("" if not old or old.endswith("\n") else "\n") + ".scratch/\n")
        if (folder / "uv.lock").is_file():
            failed = _uv_sync(folder, env)
            if failed:
                return f"did folder ({failed})"
        return "did folder"
    dot = folder / ".git"
    why = unclean(folder, repo, env) if dot.is_dir() and not dot.is_symlink() \
        else [f"{dot} is not a directory"]
    if not why:
        try:
            wrote = _origin(folder, repo, env)
        except Failed as e:
            raise Failed(*e.lines[:-1], f"{store}: {e.lines[-1]}; mend that, {again}") from None
        if wrote:
            return f"did folder: origin set to {repo}"
        return "DONE folder"
    raise Failed(f"{store}: {folder} is there and is not a clean clone: "
                 f"{'; '.join(why)}. Nothing is written; move it away, {again}")


def _fence(store: str, folder: Path, agent: str, env: Mapping[str, str], again: str) -> str:
    """STORE's fence: AGENT's template with FOLDER in it, under the state
    dir. Nothing is written inside the folder."""
    try:
        wrote = fence.write(store, fence.render_checked(fence.load_template(agent, env), folder), env)
    except fence.FenceError as e:
        raise Failed((str(e).splitlines() or [""])[0],
                     f"{store}: its fence could not be written; mend that, {again}") from None
    return "did fence" if wrote else "DONE fence"


def _record(store: str, folder: Path, repo: Path | None, agent: str,
            env: Mapping[str, str]) -> str:
    want = {"store": store, "folder": str(folder),
            "repo": None if repo is None else str(repo), "agent": agent}
    old = read_record(store, env)
    if old is not None and {k: old.get(k) for k in want} == want and old.get("at"):
        return "DONE record"
    at = (old.get("at") if old is not None else None) or \
        datetime.now().astimezone().isoformat(timespec="seconds")
    _write_atomic(record_path(store, env), json.dumps({**want, "at": at}, indent=2) + "\n")
    return "did record"


def _start_cleared(store: str, env: Mapping[str, str]) -> str:
    """Clear a failed start: its window closed when it is dead, its start
    file removed (one that cannot be read too). Never Failed."""
    from sessiontools.maintainer import start  # start imports this module
    if not os.path.lexists(start.start_path(store, env)):
        return "DONE start file"
    try:
        file = start.read_start(store, env)
    except start.StartFileError:
        file = None
    closed = None
    if file is not None and isinstance(file.window, str) \
            and start.window_dead(file.window, env) and start.close_window(file.window, env):
        closed = file.window
    start.remove_start(store, env)
    return f"did start file (closed its dead window {closed})" if closed else "did start file"


def _trust(store: str, folder: Path, env: Mapping[str, str], again: str) -> str:
    if trust.trusted(folder, env):
        return "DONE trust"
    return f"LATER trust: Claude Code trusts {folder} at its seat's first start"


def _text(record: dict, key: str) -> str | None:
    """A record's folder, repo or agent: its text, or None for null, empty
    or not there. load_record lets no other value through."""
    return record.get(key) or None


def plan(store: str, repo: Path | None, agent: str | None,
         env: Mapping[str, str]) -> tuple[Path, Path | None, str]:
    """(folder, repository, agent) for `on`. A store with a record keeps
    its record's three: atom hands on only what followed `--`, so a plain
    `atom store maintainer on STORE` must not move the seat. A REPO or AGENT that
    differs from the record is Failed, with how to move it. A store with no
    record takes what it was given: a folder under the agent home, a clone
    of REPO when one is given. A record with no repo takes a given REPO
    and keeps its folder and agent."""
    path = record_path(store, env)
    try:
        old = load_record(store, env)
    except RecordError as e:
        raise Failed(f"{store}: its record {path} cannot be read ({e}); mend it or move it "
                     f"away, {_again(store, 'on', repo, agent or AGENT)}") from None
    if old is None:
        return folder_for(store, repo, env), repo, agent or AGENT
    was_repo = Path(_text(old, "repo")) if _text(old, "repo") else None
    was_agent = _text(old, "agent") or AGENT
    folder = Path(_text(old, "folder")) if _text(old, "folder") else \
        folder_for(store, was_repo, env)
    where = f"{folder}, " + ("with no repository" if was_repo is None
                             else f"a clone of {was_repo}")
    move = f"{command(store, 'off')}, then "
    if repo is not None and was_repo is None:
        was_repo = repo                   # a record with no repo takes one
    if repo is not None and not _same(repo, was_repo):
        raise Failed(f"{store}: its seat is set up in {where}; --repo {repo} would move "
                     f"it. Nothing is changed. To move it: {move}"
                     f"{command(store, 'on', repo, agent or was_agent)}")
    if agent is not None and agent != was_agent:
        raise Failed(f"{store}: its seat is set up in {where}, for agent {was_agent}; "
                     f"--agent {agent} would change it. Nothing is changed. To change it: "
                     f"{move}{command(store, 'on', was_repo, agent)}")
    return folder, was_repo, was_agent


def on(store: str, repo: Path | None, agent: str | None, env: Mapping[str, str]) -> int:
    try:
        folder, repo, agent = plan(store, repo, agent, env)
    except Failed as e:
        return _fail(e)
    # Before the first part: a folder that cannot be a fence's is never made.
    why = fence.folder_problem(folder)
    if why is not None:
        return _fail(Failed(f"{store}: {folder} cannot be a fence's folder: {why}. "
                            "Nothing is changed."))
    again = _again(store, "on", repo, agent)
    parts = (
        lambda: _times(store, agent, env, again),
        lambda: _rules_on(store, env, again),
        lambda: _folder(store, folder, repo, env, again),
        lambda: _fence(store, folder, agent, env, again),
        lambda: _record(store, folder, repo, agent, env),
        lambda: _start_cleared(store, env),
        lambda: _trust(store, folder, env, again),
    )
    return _run(parts)


# ---------- off ----------------------------------------------------------------

def _rules_off(store: str, env: Mapping[str, str]) -> str:
    seat = seat_status.seat_of(store)
    for rule in rules(store):
        code, text = run_pager(["rule", "remove", rule, "--seat", "--for", seat], env)
        if code not in (0, PAGER_NOTHING):
            raise Failed(text.rstrip("\n"),
                         f"{store}: pager could not remove rule {rule!r} for {seat} "
                         f"(exit {code}); mend that, {_again(store, 'off')}")
    return "did rules"


def _seat_off(store: str, env: Mapping[str, str]) -> str:
    row = seat_status.live_seat(store, env)
    if row is None:
        return "DONE seat"
    _code, text = reap_now(row.short, env)
    again = seat_status.live_seat(store, env)
    if again is not None:
        raise Failed(text.rstrip("\n"),
                     f"{store}: its seat {again.short} is kept (unsaved work or a running "
                     f"job); the idle close will take it, or mend it and run atom store "
                     f"maintainer off {store} again")
    return "did seat"


def _record_off(store: str, env: Mapping[str, str]) -> str:
    path = record_path(store, env)
    if not os.path.lexists(path):
        return "DONE record"
    path.unlink()
    return "did record"


def _fence_off(store: str, env: Mapping[str, str]) -> str:
    return "did fence" if fence.remove(store, env) else "DONE fence"


def _start_off(store: str, env: Mapping[str, str]) -> str:
    from sessiontools.maintainer import start  # start imports this module
    return "did start file" if start.remove_start(store, env) else "DONE start file"


def off(store: str, env: Mapping[str, str]) -> int:
    return _run((
        lambda: _rules_off(store, env),
        lambda: _seat_off(store, env),
        lambda: _record_off(store, env),
        lambda: _fence_off(store, env),
        lambda: _start_off(store, env),
    ))


def _fail(e: Failed) -> int:
    """A failure's lines on stderr, the summary last; exit 1."""
    sys.stdout.flush()
    for text in e.lines:
        print(text, file=sys.stderr)
    return 1


def _run(parts) -> int:
    for part in parts:
        try:
            line = part()
        except Failed as e:
            return _fail(e)
        print(line, flush=True)
    return 0


def main(argv: list[str], env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    a = build_parser().parse_args(argv)
    if a.action == "off":
        return off(a.store, env)
    # Absolute: the folder and the record are named from it, and atom runs
    # the hook from whatever folder its caller stood in.
    repo = Path(os.path.abspath(os.path.expanduser(a.repo))) if a.repo else None
    return on(a.store, repo, a.agent, env)
