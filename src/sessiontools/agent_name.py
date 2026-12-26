"""An agent's name as we show it: the carrier plugin's scope stripped.

`session start` hands a named agent to Claude Code as a one-agent plugin
called `session-agent-<name>` (`start.context.write_agent_plugin_dir`), and
Claude Code scopes every plugin agent `<plugin>:<name>`. So a seat the
launcher started reports its agent as `session-agent-NAME:NAME`: in its
session file's `agent`, in its transcript's `agentName` / `agentSetting`,
and in hooks' `agent_type`.

`plain_agent_name` strips that ONE scope, the rule the shipped status line
applies (`statusline/statusline.sh`, `sub("^session-agent-[^:]*:"; "")`).
Any other plugin's scope (`x:y`) is someone else's name and stays as it is.
"""

from __future__ import annotations

import re

#: The carrier plugin's name is this prefix and the agent's name.
CARRIER_PLUGIN_PREFIX = "session-agent-"

_CARRIER_SCOPE = re.compile(r"^" + re.escape(CARRIER_PLUGIN_PREFIX) + r"[^:]*:")


def plain_agent_name(name: str) -> str:
    """`name` with a leading `session-agent-<anything>:` removed, once;
    every other name exactly as it came."""
    return _CARRIER_SCOPE.sub("", name, count=1)
