"""plain_agent_name: the carrier plugin's scope stripped, nothing else (ST-333)."""

from __future__ import annotations

import pytest

from sessiontools.agent_name import CARRIER_PLUGIN_PREFIX, plain_agent_name


@pytest.mark.parametrize(("name", "plain"), [
    ("session-agent-scout:scout", "scout"),
    ("session-agent-worker:worker", "worker"),
    ("session-agent-:scout", "scout"),              # the rule's `[^:]*` takes none too
    ("session-agent-a:b:c", "b:c"),                 # one scope, once
])
def test_the_carrier_scope_goes(name, plain):
    assert plain_agent_name(name) == plain


@pytest.mark.parametrize("name", [
    "scout",
    "",
    "other-plugin:scout",                           # another plugin's scope stays
    "x:y",
    "my-session-agent-x:y",                         # anchored at the start
    "session-agent-scout",                          # no scope to strip
    "sessiontools+st-26.worker.cafe0026",
])
def test_any_other_name_is_unchanged(name):
    assert plain_agent_name(name) == name


def test_the_prefix_is_the_carriers_plugin_name():
    """The launcher names the carrier plugin with this prefix; the strip
    keys on the same constant, so the two cannot drift."""
    from sessiontools.start import context
    assert context.CARRIER_PLUGIN_PREFIX is CARRIER_PLUGIN_PREFIX == "session-agent-"
