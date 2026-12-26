"""`session maintainer install`, the hook files it links, and the agent
folder it links.

Every hooks folder here is under tmp_path, named by `$ATOMNOTE_HOOKS` (or
the two fallbacks, read from a hand-built env); nothing reads or writes the
live `~/.config`. The agent folder's links are under a tmp_path HOME, and
`$AGENTS_DIR` under tmp_path when a test sets it. The hook files are run
with a fake `session` on PATH.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from sessiontools.maintainer import install

HOOKS = install.FILES / "hooks"
NAMES = ("privileged", "maintainer-changed", "seat-status", "folder-trust")
SUB = {"privileged": "privileged", "seat-status": "seat-status", "folder-trust": "folder-trust", "maintainer-changed": "changed"}


def _env(tmp_path: Path) -> dict[str, str]:
    return {"ATOMNOTE_HOOKS": str(tmp_path / "hooks"), "HOME": str(tmp_path / "home")}


def _tree(root: Path) -> dict[str, tuple]:
    """Every path under ROOT, with what it is and where a link points."""
    if not os.path.lexists(root):
        return {}
    out = {}
    for p in sorted([root, *root.rglob("*")]):
        st = p.lstat()
        out[str(p)] = (stat.S_IFMT(st.st_mode), st.st_mtime_ns,
                       os.readlink(p) if p.is_symlink() else None)
    return out


# ---------- hooks_dir ----------------------------------------------------------

def test_hooks_dir_is_atomnote_hooks_first(tmp_path):
    env = {"ATOMNOTE_HOOKS": str(tmp_path / "a"), "XDG_CONFIG_HOME": str(tmp_path / "x"),
           "HOME": str(tmp_path / "h")}
    assert install.hooks_dir(env) == tmp_path / "a"


def test_hooks_dir_reads_a_tilde_as_atom_does(tmp_path, monkeypatch):
    """`~/hk` is HOME/hk, never a folder named `~` under the cwd: atom
    expands it, so install must, or the two look in different folders."""
    monkeypatch.chdir(tmp_path)
    env = {"ATOMNOTE_HOOKS": " ~/hk ", "HOME": str(tmp_path / "h")}
    assert install.hooks_dir(env) == tmp_path / "h" / "hk"
    assert install.main([], env) == 0
    assert (tmp_path / "h" / "hk" / "privileged").is_symlink()
    assert not os.path.lexists(tmp_path / "~")


def test_hooks_dir_of_a_blank_value_is_the_next_source(tmp_path):
    env = {"ATOMNOTE_HOOKS": " ", "XDG_CONFIG_HOME": str(tmp_path / "x"),
           "HOME": str(tmp_path / "h")}
    assert install.hooks_dir(env) == tmp_path / "x" / "atomnote" / "hooks"


def test_hooks_dir_is_xdg_config_home_next(tmp_path):
    env = {"ATOMNOTE_HOOKS": "", "XDG_CONFIG_HOME": str(tmp_path / "x"),
           "HOME": str(tmp_path / "h")}
    assert install.hooks_dir(env) == tmp_path / "x" / "atomnote" / "hooks"


def test_hooks_dir_is_home_config_last(tmp_path):
    env = {"XDG_CONFIG_HOME": "", "HOME": str(tmp_path / "h")}
    assert install.hooks_dir(env) == tmp_path / "h" / ".config" / "atomnote" / "hooks"


def test_hook_rows_are_each_hook_to_its_file(tmp_path):
    env = _env(tmp_path)
    assert install.hook_rows(env) == [(tmp_path / "hooks" / n, HOOKS / n) for n in NAMES]


# ---------- the agent folder's rows ----------------------------------------------

AGENT_DIR = install.FILES / "agent"


def _config(tmp_path: Path) -> Path:
    """The agent leaf's config/ on a fresh host whose HOME is tmp_path/home."""
    return tmp_path / "home" / ".sessionkit" / "tools" / "state" / "agent" / "config"


def _agents_dir_env(tmp_path: Path) -> dict[str, str]:
    return {**_env(tmp_path), "AGENTS_DIR": str(tmp_path / "agents")}


def _flat(tmp_path: Path) -> Path:
    """The launcher's folder beside the agent leaf, as the move to the leaf
    left the old flat one: there `../agent/config/NAME` names an agent."""
    return _config(tmp_path).parent.parent / "agents"


def _flat_env(tmp_path: Path) -> dict[str, str]:
    return {**_env(tmp_path), "AGENTS_DIR": str(_flat(tmp_path))}


BESIDE = "../agent/config/maintainer"


def test_agent_rows_on_a_host_with_no_agents_dir_and_no_old_folder(tmp_path):
    env = _env(tmp_path)
    assert install.agent_rows(env) == [(_config(tmp_path) / "maintainer", AGENT_DIR)]


def test_agent_rows_with_agents_dir_another_folder(tmp_path):
    """The launcher's row links to the config row's LINK, by a relative
    path: one link names the package."""
    env = _agents_dir_env(tmp_path)
    there = os.path.relpath(os.path.realpath(_config(tmp_path)) + "/maintainer",
                            os.path.realpath(tmp_path / "agents"))
    assert not os.path.isabs(there)
    assert install.agent_rows(env) == [(_config(tmp_path) / "maintainer", AGENT_DIR),
                                       (tmp_path / "agents" / "maintainer", Path(there))]


def test_the_launchers_row_beside_the_agent_leaf_is_the_moves_own_link(tmp_path):
    env = _flat_env(tmp_path)
    assert install.agent_rows(env)[1] == (_flat(tmp_path) / "maintainer", Path(BESIDE))


def test_agent_rows_with_agents_dir_the_config_folder_is_one(tmp_path):
    env = {**_env(tmp_path), "AGENTS_DIR": str(_config(tmp_path))}
    assert install.agent_rows(env) == [(_config(tmp_path) / "maintainer", AGENT_DIR)]


def test_agents_dir_a_link_to_the_config_folder_is_one_row_and_installs(tmp_path, capsys):
    """One folder by two names: a second row there would be the first
    row's own link, seen by the folder's other name."""
    config = _config(tmp_path)
    config.mkdir(parents=True)
    (tmp_path / "agents").symlink_to(config)
    env = _agents_dir_env(tmp_path)
    assert install.agent_rows(env) == [(config / "maintainer", AGENT_DIR)]
    assert install.main([], env) == 0
    assert os.readlink(config / "maintainer") == str(AGENT_DIR)
    capsys.readouterr()
    before = _tree(tmp_path)
    assert install.main([], env) == 0                     # and a rerun keeps it
    assert _tree(tmp_path) == before
    assert capsys.readouterr().out.splitlines()[-2] == f"kept: {config / 'maintainer'} -> {AGENT_DIR}"


def test_links_are_the_hooks_the_agent_then_the_job(tmp_path):
    env = _agents_dir_env(tmp_path)
    assert install.links(env) == (install.hook_rows(env) + install.agent_rows(env)
                                  + install.job_rows(env))
    assert len(install.links(env)) == len(NAMES) + 2 + 1


# ---------- the job's row ------------------------------------------------------

JOB = install.FILES / "post-new" / "maintainer-start"


def _job_link(tmp_path: Path) -> Path:
    return tmp_path / "home" / ".sessionkit" / "mail" / "post-new.d" / "60-maintainer-start"


def test_job_rows_are_the_one_job_under_envs_home(tmp_path):
    env = _env(tmp_path)
    assert install.job_rows(env) == [(_job_link(tmp_path), JOB)]


# ---------- install ------------------------------------------------------------

HOSTS = {"plain": _env, "agents-dir": _agents_dir_env, "flat": _flat_env}


@pytest.mark.parametrize("host", HOSTS)
def test_a_first_install_links_every_row(tmp_path, capsys, host):
    env = HOSTS[host](tmp_path)
    rows = install.links(env)
    assert install.main([], env) == 0
    out = capsys.readouterr().out.splitlines()
    assert out == [f"linked: {link} -> {target}" for link, target in rows]
    for link, target in rows:
        assert link.is_symlink() and os.readlink(link) == str(target)


@pytest.mark.parametrize("host", HOSTS)
def test_after_an_install_the_agent_is_found(tmp_path, capsys, host):
    from sessiontools import settings
    from sessiontools.start import agents
    env = HOSTS[host](tmp_path)
    assert install.main([], env) == 0
    md = settings.agent_config("maintainer", env)
    assert md.is_file() and md.read_bytes() == (AGENT_DIR / "maintainer.md").read_bytes()
    found = agents.resolve_agent("maintainer", environ=env)
    assert Path(found.file).read_bytes() == md.read_bytes()
    assert Path(found.file).parent == Path(agents.agents_root(env)) / "maintainer"


def test_a_flat_folder_that_holds_the_moves_link_already_is_kept(tmp_path, capsys):
    """A host an older install linked: the flat folder's link names the
    config link, which is gone or not made yet. It is kept as it is, and
    the agent is found through it once the config row is linked."""
    from sessiontools.start import agents
    env = _flat_env(tmp_path)
    flat = _flat(tmp_path) / "maintainer"
    flat.parent.mkdir(parents=True)
    flat.symlink_to(BESIDE)
    assert install.main([], env) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[-3:] == [f"linked: {_config(tmp_path) / 'maintainer'} -> {AGENT_DIR}",
                        f"kept: {flat} -> {BESIDE}",
                        f"linked: {_job_link(tmp_path)} -> {JOB}"]
    assert os.readlink(flat) == BESIDE
    found = agents.resolve_agent("maintainer", environ=env)
    assert Path(found.file).read_bytes() == (AGENT_DIR / "maintainer.md").read_bytes()


def test_a_first_install_on_a_flat_host_writes_the_relative_link(tmp_path, capsys,
                                                                 monkeypatch):
    """Read from the link's own folder, never from where the caller stands."""
    from sessiontools.start import agents
    monkeypatch.chdir(tmp_path)
    env = _flat_env(tmp_path)
    assert install.main([], env) == 0
    assert os.readlink(_flat(tmp_path) / "maintainer") == BESIDE
    assert os.readlink(_config(tmp_path) / "maintainer") == str(AGENT_DIR)
    found = agents.resolve_agent("maintainer", environ=env)
    assert Path(found.file).read_bytes() == (AGENT_DIR / "maintainer.md").read_bytes()
    assert not os.path.lexists(tmp_path / "agent")       # nothing made under the cwd


def test_a_launcher_folder_that_is_itself_a_link_gets_a_link_that_resolves(tmp_path):
    """A relative link is read from where its folder really is."""
    from sessiontools.start import agents
    real = tmp_path / "elsewhere" / "deep" / "agents"
    real.mkdir(parents=True)
    (tmp_path / "agents").symlink_to(real)
    env = _agents_dir_env(tmp_path)
    assert install.main([], env) == 0
    assert (real / "maintainer" / "maintainer.md").is_file()
    found = agents.resolve_agent("maintainer", environ=env)
    assert Path(found.file).read_bytes() == (AGENT_DIR / "maintainer.md").read_bytes()
    assert install.main([], env) == 0                     # and a rerun keeps it


def test_an_old_config_link_is_the_one_refusal_and_the_flat_link_is_not(tmp_path, capsys):
    """The host an older install left: the config link names another
    folder, the flat link names the config link. install replaces nothing,
    so the first is refused; the second is right as it is, and is not."""
    env = _flat_env(tmp_path)
    old = tmp_path / "old" / "maintainer"
    old.mkdir(parents=True)
    config = _config(tmp_path) / "maintainer"
    config.parent.mkdir(parents=True)
    config.symlink_to(old)
    flat = _flat(tmp_path) / "maintainer"
    flat.parent.mkdir(parents=True)
    flat.symlink_to(BESIDE)
    before = _tree(tmp_path)
    assert install.main([], env) == 2
    assert capsys.readouterr() == (
        "", f"refused: {config} is there and is not a link to {AGENT_DIR}\n")
    assert _tree(tmp_path) == before
    config.unlink()                                       # the one step by hand
    assert install.main([], env) == 0
    assert os.readlink(config) == str(AGENT_DIR) and os.readlink(flat) == BESIDE


def test_a_flat_link_that_names_another_place_is_refused(tmp_path, capsys):
    env = _flat_env(tmp_path)
    flat = _flat(tmp_path) / "maintainer"
    flat.parent.mkdir(parents=True)
    flat.symlink_to(AGENT_DIR)                            # absolute, to the package
    assert install.main([], env) == 2
    assert capsys.readouterr() == (
        "", f"refused: {flat} is there and is not a link to {BESIDE}\n")


@pytest.mark.parametrize("host", HOSTS)
def test_a_rerun_keeps_every_row_and_writes_nothing(tmp_path, capsys, host):
    env = HOSTS[host](tmp_path)
    assert install.main([], env) == 0
    capsys.readouterr()
    before = _tree(tmp_path)
    assert install.main([], env) == 0
    assert _tree(tmp_path) == before
    out = capsys.readouterr().out.splitlines()
    assert out == [f"kept: {link} -> {target}" for link, target in install.links(env)]


def test_the_agent_file_missing_is_exit_2_and_nothing_is_written(tmp_path, capsys,
                                                                   monkeypatch):
    files = tmp_path / "files"
    shutil.copytree(install.FILES, files)
    (files / "agent" / "maintainer.md").unlink()
    monkeypatch.setattr(install, "FILES", files)
    env = _env(tmp_path)
    assert install.main([], env) == 2
    assert not os.path.lexists(tmp_path / "hooks")
    assert not os.path.lexists(tmp_path / "home")
    missing = files / "agent" / "maintainer.md"
    assert capsys.readouterr() == ("", f"refused: {missing} is missing\n")


def test_an_agent_link_in_the_way_is_exit_2(tmp_path, capsys):
    env = _env(tmp_path)
    link = _config(tmp_path) / "maintainer"
    link.mkdir(parents=True)
    assert install.main([], env) == 2
    assert not os.path.lexists(tmp_path / "hooks")
    assert capsys.readouterr().err == (f"refused: {link} is there and is not a link "
                                       f"to {AGENT_DIR}\n")


@pytest.mark.parametrize("what", ["file", "other-link", "dangling-link"])
def test_a_thing_in_the_way_is_exit_2_and_nothing_is_written(tmp_path, capsys, what):
    env = _env(tmp_path)
    folder = tmp_path / "hooks"
    folder.mkdir()
    blocker = folder / "seat-status"
    if what == "file":
        blocker.write_text("mine\n")
    elif what == "other-link":
        blocker.symlink_to(HOOKS / "privileged")
    else:
        blocker.symlink_to(tmp_path / "gone")
    before = _tree(folder)
    assert install.main([], env) == 2
    assert _tree(folder) == before                      # privileged was free: still not linked
    assert not os.path.lexists(folder / "privileged")
    out, err = capsys.readouterr()
    assert out == ""
    assert err == f"refused: {blocker} is there and is not a link to {HOOKS / 'seat-status'}\n"
    assert install.main(["--dry-run"], env) == 2       # a dry run refuses the same way: no TODO for it
    out, again = capsys.readouterr()
    assert (out, again) == ("", err) and _tree(folder) == before


def test_a_target_missing_or_not_executable_is_exit_2(tmp_path, capsys, monkeypatch):
    files = tmp_path / "files"
    shutil.copytree(install.FILES, files)
    (files / "hooks" / "privileged").chmod(0o644)
    (files / "hooks" / "seat-status").unlink()
    monkeypatch.setattr(install, "FILES", files)
    env = _env(tmp_path)
    assert install.main([], env) == 2
    assert not os.path.lexists(tmp_path / "hooks")
    assert capsys.readouterr().err.splitlines() == [
        f"refused: {files / 'hooks' / 'privileged'} is not executable",
        f"refused: {files / 'hooks' / 'seat-status'} is missing"]


def test_dry_run_writes_nothing(tmp_path, capsys):
    env = _env(tmp_path)
    rows = install.links(env)
    assert install.main(["--dry-run"], env) == 0
    assert not os.path.lexists(tmp_path / "hooks")
    assert not os.path.lexists(tmp_path / "home")
    assert capsys.readouterr().out.splitlines() == [
        f"TODO link {link} -> {target}" for link, target in rows]
    assert install.main([], env) == 0
    capsys.readouterr()
    before = _tree(tmp_path)
    assert install.main(["--dry-run"], env) == 0
    assert _tree(tmp_path) == before
    assert capsys.readouterr().out.splitlines() == [
        f"DONE link {link} -> {target}" for link, target in rows]


# ---------- the hook files -----------------------------------------------------

@pytest.mark.parametrize("name", NAMES)
def test_each_hook_file_is_executable_sh_that_runs_its_sub_verb(name):
    path = HOOKS / name
    assert stat.S_IMODE(path.stat().st_mode) == 0o755
    lines = path.read_text().splitlines()
    assert lines[0] == "#!/bin/sh"
    assert lines[1].startswith("# ")
    assert lines[2:] == [f'exec session maintainer {SUB[name]} "$@"']


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck is not installed")
@pytest.mark.parametrize("name", NAMES)
def test_each_hook_file_passes_shellcheck(name):
    done = subprocess.run(["shellcheck", str(HOOKS / name)], check=False,
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.parametrize("name", NAMES)
def test_the_hook_runs_session_from_path_with_its_argv(name, tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "argv.log"
    fake = bin_dir / "session"
    fake.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" > "{log}"\nexit 1\n')
    fake.chmod(0o755)
    done = subprocess.run([str(HOOKS / name), "a", "b"], check=False, stdin=subprocess.DEVNULL,
                          env={"PATH": str(bin_dir)}, capture_output=True, text=True)
    assert done.returncode == 1                      # the verb's own exit comes back
    assert log.read_text() == f"maintainer {SUB[name]} a b\n"


@pytest.mark.parametrize("name", NAMES)
def test_with_no_session_on_path_the_hook_exits_127(name, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    done = subprocess.run([str(HOOKS / name)], check=False, stdin=subprocess.DEVNULL,
                          env={"PATH": str(empty)}, capture_output=True, text=True)
    assert done.returncode == 127


# ---------- the job ------------------------------------------------------------

def test_the_job_ships_executable_sh_that_runs_the_starter():
    assert JOB.is_file()
    assert stat.S_IMODE(JOB.stat().st_mode) == 0o755
    lines = JOB.read_text().splitlines()
    assert lines[0] == "#!/bin/sh"
    assert lines[-1] == "exec session maintainer start"


def test_the_job_in_a_bare_environment_finds_session_in_homes_local_bin(tmp_path):
    """As the post-new runner runs it: `env -i`, HOME and a system PATH,
    cwd /. The job adds the install folders to PATH, first of all."""
    home = tmp_path / "home"
    bin_dir = home / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    fake = bin_dir / "session"
    fake.write_text('#!/bin/sh\nprintf "%s\\n" "$*" "$PATH"\n')
    fake.chmod(0o755)
    done = subprocess.run(["/usr/bin/env", "-i", f"HOME={home}", "PATH=/usr/bin:/bin",
                           "/bin/sh", str(JOB)], check=False, cwd="/",
                          stdin=subprocess.DEVNULL, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    argv, path = done.stdout.splitlines()
    assert argv == "maintainer start"
    assert path.startswith(f"{bin_dir}:/opt/homebrew/bin:/usr/local/bin:")


def test_install_links_the_job_and_a_rerun_keeps_it(tmp_path, capsys):
    env = _env(tmp_path)
    assert install.main([], env) == 0
    assert os.readlink(_job_link(tmp_path)) == str(JOB)
    assert capsys.readouterr().out.splitlines()[-1] == f"linked: {_job_link(tmp_path)} -> {JOB}"
    before = _tree(tmp_path)
    assert install.main([], env) == 0
    assert _tree(tmp_path) == before
    assert capsys.readouterr().out.splitlines()[-1] == f"kept: {_job_link(tmp_path)} -> {JOB}"


def test_a_dry_run_prints_the_jobs_todo_and_writes_nothing(tmp_path, capsys):
    env = _env(tmp_path)
    assert install.main(["--dry-run"], env) == 0
    assert f"TODO link {_job_link(tmp_path)} -> {JOB}" in capsys.readouterr().out.splitlines()
    assert not os.path.lexists(tmp_path / "home")


def test_something_in_the_jobs_way_is_exit_2_and_nothing_is_written(tmp_path, capsys):
    env = _env(tmp_path)
    link = _job_link(tmp_path)
    link.parent.mkdir(parents=True)
    link.write_text("mine\n")
    before = _tree(tmp_path)
    assert install.main([], env) == 2
    assert _tree(tmp_path) == before
    assert not os.path.lexists(tmp_path / "hooks")        # not even the hooks' links
    assert capsys.readouterr() == ("", f"refused: {link} is there and is not a link to {JOB}\n")


def test_a_job_file_that_is_not_executable_is_refused(tmp_path, capsys, monkeypatch):
    files = tmp_path / "files"
    shutil.copytree(install.FILES, files)
    job = files / "post-new" / "maintainer-start"
    job.chmod(0o644)
    monkeypatch.setattr(install, "FILES", files)
    env = _env(tmp_path)
    assert install.main([], env) == 2
    assert not os.path.lexists(tmp_path / "hooks")
    assert not os.path.lexists(tmp_path / "home")
    assert capsys.readouterr() == ("", f"refused: {job} is not executable\n")
