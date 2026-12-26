"""A role seat's nine settings keys (`role_settings`) in the `session`
schema: what each takes, what each refuses, and that none has a default.
"""

from __future__ import annotations

import json

import jsonschema
import pytest

from sessiontools import role_settings, settle_settings


def problems(doc: dict) -> list[str]:
    validator = jsonschema.Draft202012Validator(settle_settings.schema())
    return [error.message for error in validator.iter_errors(doc)]


def test_the_ten_keys_are_in_the_session_schema():
    assert problems({"maintainer": {"start_min": 3, "answer_min": 10, "model": "opus",
                                    "atom": "~/bin/atom", "plugin_dirs": ["/a", "b"]},
                     "idle": {"ask_min": 10, "nudge_min": 40, "close_min": 120,
                              "unparked": "keep", "keep_mail_to": "tess"}}) == []
    props = settle_settings.schema()["properties"]
    assert sorted(props["maintainer"]["properties"]) == ["answer_min", "atom", "model",
                                                        "plugin_dirs", "start_min"]
    assert sorted(props["idle"]["properties"]) == ["ask_min", "close_min", "keep_mail_to",
                                                  "nudge_min", "park_close", "unparked"]


@pytest.mark.parametrize("doc", [
    {"idle": {"close_min": 0}}, {"idle": {"close_min": "50"}}, {"idle": {"close_min": 1.5}},
    {"idle": {"nudge_min": True}}, {"idle": {"ask_min": 0}}, {"idle": {"unparked": "maybe"}},
    {"maintainer": {"start_min": -3}}, {"maintainer": {"answer_min": "10"}},
    {"maintainer": {"model": ""}}, {"idle": {"keep_mail_to": ""}},
    {"maintainer": {"atom": ""}}, {"maintainer": {"atom": 3}},
    {"maintainer": {"plugin_dirs": "/a"}}, {"maintainer": {"plugin_dirs": [""]}},
])
def test_a_wrong_value_is_a_problem(doc):
    assert len(problems(doc)) == 1


def test_no_key_has_a_default():
    """A default for idle.close_min would put every seat in the idle class:
    the role's agent file carries them, never the schema or the template."""
    assert '"default"' not in json.dumps(role_settings.properties())
    assert role_settings.dotted(role_settings.IDLE, role_settings.CLOSE_MIN) == "idle.close_min"
