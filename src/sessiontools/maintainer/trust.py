"""Whether Claude Code trusts a folder: read only, never written.

Claude Code keeps a folder's trust in its global config
(`sessiontools.compact_point.global_config`) as
`projects[P]["hasTrustDialogAccepted"] is True`. Measured on a linked
worktree: the yes is stored under the MAIN repository's root, not under
the worktree's own path. So a folder is trusted when its own entry says
so, or, inside a repository, when the entry of the folder that holds the
repository's common git dir says so.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Mapping
from pathlib import Path

from sessiontools import compact_point

TRUST_KEY = "hasTrustDialogAccepted"


def _projects(env: Mapping[str, str]) -> dict:
    """The config's `projects` map; empty when the file is missing,
    unreadable, not JSON, or not an object."""
    try:
        data = json.loads(compact_point.global_config(env).read_text())
    except (OSError, UnicodeDecodeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    projects = data.get("projects")
    return projects if isinstance(projects, dict) else {}


def main_root(folder: Path, env: Mapping[str, str] | None = None) -> Path | None:
    """The folder holding FOLDER's repository's common git dir (the main
    repository's root), or None when FOLDER is in no repository."""
    env = os.environ if env is None else env
    try:
        done = subprocess.run(
            ["git", "-C", str(folder), "rev-parse", "--path-format=absolute",
             "--git-common-dir"],
            check=False, capture_output=True, text=True, env=dict(env),
            stdin=subprocess.DEVNULL)
    except OSError:
        return None
    out = done.stdout.strip()
    if done.returncode != 0 or not out:
        return None
    return Path(out).parent


def trusted(folder: Path, env: Mapping[str, str] | None = None) -> bool:
    """Claude Code has stored a yes for FOLDER, or for its main repository."""
    env = os.environ if env is None else env
    projects = _projects(env)
    if not projects:
        return False
    keys = [str(folder)]
    root = main_root(folder, env)
    if root is not None:
        keys.append(str(root))
    for key in keys:
        entry = projects.get(key)
        if isinstance(entry, dict) and entry.get(TRUST_KEY) is True:
            return True
    return False
