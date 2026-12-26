"""A role seat's settings: every key name, once, and their part of the
`session` schema.

A role seat (a store's maintainer) is started by a job and closed when it
has been idle long enough. The times are settings of the `session` tool,
read down the cascade like any other (`sessiontools.settings`):

    maintainer.start_min    minutes a start may take before it counts as failed
    maintainer.answer_min   minutes the seat is told it has to answer or claim
    maintainer.model        the model the starter passes after the agent name
    maintainer.atom         the atom command the starter runs (a host's layer)
    maintainer.plugin_dirs  folders the starter passes, one --plugin-dir each
                            (a host's layer)
    idle.ask_min            minutes idle, not parked, before one ask: work
                            your top ask, or park (once a stretch). Set
                            alone, it puts the seat in the class to be
                            asked only: never nudged, never closed
    idle.nudge_min          minutes idle, not parked, before one nudge
    idle.close_min          minutes before the close; a seat is in the idle
                            class because a layer of ITS OWN sets this key
    idle.unparked           close or keep: what the close does with a seat
                            that never parked
    idle.keep_mail_to       the address a KEEP is mailed to: whoever turned
                            the seat on (written by its turner-on, beside
                            close_min); unset, the store's own box

MINUTES, whole and above zero: `session settings` prints a value as its
file holds it, and the tick that reads these runs once a minute.

NO DEFAULT HERE, and none in the template layer. A default for
`idle.close_min` would put every seat on the host in the idle class. The
defaults are in the role's agent file, in its `settings:` block, so
`session settings` names that file as each value's origin.

This module reads nothing: the schema's part is here so a key is spelled
in one place, and the readers (the idle close, a starter) take the names
from it. Standard library only.
"""

from __future__ import annotations

from typing import Any

#: The settings tool the keys live under.
TOOL = "session"

#: The two blocks.
MAINTAINER = "maintainer"
IDLE = "idle"

#: The keys of `maintainer`.
START_MIN = "start_min"
ANSWER_MIN = "answer_min"
MODEL = "model"
ATOM = "atom"
PLUGIN_DIRS = "plugin_dirs"

#: The keys of `idle`.
ASK_MIN = "ask_min"
NUDGE_MIN = "nudge_min"
CLOSE_MIN = "close_min"
UNPARKED = "unparked"
KEEP_MAIL_TO = "keep_mail_to"
PARK_CLOSE = "park_close"

#: What `idle.unparked` may say.
CLOSE = "close"
KEEP = "keep"
UNPARKED_VALUES = (CLOSE, KEEP)


def dotted(block: str, key: str) -> str:
    """A key as people write it: dotted(IDLE, CLOSE_MIN) is 'idle.close_min'."""
    return f"{block}.{key}"


def _minutes(description: str) -> dict[str, Any]:
    return {"description": description, "type": "integer", "minimum": 1}


def properties() -> dict[str, Any]:
    """The two blocks as the `session` schema's properties. No `default`
    anywhere: the role's agent file carries them."""
    return {
        MAINTAINER: {
            "description": ("A maintainer seat, started by a job when an ask lands. No default "
                            "here: the agent file's settings: block carries them."),
            "type": "object",
            "properties": {
                START_MIN: _minutes("Whole minutes a start may take before the starter counts "
                                    "it as failed."),
                ANSWER_MIN: _minutes("Whole minutes the seat is told it has to answer an ask "
                                     "or claim it. Told, not enforced."),
                MODEL: {"description": ("The model the starter passes after the agent name "
                                        "(sonnet, opus)."),
                        "type": "string", "minLength": 1},
                ATOM: {"description": ("The atom command the starter runs: a name on PATH, "
                                       "or a path."),
                       "type": "string", "minLength": 1},
                PLUGIN_DIRS: {"description": ("Folders the starter passes to the seat, one "
                                              "--plugin-dir each."),
                              "type": "array", "items": {"type": "string", "minLength": 1}},
            },
        },
        IDLE: {
            "description": (f"The idle close. A seat is in the idle class only when a layer "
                            f"of its own sets {dotted(IDLE, CLOSE_MIN)}; no default here, so no "
                            f"other seat is."),
            "type": "object",
            "properties": {
                ASK_MIN: _minutes("Whole minutes idle and not parked before the one ask "
                                  "to work an open ask or park, once a stretch."),
                NUDGE_MIN: _minutes("Whole minutes idle and not parked before the one nudge."),
                CLOSE_MIN: _minutes("Whole minutes before the close: from the park for a "
                                    "parked seat, from the idle start for one that never parked."),
                UNPARKED: {"description": ("What the close does with a seat that never parked: "
                                           "close it when its work is saved, or keep it and "
                                           "say so."),
                           "enum": list(UNPARKED_VALUES)},
                PARK_CLOSE: {"description": ("A clean `session park` sleeps this seat's hearing "
                                             "for a few minutes, so no mail wakes it."),
                             "type": "boolean"},
                KEEP_MAIL_TO: {"description": ("Who a KEEP is mailed to: the address of whoever "
                                               "turned the seat on. Unset: the store's own box, "
                                               "the seat name's part before +."),
                               "type": "string", "minLength": 1},
            },
        },
    }


__all__ = [
    "ANSWER_MIN",
    "ASK_MIN",
    "ATOM",
    "CLOSE",
    "CLOSE_MIN",
    "IDLE",
    "KEEP",
    "KEEP_MAIL_TO",
    "MAINTAINER",
    "MODEL",
    "NUDGE_MIN",
    "PLUGIN_DIRS",
    "START_MIN",
    "TOOL",
    "UNPARKED",
    "UNPARKED_VALUES",
    "dotted",
    "properties",
]
